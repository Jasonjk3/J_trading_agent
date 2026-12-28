import { request } from './request'

/** 采集任务状态 */
export type NewsIntelAgentStatus = 'running' | 'stopped'

/** 采集模式 */
export type NewsCollectionMode = 'api_hybrid' | 'api_only' | 'llm_search'

export const COLLECTION_MODE_OPTIONS: Array<{
  value: NewsCollectionMode
  label: string
  badge: string
  desc: string
}> = [
  {
    value: 'api_hybrid',
    label: '免 Key 多源实时 API + AI 情绪/星级研判（推荐）',
    badge: '多源API+AI',
    desc: '并发抓取华尔街见闻日历、ForexFactory、Odaily、PANews、Cointelegraph 等真实快讯，再由普通大模型 1 次批量生成中文摘要与利多/利空/高危星级（零幻觉，无需模型自带联网）。',
  },
  {
    value: 'api_only',
    label: '纯免 Key 第三方 API（0 Token 极速采集）',
    badge: '纯API·0Token',
    desc: '直接实时写入真实多源快讯与高危宏观日历，自动做规则情绪/星级/标的打标，不消耗任何 LLM Token。',
  },
  {
    value: 'llm_search',
    label: '旧版大模型内置联网搜索',
    badge: 'LLM搜索',
    desc: '兼容旧模式：依赖模型自带联网搜索工具检索并输出 JSON。',
  },
]

export function getCollectionModeLabel(mode?: string | null): string {
  const m = COLLECTION_MODE_OPTIONS.find((x) => x.value === mode)
  return m ? m.badge : '多源API+AI'
}

/** 预设金融方向（可多选，加密货币与宏观置顶） */
export const FINANCIAL_SECTOR_OPTIONS = [
  { value: 'crypto', label: '加密货币' },
  { value: 'macro_calendar', label: '宏观财经日历' },
  { value: 'macro', label: '宏观政策' },
  { value: 'etf_flow', label: 'ETF/机构资金' },
  { value: 'regulation', label: '监管与政策' },
  { value: 'onchain', label: '链上与衍生品' },
  { value: 'market_sentiment', label: '市场舆情' },
  { value: 'banking', label: '银行' },
  { value: 'securities', label: '证券' },
  { value: 'insurance', label: '保险' },
  { value: 'fund', label: '基金' },
  { value: 'fintech', label: '金融科技' },
] as const

export type FinancialSectorValue = (typeof FINANCIAL_SECTOR_OPTIONS)[number]['value']

/** 最大采集间隔：1 周（10080 分钟） */
export const MAX_NEWS_INTERVAL_MINUTES = 7 * 24 * 60

/** 常用采集间隔预设 */
export const NEWS_INTERVAL_PRESETS = [
  { label: '15 分钟', minutes: 15 },
  { label: '30 分钟', minutes: 30 },
  { label: '1 小时', minutes: 60 },
  { label: '6 小时', minutes: 360 },
  { label: '12 小时', minutes: 720 },
  { label: '1 天', minutes: 1440 },
  { label: '3 天', minutes: 4320 },
  { label: '1 周', minutes: 10080 },
] as const

const SECTOR_LABEL_MAP: Record<string, string> = Object.fromEntries(
  FINANCIAL_SECTOR_OPTIONS.map((o) => [o.value, o.label])
)

export function getSectorLabel(code: string): string {
  return SECTOR_LABEL_MAP[code] || code
}

/** 将分钟数格式化为易读的间隔描述，例如 "12 小时" / "1 周" */
export function formatIntervalMinutes(minutes?: number | null): string {
  const m = Math.max(0, Math.round(Number(minutes) || 0))
  if (m <= 0) return '-'
  if (m === MAX_NEWS_INTERVAL_MINUTES) return '1 周'
  if (m % 1440 === 0) return `${m / 1440} 天`
  if (m % 60 === 0) return `${m / 60} 小时`
  if (m > 1440) {
    const days = Math.floor(m / 1440)
    const rem = m % 1440
    const hours = Math.floor(rem / 60)
    const mins = rem % 60
    if (hours > 0 && mins > 0) return `${days} 天 ${hours} 小时 ${mins} 分钟`
    if (hours > 0) return `${days} 天 ${hours} 小时`
    return `${days} 天 ${mins} 分钟`
  }
  if (m > 60) {
    const hours = Math.floor(m / 60)
    const mins = m % 60
    return `${hours} 小时 ${mins} 分钟`
  }
  return `${m} 分钟`
}

/** 消息面采集 Agent 列表项 */
export interface NewsIntelligenceAgentListItem {
  id: string
  name: string
  remark?: string
  /** 金融方向 code 列表 */
  sectors: string[]
  customKeywords?: string
  symbolCodes?: string
  collectionMode?: NewsCollectionMode
  llmModelId?: number | null
  llmModelName?: string
  /** 采集间隔（分钟） */
  intervalMinutes: number
  maxItemsPerBatch?: number
  temperature?: number
  status: NewsIntelAgentStatus
  lastRunAt?: string
  createdAt: string
  updatedAt: string
}

export interface CreateNewsIntelligenceAgentDto {
  name: string
  remark?: string
  sectors: string[]
  customKeywords?: string
  symbolCodes?: string
  collectionMode?: NewsCollectionMode
  llmModelId?: number | null
  intervalMinutes: number
  maxItemsPerBatch?: number
  temperature?: number
  /** 创建后是否启动 */
  runOnCreate?: boolean
}

export type UpdateNewsIntelligenceAgentDto = Partial<CreateNewsIntelligenceAgentDto>

/** 实时市场情报脉搏（恐慌贪婪指数 + 未来72h高危宏观日历 + 免Key数据源） */
export interface MarketPulseFgi {
  value: number
  classification: string
  classificationCn: string
  change1d: number
  history7d: Array<{ value: number; classification: string; date: string }>
  source: string
  updatedAt: string
}

export interface MarketPulseMacroEvent {
  event_id?: string
  slot_key?: string
  title: string
  country?: string
  country_cn?: string
  importance?: number
  is_tier1_crypto_event?: boolean
  timestamp?: number
  release_time_utc?: string
  release_time_bj?: string
  actual?: string
  forecast?: string
  previous?: string
  foresight?: string
  source?: string
}

export interface MarketPulseSourceStatus {
  name: string
  category: string
  keyFree: boolean
  status: 'ok' | 'standby'
}

export interface MarketPulseRes {
  fearAndGreed: MarketPulseFgi | null
  macroCalendar: MarketPulseMacroEvent[]
  activeSources: MarketPulseSourceStatus[]
  updatedAt: string
}

/** 时间轴单条资讯 */
export interface NewsTimelineItem {
  id: string
  agentId: string
  title: string
  summary?: string
  sourceUrl?: string
  sourceName?: string
  /** 资讯发生/发布时间 */
  eventTime?: string
  /** 系统入库/创建时间（与发布时间可能不同） */
  ingestedAt: string
  /** 展示排序时间 */
  sortTime: string
  /** 情绪方向 */
  sentiment?: 'bullish' | 'bearish' | 'neutral'
  /** 重要度星级 1-3 */
  importance?: number
  /** 条目类型 */
  eventType?: 'news' | 'macro_calendar'
  /** 关联标的 */
  relatedSymbols?: string[]
}

export interface NewsTimelineListParams {
  from?: string
  to?: string
  order?: 'asc' | 'desc'
  page?: number
  pageSize?: number
  keyword?: string
  sentiment?: 'bullish' | 'bearish' | 'neutral'
  minImportance?: number
  eventType?: 'news' | 'macro_calendar'
}

export interface NewsTimelineListRes {
  list: NewsTimelineItem[]
  total: number
}

export const newsIntelligenceApi = {
  getMarketPulse(forceRefresh = false): Promise<MarketPulseRes> {
    return request.get('/v1/news-intelligence-agents/market-pulse', {
      params: forceRefresh ? { forceRefresh: true } : undefined,
    }) as Promise<MarketPulseRes>
  },

  getList(): Promise<{ list: NewsIntelligenceAgentListItem[]; total: number }> {
    return request.get('/v1/news-intelligence-agents') as Promise<{
      list: NewsIntelligenceAgentListItem[]
      total: number
    }>
  },

  getById(id: string): Promise<NewsIntelligenceAgentListItem> {
    return request.get(`/v1/news-intelligence-agents/${id}`) as Promise<NewsIntelligenceAgentListItem>
  },

  create(dto: CreateNewsIntelligenceAgentDto): Promise<NewsIntelligenceAgentListItem> {
    return request.post('/v1/news-intelligence-agents', dto) as Promise<NewsIntelligenceAgentListItem>
  },

  update(id: string, dto: UpdateNewsIntelligenceAgentDto): Promise<NewsIntelligenceAgentListItem> {
    return request.put(`/v1/news-intelligence-agents/${id}`, dto) as Promise<NewsIntelligenceAgentListItem>
  },

  delete(id: string): Promise<void> {
    return request.delete(`/v1/news-intelligence-agents/${id}`) as Promise<void>
  },

  start(id: string): Promise<{ success: boolean; message?: string }> {
    return request.post(`/v1/news-intelligence-agents/${id}/start`) as Promise<{ success: boolean; message?: string }>
  },

  stop(id: string): Promise<{ success: boolean; message?: string }> {
    return request.post(`/v1/news-intelligence-agents/${id}/stop`) as Promise<{ success: boolean; message?: string }>
  },

  /** 立即执行一轮采集（忽略调度间隔；不要求任务处于运行中） */
  collectNow(id: string): Promise<{ success: boolean; inserted: number; message?: string }> {
    return request.post(`/v1/news-intelligence-agents/${id}/collect`) as Promise<{
      success: boolean
      inserted: number
      message?: string
    }>
  },

  getTimelineItems(id: string, params?: NewsTimelineListParams): Promise<NewsTimelineListRes> {
    return request.get(`/v1/news-intelligence-agents/${id}/items`, { params }) as Promise<NewsTimelineListRes>
  },

  deleteTimelineItem(agentId: string, itemId: string): Promise<void> {
    return request.delete(`/v1/news-intelligence-agents/${agentId}/items/${itemId}`) as Promise<void>
  },

  batchDeleteTimelineItems(agentId: string, itemIds: string[]): Promise<{ deleted: number }> {
    return request.post(`/v1/news-intelligence-agents/${agentId}/items/batch-delete`, {
      itemIds,
    }) as Promise<{ deleted: number }>
  },
}
