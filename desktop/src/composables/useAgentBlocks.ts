import type { Ref } from 'vue'
import { useRouter } from 'vue-router'

import { resumeAgentRun, type AgentApprovalPending } from '@/api/agent'
import { mergeBlocks, type AgentBlock } from '@/lib/uiBlocks'
import { useAppStore } from '@/stores/app'

/** 带 blocks 的消息（结构最小要求；ConversationDrawer 的 UiMessage 满足它）。 */
export interface BlockMessage {
  blocks?: AgentBlock[]
}

export interface AgentBlockActions {
  /** 会话消息（取最新状态） */
  messages: () => BlockMessage[]
  /** 正在流式回答：追问要等这一轮结束 */
  sending: Ref<boolean>
  /** 作为下一条用户消息发送（复用抽屉的 sendAsk / sendAgent） */
  sendPrompt: (text: string) => void | Promise<void>
  /** 审批完成后重读会话（拿到服务端落库的答案与块） */
  reload: () => void | Promise<void>
}

/** 站内路由白名单：block 的 route 动作只能去自家这些前缀。 */
const ROUTE_PREFIXES = ['/library', '/operations', '/work', '/topics', '/discover']

/** 从审批载荷（approval_request 事件 / resume 的 pending）造一张待确认卡。 */
export function pendingApprovalBlock(
  runId: string,
  pending: AgentApprovalPending | null | undefined,
): AgentBlock | null {
  const calls = (pending?.calls ?? [])
    .filter((c) => c && typeof c.tool === 'string')
    .map((c) => ({ tool: c.tool, args: c.args ?? {}, summary: null }))
  if (!calls.length) return null
  return {
    id: `approval_card_${runId}_${Date.now()}`,
    kind: 'approval_card',
    v: 1,
    title: '等待你确认',
    props: {
      run_id: runId,
      question: pending?.question || '以下写操作需要你确认后才会执行',
      calls,
      state: 'pending',
    },
  }
}

export function useAgentBlocks(actions: AgentBlockActions) {
  const app = useAppStore()
  const router = useRouter()

  function onBlockRoute(to: string) {
    const allowed = ROUTE_PREFIXES.some(
      (prefix) => to === prefix || to.startsWith(`${prefix}/`) || to.startsWith(`${prefix}?`),
    )
    if (!allowed) return
    app.closeDrawer()
    void router.push(to)
  }

  function onBlockPrompt(text: string) {
    if (actions.sending.value || !text.trim()) return
    void actions.sendPrompt(text)
  }

  async function decideApproval(runId: string, approved: boolean): Promise<void> {
    const wsId = app.currentWorkspaceId
    if (!wsId) throw new Error('没有工作区')
    const message = actions.messages().find((m) =>
      m.blocks?.some((b) => b.kind === 'approval_card' && b.props.run_id === runId),
    )
    const card = message?.blocks?.find((b) => b.kind === 'approval_card' && b.props.run_id === runId)
    try {
      const out = await resumeAgentRun(wsId, runId, approved)
      if (card && card.kind === 'approval_card') {
        card.props.state = approved ? 'approved' : 'rejected'
      }
      if (out.status === 'PENDING') {
        // 又停在下一个闸门：同一条消息里再叠一张待确认卡
        const next = pendingApprovalBlock(runId, out.pending)
        if (next && message) message.blocks = mergeBlocks(message.blocks ?? [], [next])
      } else {
        // COMPLETED：服务端已落库（带 blocks）→ 重读会话拿权威结果
        await actions.reload()
      }
    } catch (e) {
      app.toast(e instanceof Error ? e.message : '审批提交失败', 'bad')
      throw e
    }
  }

  return { onBlockRoute, onBlockPrompt, decideApproval }
}
