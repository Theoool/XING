import { http } from './client'
import { withDemo } from './index'

export interface ProviderPreset {
  key: string
  label: string
  base_url: string | null
  requires_base_url: boolean
}

export interface ModelConnection {
  id: string
  owner_type: 'USER' | 'WORKSPACE'
  workspace_id: string | null
  name: string
  provider: string
  base_url: string
  key_last4: string
  has_api_key: boolean
  capabilities: string[]
  chat_model: string | null
  embedding_model: string | null
  fast_model: string | null
  smart_model: string | null
  embedding_dim: number | null
  input_price_per_1k: string
  output_price_per_1k: string
  max_output_tokens: number
  is_default: boolean
  status: 'ACTIVE' | 'DISABLED' | 'INVALID'
  last_tested_at: string | null
  last_test_ok: boolean | null
  last_test_error: string | null
  created_at: string
  updated_at: string
}

export interface ModelConnectionPayload {
  name: string
  provider: string
  base_url?: string | null
  api_key?: string
  capabilities: string[]
  chat_model?: string | null
  embedding_model?: string | null
  fast_model?: string | null
  smart_model?: string | null
  embedding_dim?: number | null
  input_price_per_1k?: string
  output_price_per_1k?: string
  max_output_tokens?: number
  is_default?: boolean
}

export interface ModelConnectionUpdatePayload extends ModelConnectionPayload {
  status?: 'ACTIVE' | 'DISABLED'
}

export interface ModelConnectionCheck {
  capability: string
  model: string
  ok: boolean
  latency_ms: number
  error_code: string | null
  message: string | null
}

export interface ModelConnectionTestResult {
  ok: boolean
  checks: ModelConnectionCheck[]
  error_code: string | null
  message: string | null
}

export interface WorkspaceModelSettings {
  workspace_id: string
  embedding_connection_id: string | null
  embedding_model: string | null
  embedding_dim: number | null
  updated_at: string | null
}

export async function listProviderPresets(): Promise<ProviderPreset[]> {
  return withDemo(
    () => http.get<ProviderPreset[]>('/me/model-connections/providers'),
    () => [
      { key: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', requires_base_url: false },
      { key: 'dashscope', label: '阿里云百炼 / DashScope', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', requires_base_url: false },
      { key: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1', requires_base_url: false },
      { key: 'custom', label: '自定义 OpenAI 兼容端点', base_url: null, requires_base_url: true },
    ],
  )
}

export async function listModelConnections(): Promise<ModelConnection[]> {
  return withDemo(() => http.get<ModelConnection[]>('/me/model-connections'), () => [])
}

export async function createModelConnection(payload: ModelConnectionPayload): Promise<ModelConnection> {
  return http.post<ModelConnection>('/me/model-connections', payload)
}

export async function updateModelConnection(
  id: string,
  payload: Partial<ModelConnectionUpdatePayload>,
): Promise<ModelConnection> {
  return http.patch<ModelConnection>(`/me/model-connections/${id}`, payload)
}

export async function deleteModelConnection(id: string): Promise<void> {
  await http.delete(`/me/model-connections/${id}`)
}

export async function testModelConnection(
  id: string,
  payload: { capability?: string; model?: string } = {},
): Promise<ModelConnectionTestResult> {
  return http.post<ModelConnectionTestResult>(`/me/model-connections/${id}/test`, payload)
}

export async function setDefaultModelConnection(id: string): Promise<ModelConnection> {
  return http.post<ModelConnection>(`/me/model-connections/${id}/default`, {})
}

export async function listWorkspaceModelConnections(workspaceId: string): Promise<ModelConnection[]> {
  return withDemo(
    () => http.get<ModelConnection[]>(`/workspaces/${workspaceId}/model-connections`),
    () => [],
  )
}

export async function createWorkspaceModelConnection(
  workspaceId: string,
  payload: ModelConnectionPayload,
): Promise<ModelConnection> {
  return http.post<ModelConnection>(`/workspaces/${workspaceId}/model-connections`, payload)
}

export async function updateWorkspaceModelConnection(
  workspaceId: string,
  id: string,
  payload: Partial<ModelConnectionUpdatePayload>,
): Promise<ModelConnection> {
  return http.patch<ModelConnection>(`/workspaces/${workspaceId}/model-connections/${id}`, payload)
}

export async function deleteWorkspaceModelConnection(workspaceId: string, id: string): Promise<void> {
  await http.delete(`/workspaces/${workspaceId}/model-connections/${id}`)
}

export async function testWorkspaceModelConnection(
  workspaceId: string,
  id: string,
  payload: { capability?: string; model?: string } = {},
): Promise<ModelConnectionTestResult> {
  return http.post<ModelConnectionTestResult>(
    `/workspaces/${workspaceId}/model-connections/${id}/test`,
    payload,
  )
}

export async function setDefaultWorkspaceModelConnection(
  workspaceId: string,
  id: string,
): Promise<ModelConnection> {
  return http.post<ModelConnection>(`/workspaces/${workspaceId}/model-connections/${id}/default`, {})
}

export async function getWorkspaceModelSettings(workspaceId: string): Promise<WorkspaceModelSettings> {
  return withDemo(
    () => http.get<WorkspaceModelSettings>(`/workspaces/${workspaceId}/model-settings`),
    () => ({
      workspace_id: workspaceId,
      embedding_connection_id: null,
      embedding_model: null,
      embedding_dim: null,
      updated_at: null,
    }),
  )
}

export async function updateWorkspaceModelSettings(
  workspaceId: string,
  payload: { embedding_connection_id: string | null; embedding_model?: string | null },
): Promise<WorkspaceModelSettings> {
  return http.put<WorkspaceModelSettings>(`/workspaces/${workspaceId}/model-settings`, payload)
}
