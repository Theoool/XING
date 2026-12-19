export interface EditorFormatting {
  headings: number
  strong: number
  em: number
  table: number
  rule: number
}

export function normalizeComparableText(value: string): string {
  return (value ?? "")
    .replace(/\u00a0/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const NAMED_ENTITIES: Record<string, string> = {
  nbsp: " ",
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
};

export function decodeHtmlEntities(value: string): string {
  return (value ?? "").replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (full, entity: string) => {
    const key = entity.toLowerCase();
    if (key in NAMED_ENTITIES) return NAMED_ENTITIES[key]!;
    try {
      if (key.startsWith("#x")) return String.fromCodePoint(parseInt(key.slice(2), 16));
      if (key.startsWith("#")) return String.fromCodePoint(parseInt(key.slice(1), 10));
    } catch {
      return full;
    }
    return full;
  });
}

/**
 * 把公众号排版 HTML 转成与 ProseMirror `innerText` 可比较的纯文字。
 * 块级元素之间留空格，行内标签直接剥离，避免中文行内加粗被误判成新增空格。
 */
export function htmlToComparableText(html: string): string {
  const text = (html ?? "")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, " ")
    .replace(/<br\s*\/?>/gi, " ")
    .replace(
      /<\/?(?:p|div|section|h[1-6]|li|tr|td|th|blockquote|figure|figcaption|table|thead|tbody|ul|ol|pre|hr)\b[^>]*>/gi,
      " ",
    )
    .replace(/<[^>]+>/g, "");
  return normalizeComparableText(decodeHtmlEntities(text));
}

export function countHtmlImages(html: string): number {
  return ((html ?? "").match(/<img\b/gi) ?? []).length;
}

export function countHtmlFormatting(html: string): EditorFormatting {
  const source = html ?? "";
  const count = (pattern: RegExp) => (source.match(pattern) ?? []).length;
  return {
    headings: count(/<h[1-6]\b/gi),
    strong: count(/<(?:strong|b)\b/gi),
    em: count(/<(?:em|i)\b/gi),
    table: count(/<table\b/gi),
    rule: count(/<hr\b/gi),
  };
}

export function formattingSatisfied(actual: EditorFormatting, expected: EditorFormatting): boolean {
  return (
    actual.headings >= expected.headings &&
    actual.strong >= expected.strong &&
    actual.em >= expected.em &&
    actual.table >= expected.table &&
    actual.rule >= expected.rule
  );
}

/**
 * 兜底：把历史任务里的 Markdown 转成一份基础内联样式 HTML。
 * 新任务通常已经由桌面端生成完整公众号排版并附带图片；这里只服务旧 payload。
 */
export function fallbackWechatHtml(body: string): string {
  const normalized = body.replace(/\r\n?/g, "\n").trim();
  if (!normalized) return "";
  const blocks = normalized
    .split(/\n{2,}/)
    .map((block) => block.trim())
    .filter(Boolean);
  const parts: string[] = [];

  for (const block of blocks) {
    if (block.startsWith("```")) {
      const code = block.replace(/^```[^\n]*\n?/, "").replace(/\n?```$/, "");
      parts.push(
        `<pre style="margin:20px 0;padding:14px 16px;border-radius:6px;background:#f7f7f5;border:1px solid #e5e7eb;overflow-x:auto;font-family:Consolas,Menlo,monospace;font-size:13px;line-height:1.65;color:#1f2937"><code>${escapeHtml(code)}</code></pre>`,
      );
      continue;
    }
    if (/^#{1,6}\s+/.test(block)) {
      const match = block.match(/^(#{1,6})\s+([\s\S]*)$/)!;
      const level = Math.min(3, Math.max(2, match[1]!.length));
      const tag = `h${level}`;
      parts.push(
        `<${tag} style="margin:26px 0 12px;font-size:${level === 2 ? 20 : 18}px;line-height:1.45;font-weight:700;color:#111827">${renderInlineMarkdown(match[2]!)}</${tag}>`,
      );
      continue;
    }
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(block)) {
      parts.push('<hr style="margin:24px 0;border:0;border-top:1px solid #e5e7eb">');
      continue;
    }
    const lines = block.split("\n");
    if (lines.some((line) => /^>\s?/.test(line))) {
      const content = lines
        .map((line) => line.replace(/^>\s?/, ""))
        .map(
          (line) =>
            `<p style="margin:0 0 8px;font-size:16px;line-height:1.8;color:#4b5563">${renderInlineMarkdown(line)}</p>`,
        )
        .join("");
      parts.push(
        `<section style="margin:20px 0;padding:10px 14px;border-left:3px solid #b33f26;background:#f7f7f5">${content}</section>`,
      );
      continue;
    }
    if (lines.every((line) => /^\s*(?:[-*+] |\d+[.)] )/.test(line))) {
      const rows = lines
        .map((line) => {
          const ordered = /^\s*\d+[.)] /.test(line);
          const text = line.replace(/^\s*(?:[-*+] |\d+[.)] )/, "");
          const marker = ordered ? line.trim().match(/^(\d+)[.)]/)?.[1] + "." : "•";
          return `<p style="margin:0 0 8px;padding-left:20px;text-indent:-20px;font-size:16px;line-height:1.8;color:#2f3338"><span style="display:inline-block;width:20px;color:#b33f26;font-weight:600">${marker}</span>${renderInlineMarkdown(text)}</p>`;
        })
        .join("");
      parts.push(`<section style="margin:16px 0 20px">${rows}</section>`);
      continue;
    }
    const imageOnly = block.match(/^!\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)$/);
    if (imageOnly) {
      parts.push(
        `<p style="margin:20px 0;text-align:center"><img src="${escapeAttribute(imageOnly[2]!)}" alt="${escapeAttribute(imageOnly[1]!)}" style="display:block;width:100%;max-width:100%;height:auto;margin:0 auto;border-radius:6px"></p>`,
      );
      continue;
    }
    parts.push(
      `<p style="margin:0 0 18px;font-size:16px;line-height:1.86;color:#2f3338;letter-spacing:0.3px">${renderInlineMarkdown(block.replace(/\n/g, " "))}</p>`,
    );
  }
  return `<section style="font-size:16px;line-height:1.86;color:#2f3338;letter-spacing:0.3px">${parts.join("")}</section>`;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escapeAttribute(value: string): string {
  return escapeHtml(value).replace(/'/g, "&#39;");
}

function renderInlineMarkdown(text: string): string {
  let html = escapeHtml(text);
  html = html.replace(
    /!\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)/g,
    '<img src="$2" alt="$1" style="display:block;width:100%;max-width:100%;height:auto;margin:16px auto;border-radius:6px">',
  );
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong style="font-weight:700;color:#111827">$1</strong>');
  html = html.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<em style="font-style:italic">$2</em>');
  html = html.replace(/`([^`]+)`/g, '<code style="padding:1px 5px;border-radius:3px;background:#f3f4f6;font-family:Consolas,Menlo,monospace;font-size:0.9em">$1</code>');
  html = html.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
  return html;
}

/** Worker 侧兜底：HTML 快照里如果还留着 http 图片，执行时转成 data URL，公众号粘贴后会自动上传。 */
export async function inlineRemoteImages(html: string): Promise<string> {
  const matches = Array.from(html.matchAll(/<img\b[^>]*>/gi));
  if (!matches.length) return html;
  const replaced = new Map<string, string>();
  for (const match of matches) {
    const srcMatch = match[0].match(/\bsrc\s*=\s*(["'])(.*?)\1/i);
    const src = srcMatch?.[2] ?? "";
    if (!/^https?:\/\//i.test(src) || replaced.has(src)) continue;
    try {
      const response = await fetch(src);
      if (!response.ok) continue;
      const contentType = (response.headers.get("content-type") ?? "").split(";")[0]!.trim().toLowerCase();
      if (!contentType.startsWith("image/")) continue;
      const buffer = Buffer.from(await response.arrayBuffer());
      if (buffer.byteLength > 12 * 1024 * 1024) continue;
      replaced.set(src, `data:${contentType};base64,${buffer.toString("base64")}`);
    } catch {
      // 下载失败时保留原地址，让公众号编辑器自行尝试抓取。
    }
  }
  if (!replaced.size) return html;
  return html.replace(/<img\b[^>]*>/gi, (tag) => {
    const srcMatch = tag.match(/\bsrc\s*=\s*(["'])(.*?)\1/i);
    if (!srcMatch) return tag;
    const next = replaced.get(srcMatch[2] ?? "");
    if (!next) return tag;
    return tag.replace(srcMatch[0], `src="${next}"`);
  });
}
