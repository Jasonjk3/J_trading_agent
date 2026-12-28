import { request } from './request'

// ============================================================================
// API 配置相关类型
// ============================================================================

export interface ApiConfigItem {
  id: number
  name: string
  provider: string
  api_type: string
  api_key: string
  api_url?: string
  extra_headers?: Record<string, string>
  extra_params?: Record<string, any>
  description?: string
  is_default: boolean
  is_active: boolean
  user_id?: string
  created_at?: string
  updated_at?: string
}

export interface ApiConfigCreateRequest {
  name: string
  provider: string
  api_type?: string
  api_key: string
  api_url?: string
  extra_headers?: Record<string, string>
  extra_params?: Record<string, any>
  description?: string
  is_default?: boolean
  user_id?: string
}

export interface ApiConfigUpdateRequest {
  name?: string
  provider?: string
  api_type?: string
  api_key?: string
  api_url?: string
  extra_headers?: Record<string, string>
  extra_params?: Record<string, any>
  description?: string
  is_default?: boolean
  is_active?: boolean
}

export interface ApiConfigListResponse {
  items: ApiConfigItem[]
  total: number
}

// ============================================================================
// 模型管理相关类型
// ============================================================================

export type ModelToolCode =
  | 'web_search'
  | 'read_url'
  | 'function_calling'
  | 'vision'
  | 'json_mode'

export interface ModelToolOption {
  code: ModelToolCode
  label: string
  shortLabel: string
  description: string
}

export const MODEL_TOOL_OPTIONS: ModelToolOption[] = [
  {
    code: 'web_search',
    label: '联网搜索',
    shortLabel: '联网搜索',
    description: '允许对话内嵌网页搜索（DeepSeek 自动注入 deepseek_web_search）',
  },
  {
    code: 'read_url',
    label: '网页读取',
    shortLabel: '网页读取',
    description: '允许对话内嵌抓取并阅读指定 URL（DeepSeek 自动注入 deepseek_read_url）',
  },
  {
    code: 'function_calling',
    label: '函数调用',
    shortLabel: '函数调用',
    description: '支持标准 Function Calling 与 Agent 工具调用',
  },
  {
    code: 'vision',
    label: '视觉识图',
    shortLabel: '识图',
    description: '支持图片、图表等多模态输入理解',
  },
  {
    code: 'json_mode',
    label: '结构化 JSON',
    shortLabel: 'JSON',
    description: '支持稳定结构化 JSON 输出',
  },
]

const MODEL_TOOL_MAP: Record<string, ModelToolOption> = Object.fromEntries(
  MODEL_TOOL_OPTIONS.map((item) => [item.code, item])
)

export function getModelToolLabel(code: string): string {
  return MODEL_TOOL_MAP[code]?.shortLabel || code
}

export function modelHasTool(model: Pick<ModelItem, 'supported_tools' | 'custom_params'>, code: ModelToolCode): boolean {
  const list = model.supported_tools || []
  if (list.includes(code)) return true
  if (code === 'web_search') {
    const params = model.custom_params
    if (!params) return false
    if (params.enable_search) return true
    if (Array.isArray(params.tools)) {
      return params.tools.some(
        (t: any) => typeof t?.type === 'string' && t.type.toLowerCase().includes('search')
      )
    }
  }
  return false
}

export type ThinkingEffort =
  | 'auto'
  | 'off'
  | 'minimal'
  | 'low'
  | 'medium'
  | 'high'
  | 'xhigh'

export type ThinkingProtocol =
  | 'auto'
  | 'openai_effort'
  | 'deepseek_thinking'
  | 'dashscope_thinking'
  | 'anthropic_thinking'

export interface ThinkingEffortOption {
  value: ThinkingEffort
  label: string
  shortLabel: string
  description: string
  defaultBudget?: number
}

export const THINKING_EFFORT_OPTIONS: ThinkingEffortOption[] = [
  { value: 'auto', label: '自动 (默认)', shortLabel: '自动', description: '不强制注入思考参数，遵循模型/网关默认行为' },
  { value: 'off', label: '关闭', shortLabel: '关闭', description: '显式关闭深度思考，追求最低延迟与成本' },
  { value: 'minimal', label: '极低', shortLabel: '极低', description: '极轻量推理，适合快速校验与短决策', defaultBudget: 512 },
  { value: 'low', label: '低', shortLabel: '低', description: '轻度思考，适合入场终审、快讯提炼', defaultBudget: 1024 },
  { value: 'medium', label: '中', shortLabel: '中', description: '均衡推理深度与响应速度（日常推荐）', defaultBudget: 4096 },
  { value: 'high', label: '高', shortLabel: '高', description: '深度思考，适合战略规划、复杂复盘与研报', defaultBudget: 16384 },
  { value: 'xhigh', label: '极高', shortLabel: '极高', description: '最高推理强度，延迟与输出 Token 消耗较高', defaultBudget: 32768 },
]

export interface ThinkingProtocolOption {
  value: ThinkingProtocol
  label: string
  description: string
}

export const THINKING_PROTOCOL_OPTIONS: ThinkingProtocolOption[] = [
  { value: 'auto', label: '自动识别（推荐）', description: '按 API 配置与模型 ID 自动选择对应协议' },
  { value: 'openai_effort', label: 'OpenAI 兼容 (reasoning_effort)', description: '适用于 OpenAI / GPT-5 / o3 / o4 / Gemini 兼容 / OpenRouter / NewAPI' },
  { value: 'deepseek_thinking', label: 'DeepSeek / 方舟 / 智谱 (thinking.type)', description: '注入 {"thinking": {"type": "enabled|disabled"}}' },
  { value: 'dashscope_thinking', label: '通义千问 DashScope (enable_thinking)', description: '注入 {"enable_thinking": true, "thinking_budget": N}' },
  { value: 'anthropic_thinking', label: 'Claude 兼容 (thinking.budget_tokens)', description: '注入 {"thinking": {"type": "enabled", "budget_tokens": N}}' },
]

const THINKING_EFFORT_MAP: Record<string, ThinkingEffortOption> = Object.fromEntries(
  THINKING_EFFORT_OPTIONS.map((item) => [item.value, item])
)

export function getThinkingEffortLabel(effort?: string): string {
  if (!effort) return '自动'
  return THINKING_EFFORT_MAP[effort]?.shortLabel || effort
}

export interface RemoteModelsResponse {
  items: string[]
  total: number
  endpoint: string
}

export interface ModelItem {
  id: number
  model_id: string
  name: string
  provider: string
  description?: string
  max_tokens?: number
  max_output_tokens?: number
  supports_streaming: boolean
  supports_thinking: boolean
  thinking_effort?: ThinkingEffort
  thinking_budget_tokens?: number | null
  thinking_protocol?: ThinkingProtocol
  supports_temperature?: boolean
  timeout_seconds?: number | null
  use_max_completion_tokens: boolean
  input_price_per_1m: number
  output_price_per_1m: number
  api_config_id?: number
  custom_params?: Record<string, any>
  supported_tools?: string[]
  tags?: string[]
  status: 'available' | 'unavailable' | 'unknown'
  last_test_at?: string
  last_test_latency_ms?: number
  last_test_error?: string
  is_active: boolean
  sort_order: number
  is_default?: boolean
  user_id?: string
  created_at?: string
  updated_at?: string
}

export interface ModelCreateRequest {
  model_id: string
  name: string
  provider: string
  description?: string
  max_tokens?: number | null
  max_output_tokens?: number | null
  supports_streaming?: boolean
  supports_thinking?: boolean
  thinking_effort?: ThinkingEffort
  thinking_budget_tokens?: number | null
  thinking_protocol?: ThinkingProtocol
  supports_temperature?: boolean
  timeout_seconds?: number | null
  use_max_completion_tokens?: boolean
  input_price_per_1m?: number
  output_price_per_1m?: number
  api_config_id?: number
  custom_params?: Record<string, any>
  supported_tools?: string[]
  tags?: string[]
  sort_order?: number
  user_id?: string
}

export interface ModelUpdateRequest {
  model_id?: string
  name?: string
  provider?: string
  description?: string | null
  max_tokens?: number | null
  max_output_tokens?: number | null
  supports_streaming?: boolean
  supports_thinking?: boolean
  thinking_effort?: ThinkingEffort
  thinking_budget_tokens?: number | null
  thinking_protocol?: ThinkingProtocol
  supports_temperature?: boolean
  timeout_seconds?: number | null
  use_max_completion_tokens?: boolean
  input_price_per_1m?: number
  output_price_per_1m?: number
  api_config_id?: number | null
  custom_params?: Record<string, any>
  supported_tools?: string[]
  tags?: string[]
  is_active?: boolean
  sort_order?: number
}

export interface ModelListResponse {
  items: ModelItem[]
  total: number
}

export interface ModelTestRequest {
  model_ids?: number[]
  test_prompt?: string
  timeout?: number
}

export interface ModelTestResult {
  id: number
  model_id: string
  name: string
  status: 'available' | 'unavailable'
  latency_ms?: number
  error?: string
}

export interface ModelTestResponse {
  total: number
  available: number
  unavailable: number
  results: ModelTestResult[]
}

// ============================================================================
// 标签管理相关类型
// ============================================================================

export interface TagItem {
  id: number
  name: string
  color?: string
  description?: string
  sort_order: number
  is_active: boolean
  created_at?: string
  updated_at?: string
}

export interface TagCreateRequest {
  name: string
  color?: string
  description?: string
  sort_order?: number
}

export interface TagUpdateRequest {
  name?: string
  color?: string
  description?: string
  sort_order?: number
  is_active?: boolean
}

export interface TagListResponse {
  items: TagItem[]
  total: number
}

// ============================================================================
// 健康检查响应
// ============================================================================

export interface HealthCheckResponse {
  status: string
  total_models: number
  available_models: number
  total_api_configs: number
}

// ============================================================================
// API 方法
// ============================================================================

const modelManagementApi = {
  // ==================== API 配置管理 ====================
  getApiConfigs(params?: { provider?: string; is_active?: boolean; user_id?: string }) {
    return request.get<ApiConfigListResponse>('/v1/model-management/api-configs', { params })
  },

  getApiConfig(configId: number) {
    return request.get<ApiConfigItem>(`/v1/model-management/api-configs/${configId}`)
  },

  createApiConfig(data: ApiConfigCreateRequest) {
    return request.post<ApiConfigItem>('/v1/model-management/api-configs', data)
  },

  updateApiConfig(configId: number, data: ApiConfigUpdateRequest) {
    return request.put<ApiConfigItem>(`/v1/model-management/api-configs/${configId}`, data)
  },

  deleteApiConfig(configId: number) {
    return request.delete(`/v1/model-management/api-configs/${configId}`)
  },

  setDefaultApiConfig(configId: number, userId?: string) {
    return request.post(`/v1/model-management/api-configs/${configId}/set-default`, null, {
      params: { user_id: userId },
    })
  },

  fetchRemoteModels(configId: number) {
    return request.get<RemoteModelsResponse>(`/v1/model-management/api-configs/${configId}/remote-models`)
  },

  // ==================== 模型管理 ====================
  getModels(params?: { provider?: string; status?: string; is_active?: boolean; user_id?: string }) {
    return request.get<ModelListResponse>('/v1/model-management/models', { params })
  },

  getModel(modelId: number) {
    return request.get<ModelItem>(`/v1/model-management/models/${modelId}`)
  },

  createModel(data: ModelCreateRequest) {
    return request.post<ModelItem>('/v1/model-management/models', data)
  },

  updateModel(modelId: number, data: ModelUpdateRequest) {
    return request.put<ModelItem>(`/v1/model-management/models/${modelId}`, data)
  },

  deleteModel(modelId: number) {
    return request.delete(`/v1/model-management/models/${modelId}`)
  },

  /** 设置默认模型：未显式绑定模型的 Agent 启动时使用它 */
  setDefaultModel(modelId: number, userId?: string) {
    return request.post(`/v1/model-management/models/${modelId}/set-default`, null, {
      params: { user_id: userId },
    })
  },

  testModels(data: ModelTestRequest, userId?: string) {
    return request.post<ModelTestResponse>('/v1/model-management/models/test', data, {
      params: { user_id: userId },
    })
  },

  // ==================== 标签管理 ====================
  getTags(params?: { is_active?: boolean }) {
    return request.get<TagListResponse>('/v1/model-management/tags', { params })
  },

  getTag(tagId: number) {
    return request.get<TagItem>(`/v1/model-management/tags/${tagId}`)
  },

  createTag(data: TagCreateRequest) {
    return request.post<TagItem>('/v1/model-management/tags', data)
  },

  updateTag(tagId: number, data: TagUpdateRequest) {
    return request.put<TagItem>(`/v1/model-management/tags/${tagId}`, data)
  },

  deleteTag(tagId: number) {
    return request.delete(`/v1/model-management/tags/${tagId}`)
  },

  // ==================== 健康检查 ====================
  healthCheck() {
    return request.get<HealthCheckResponse>('/v1/model-management/health')
  },
}

export { modelManagementApi }
