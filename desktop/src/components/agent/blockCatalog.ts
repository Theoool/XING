import { defineCatalog } from '@json-render/core'
import { defineRegistry } from '@json-render/vue'
import { schema } from '@json-render/vue/schema'
import { h } from 'vue'
import { z } from 'zod'

import type { AssetItem } from '@/lib/uiBlocks'
import ApprovalCardBlock from './blocks/ApprovalCardBlock.vue'
import AssetListBlock from './blocks/AssetListBlock.vue'
import SourcesBlock from './blocks/SourcesBlock.vue'
import TaskListBlock from './blocks/TaskListBlock.vue'

/** block 目录：与后端 `src/xing/schemas/agent_ui.py` 的 kind 一一对应（P0 四个）。
 *
 *  catalog 只声明「允许出现的组件 + props 形状」（zod），组件本体在 createBlockRegistry 里注册。
 *  后端 block {id, kind, v:1, title?, props} → toSpec() → element {type: 'AssetList', props: {title, ...props}}。
 *  不用的部分：catalog.prompt() / useUIStream（模型直出 spec）—— 我们的块来自后端确定性映射。
 */

const sourceItem = z.object({
  type: z.string(),
  id: z.string(),
  n: z.number().nullable().optional(),
  title: z.string().nullable().optional(),
  label: z.string().nullable().optional(),
  snippet: z.string().nullable().optional(),
})

const assetItem = z.object({
  id: z.string(),
  title: z.string(),
  snippet: z.string().nullable().optional(),
  kind: z.string().nullable().optional(),
  score: z.number().nullable().optional(),
})

const taskItem = z.object({
  id: z.string(),
  task_type: z.string(),
  status: z.string(),
  created_at: z.string().nullable().optional(),
})

const approvalCall = z.object({
  tool: z.string(),
  args: z.record(z.string(), z.unknown()),
  summary: z.string().nullable().optional(),
})

export const blockCatalog = defineCatalog(schema, {
  components: {
    BlockStack: {
      props: z.object({}),
      slots: ['default'],
      description: '竖直堆叠若干 block（唯一容器节点；块是叶子）',
    },
    Sources: {
      props: z.object({
        title: z.string().nullable().optional(),
        items: z.array(sourceItem),
        truncated: z.boolean().optional(),
      }),
      description: '回答引用的证据清单（只读）',
    },
    AssetList: {
      props: z.object({
        title: z.string().nullable().optional(),
        items: z.array(assetItem),
        total: z.number().nullable().optional(),
        truncated: z.boolean().optional(),
      }),
      description: '检索命中的内容 / 知识（点击打开资产）',
    },
    TaskList: {
      props: z.object({
        title: z.string().nullable().optional(),
        items: z.array(taskItem),
        truncated: z.boolean().optional(),
      }),
      description: '任务列表与写工具的执行结果（点击去任务台）',
    },
    ApprovalCard: {
      props: z.object({
        title: z.string().nullable().optional(),
        run_id: z.string(),
        question: z.string(),
        calls: z.array(approvalCall),
        state: z.enum(['pending', 'approved', 'rejected']),
      }),
      description: '写工具审批卡（唯一交互块）',
    },
  },
  // 交互不走 catalog actions：块组件通过 registry 闭包直连回调（见 createBlockRegistry）。
  actions: {},
})

export interface BlockHandlers {
  /** 站内路由（前端白名单：只允许 /library… /operations /work… 等自家路径） */
  route: (to: string) => void
  /** 作为下一条用户消息追问 */
  prompt: (text: string) => void
  /** 审批：POST /agent/runs/{run_id}/resume */
  resume: (runId: string, approved: boolean) => void | Promise<void>
}

const assetRoute = (item: AssetItem) =>
  item.kind === 'CONTENT' || !item.kind ? `/library/${item.id}` : '/library?tab=knowledge'

export function createBlockRegistry(handlers: BlockHandlers) {
  const { registry } = defineRegistry(blockCatalog, {
    components: {
      BlockStack: ({ slots }) => h('div', { class: 'ab-stack' }, slots.default?.() ?? []),
      Sources: ({ props }) => h(SourcesBlock, props),
      AssetList: ({ props }) =>
        h(AssetListBlock, { ...props, onOpen: (item: AssetItem) => handlers.route(assetRoute(item)) }),
      TaskList: ({ props }) => h(TaskListBlock, { ...props, onOpen: () => handlers.route('/operations') }),
      ApprovalCard: ({ props }) =>
        h(ApprovalCardBlock, {
          ...props,
          onDecide: (runId: string, approved: boolean) => handlers.resume(runId, approved),
        }),
    },
  })
  return registry
}
