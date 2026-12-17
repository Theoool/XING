#!/usr/bin/env node
/* 用 TypeScript 编译器解析桌面端 API 调用的泛型响应与请求体结构，输出 JSON 给
 * scripts/dev/check_frontend_api.py 与 OpenAPI 对比。只读源码，不执行项目代码。 */
const fs = require('node:fs')
const path = require('node:path')
const ts = require(path.resolve(__dirname, '../node_modules/typescript'))

const desktop = path.resolve(__dirname, '..')
const root = path.resolve(desktop, '..')
const configPath = path.join(desktop, 'tsconfig.json')
const configFile = ts.readConfigFile(configPath, ts.sys.readFile)
if (configFile.error) {
  console.error(ts.flattenDiagnosticMessageText(configFile.error.messageText, '\n'))
  process.exit(1)
}
const parsed = ts.parseJsonConfigFileContent(configFile.config, ts.sys, desktop)
const sourceFiles = []
function collect(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) collect(full)
    else if (entry.isFile() && entry.name.endsWith('.ts') && !entry.name.endsWith('.d.ts')) sourceFiles.push(full)
  }
}
collect(path.join(desktop, 'src'))
const program = ts.createProgram(sourceFiles, { ...parsed.options, noEmit: true })
const checker = program.getTypeChecker()
const METHODS = new Set(['get', 'post', 'patch', 'put', 'delete', 'upload'])

function describeType(type, sf, location, depth = 0, stack = new Set()) {
  if (!type || depth > 12) return { kind: 'unknown' }
  const flags = type.flags
  if (flags & ts.TypeFlags.Any) return { kind: 'any' }
  if (flags & ts.TypeFlags.Unknown) return { kind: 'unknown' }
  if (flags & ts.TypeFlags.Never) return { kind: 'never' }
  if (flags & ts.TypeFlags.Null) return { kind: 'null' }
  if (flags & ts.TypeFlags.Undefined) return { kind: 'undefined' }
  if (flags & ts.TypeFlags.StringLiteral) return { kind: 'literal', value: String(type.value) }
  if (flags & ts.TypeFlags.NumberLiteral) return { kind: 'literal', value: Number(type.value) }
  if (flags & ts.TypeFlags.BooleanLiteral) return { kind: 'boolean' }
  if (flags & ts.TypeFlags.StringLike) return { kind: 'string' }
  if (flags & ts.TypeFlags.NumberLike) return { kind: 'number' }
  if (flags & ts.TypeFlags.BooleanLike) return { kind: 'boolean' }
  if (type.isUnion && type.isUnion()) {
    return { kind: 'union', members: type.types.map((item) => describeType(item, sf, location, depth + 1, stack)) }
  }
  if (type.isIntersection && type.isIntersection()) {
    return { kind: 'intersection', members: type.types.map((item) => describeType(item, sf, location, depth + 1, stack)) }
  }
  if (checker.isArrayType && checker.isArrayType(type)) {
    const args = checker.getTypeArguments(type)
    return { kind: 'array', items: args.length ? describeType(args[0], sf, location, depth + 1, stack) : { kind: 'unknown' } }
  }
  if (checker.isTupleType && checker.isTupleType(type)) {
    const args = checker.getTypeArguments(type)
    return { kind: 'array', items: args.length ? describeType(args[0], sf, location, depth + 1, stack) : { kind: 'unknown' } }
  }
  const props = type.getProperties ? type.getProperties() : []
  if (props.length) {
    if (stack.has(type.id)) return { kind: 'cyclic', text: checker.typeToString(type) }
    stack.add(type.id)
    const out = {}
    for (const prop of props) {
      const name = prop.getName()
      if (!name || name.startsWith('__@')) continue
      const declaration = prop.valueDeclaration || (prop.declarations && prop.declarations[0]) || location
      const propType = checker.getTypeOfSymbolAtLocation(prop, declaration || location)
      out[name] = {
        optional: Boolean(prop.flags & ts.SymbolFlags.Optional),
        type: describeType(propType, sf, declaration || location, depth + 1, stack),
      }
    }
    stack.delete(type.id)
    return { kind: 'object', props: out }
  }
  const stringIndex = type.getStringIndexType && type.getStringIndexType()
  if (stringIndex) return { kind: 'map', values: describeType(stringIndex, sf, location, depth + 1, stack) }
  if (type.getCallSignatures && type.getCallSignatures().length) return { kind: 'function' }
  return { kind: 'other', text: checker.typeToString(type) }
}

const records = []
for (const file of sourceFiles) {
  const sf = program.getSourceFile(file)
  if (!sf) continue
  function visit(node) {
    if (ts.isCallExpression(node)) {
      const callee = node.expression
      let method = null
      let raw = null
      let generic = null
      if (ts.isPropertyAccessExpression(callee) && callee.expression.getText(sf) === 'http') {
        const name = callee.name.text
        if (METHODS.has(name)) {
          method = name === 'upload' ? 'post' : name
          const rawNode = node.arguments[0]
          raw = rawNode && (ts.isStringLiteral(rawNode) || ts.isNoSubstitutionTemplateLiteral(rawNode) || ts.isTemplateExpression(rawNode)) ? rawNode.getText(sf) : null
          generic = node.typeArguments && node.typeArguments.length ? node.typeArguments[0] : null
        }
      } else if (ts.isIdentifier(callee) && callee.text === 'downloadRequest') {
        method = 'get'
        const rawNode = node.arguments[0]
        raw = rawNode && (ts.isStringLiteral(rawNode) || ts.isNoSubstitutionTemplateLiteral(rawNode) || ts.isTemplateExpression(rawNode)) ? rawNode.getText(sf) : null
      }
      if (method && raw) {
        const pos = sf.getLineAndCharacterOfPosition(node.getStart(sf))
        const responseNode = generic
        const response = responseNode
          ? describeType(checker.getTypeFromTypeNode(responseNode), sf, responseNode)
          : null
        let request = null
        if (['post', 'patch', 'put'].includes(method) && node.arguments[1]) {
          request = describeType(checker.getTypeAtLocation(node.arguments[1]), sf, node.arguments[1])
        }
        records.push({
          file: path.relative(root, sf.fileName).replace(/\\/g, '/'),
          line: pos.line + 1,
          method: method.toUpperCase(),
          raw,
          response,
          request,
        })
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
}
process.stdout.write(JSON.stringify({ records }, null, 2))
