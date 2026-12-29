import { request } from './request'

/** 交易所代码 */
export type ExchangeCode = 'binance' | 'okx' | 'bybit'

/** Agent 运行状态 */
export type AgentStatus = 'running' | 'stopped'

/** 交易风格（四档实际杠杆区间） */
export type TradingStyle = 'conservative' | 'balanced' | 'aggressive' | 'ultra_aggressive'

/** 市场模式 */
export type MarketMode = 'auto' | 'trend_only' | 'range_only'

/** 交易周期 */
export type TradingCycle = 'short_term' | 'medium_term' | 'long_term'

/** 持仓方向限制 */
export type PositionDirection = 'long_only' | 'short_only' | 'both'

/** 技术分析周期 */
export type TechnicalAnalysisTimeframe =
  | '1m'
  | '5m'
  | '15m'
  | '30m'
  | '1h'
  | '2h'
  | '4h'
  | '6h'
  | '12h'
  | '1d'
  | '1w'

/** 决策模式 */
export type DecisionMode = 'trader' | 'rule'

/** 规则决策配置 */
export interface RuleConfig {
  /** 预设模板 ID */
  preset?: string
  /** 启用的规则 ID */
  enabledRules?: string[]
  /** 从预设中排除的规则 */
  disabledRules?: string[]
  /** 组合策略 */
  composition?: 'priority_stack'
  /** 按规则覆盖参数 */
  overrides?: Record<string, Record<string, number | string | boolean>>
}

export interface TraderConfig {
  /** shadow 只记录订单意图；live 才允许进入风险与执行链路 */
  executionMode: 'shadow' | 'live'
  maxToolCallsPerTurn?: number
  maxOrderRevisionsPerTurn?: number
  turnTimeoutSeconds?: number
  cioReplanTimeoutSeconds?: number
  defaultReviewIntervalMinutes?: number
  requireExplicitConfirm?: boolean
  enableWakeupGate?: boolean
  wakeupMinAtrRatio?: number
  wakeupMinPriceChangePct?: number
  wakeupHeartbeatMinutes?: number
  defaultOhlcvLimit?: number
  usePlaybook?: boolean
  tacticalReviewMode?: 'interval' | 'fixed_times'
  tacticalReviewHours?: number
  tacticalReviewTimes?: string[]
  tacticalReviewTimezoneOffsetHours?: number
  strategicReviewDays?: number
  enableWebNewsForPlaybook?: boolean
  enableMacroCalendarGuard?: boolean
  macroPreEventReviewMinutes?: number
  macroPostEventReplanMinutes?: number
  entryExecutionStyle?: 'resting_limit' | 'watcher_confirm'
  postConfirmOrderStyle?: 'market' | 'maker_pullback'
  postConfirmPullbackRatio?: number
  postConfirmLimitExpireMinutes?: number
  usePostOnlyForPullback?: boolean
  freezeTacticalReplanInPosition?: boolean
  requireCandleCloseForPositionGuard?: boolean
  enableVolatilityShockWakeup?: boolean
  volatilityShockAtrMultiplier?: number
  volatilityShockMinMovePct?: number
  volatilityShockCooldownMinutes?: number
  enableChartVision?: boolean
  autoLearnLessons?: boolean
  preFillAlertDistancePct?: number
  preFillReviewCooldownMinutes?: number
  watcherPollSeconds?: number
  defaultTp1CloseRatio?: number
  moveSlToBreakevenOnTp1?: boolean
  maxLessons?: number
  playbookAuthorMode?: 'auto' | 'manual_locked'
  manualLockBreachPolicy?: 'alert_and_pause' | 'auto_handover_planner'
  sniperMode?: boolean
  baseRiskPerTradePct?: number
}

export type MarginMode = 'isolated' | 'cross'

export interface HardRiskPolicy {
  allowedSymbols?: string[]
  allowedDirections?: ('long' | 'short')[]
  minOrderNotionalUSDT?: number
  maxOrderNotionalUSDT?: number
  maxOrderMarginUSDT?: number
  maxMarginUsagePct?: number
  maxSymbolExposurePct?: number
  maxGrossExposurePct?: number
  maxRiskPerTradePct?: number
  maxPortfolioRiskPct?: number
  maxDrawdownPct?: number
  maxLeverage?: number
  requireProtectiveStop?: boolean
  killSwitch?: boolean
  version?: string
}

export interface OkxTransportHealth {
  totalRequests: number
  totalErrors: number
  totalTimeouts: number
  consecutiveFailures: number
  lastOkAt?: string | null
  lastErrorAt?: string | null
  lastError?: string | null
  lastLatencyMs?: number | null
  avgLatencyMs?: number | null
}

export interface LiveAgentStatusRes {
  inScheduler: boolean
  environment?: 'sandbox' | 'live'
  executionMode?: 'shadow' | 'live'
  marginMode?: MarginMode
  killSwitch?: boolean
  state?: 'idle' | 'running' | 'error' | 'cooldown'
  lastDecisionTime?: string | null
  lastSuccessTime?: string | null
  lastTickDurationMs?: number | null
  nextDecisionTime?: string | null
  consecutiveErrors?: number
  lastError?: string | null
  cooldownUntil?: string | null
  skippedTicksCount?: number
  lastSkipReason?: string | null
  lastWakeupTrigger?: string | null
  lastLlmTime?: string | null
  playbookMode?: boolean
  playbookVersion?: number | null
  capitalPosture?: CapitalPosture | null
  watchingPlansCount?: number
  inPositionPlansCount?: number
  lastPlaybookSummary?: string | null
  okxHealth?: OkxTransportHealth | null
  message?: string
}

export type CapitalPosture =
  | 'normal_accumulation'
  | 'defensive_drawdown'
  | 'profit_protection'
  | 'goal_achieved'

export interface SymbolCapitalBudget {
  symbol: string
  max_margin_usdt: number
  max_risk_pct: number
  priority_note: string
}

export interface CapitalAllocationPlan {
  initial_capital_usdt: number
  current_equity_usdt: number
  available_balance_usdt: number
  margin_used_usdt: number
  drawdown_pct: number
  target_profit_usdt: number
  target_profit_pct: number
  current_profit_usdt: number
  goal_progress_pct: number
  remaining_profit_usdt: number
  capital_posture: CapitalPosture
  cash_reserve_pct: number
  deployable_margin_usdt: number
  max_single_trade_risk_pct: number
  symbol_budgets: SymbolCapitalBudget[]
  goal_strategy_note: string
  goal_stage?: string
  goal_stage_label?: string
  next_milestone_pct?: number
  next_milestone_profit_usdt?: number
  remaining_to_next_milestone_usdt?: number
  planned_waves_to_goal?: number
  target_profit_per_wave_usdt?: number
  goal_roadmap_note?: string
  firewall_locked_usdt?: number
  combat_capital_usdt?: number
}

export interface StrategicPhaseItem {
  phase_name: string
  time_window?: string
  catalysts?: string[]
  price_zone?: string
  crowd_psychology?: string
  tactical_posture?: string
}

export interface StrategicScenarioBranch {
  name: string
  role: 'primary' | 'secondary' | 'falsification'
  probability_pct: number
  path_summary?: string
  key_zone?: string
  action_response?: string
}

export interface StrategicHorizonView {
  horizon: string
  bias: 'bullish' | 'bearish' | 'neutral'
  report_md?: string
  structure_archetype?: string
  macro_narrative: string
  fundamental_drivers?: Record<string, string>
  phases?: StrategicPhaseItem[]
  scenarios?: StrategicScenarioBranch[]
  falsification_price?: number | null
  falsification_condition?: string
  exhaustion_zone_low?: number | null
  exhaustion_zone_high?: number | null
  reversal_triggers?: string[]
  reversal_min_confluence?: number
  key_supports: number[]
  key_resistances: number[]
  target_range: string
  positioning_bias: string
  updated_at: string
  next_review_at?: string | null
}

export interface NewsReference {
  title: string
  source?: string
  published_at?: string
  url?: string
  summary?: string
  category?: string
}

export interface MacroCalendarEvent {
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

export interface TacticalHorizonView {
  horizon: string
  regime: 'trend' | 'range' | 'transition'
  report_md?: string
  summary: string
  liquidity_zones: string[]
  key_catalysts: string[]
  invalidation_narrative: string
  updated_at?: string
}

export interface ActionPlanItem {
  plan_id: string
  symbol: string
  scenario_group: string
  scenario_name: string
  direction: 'long' | 'short'
  trigger_type: 'pullback_zone' | 'zone_rejection' | 'breakout_above' | 'breakdown_below'
  entry_zone_low: number
  entry_zone_high: number
  order_type: 'market' | 'limit' | 'post_only'
  require_confirmation?: boolean
  risk_pct_equity: number
  requested_leverage: number
  target_effective_leverage?: number | null
  stop_loss_price: number
  tp1_price?: number | null
  tp1_close_ratio: number
  move_sl_to_breakeven_on_tp1: boolean
  tp2_price?: number | null
  tp2_close_ratio?: number
  tp3_price?: number | null
  tp2_executed_at?: string | null
  scale_in_count?: number
  scale_in_steps?: Array<{
    step_id: string
    step_index: number
    trigger_price: number
    size_ratio_to_initial: number
    trailing_stop_loss_price?: number | null
    status: string
    note?: string
  }>
  invalidation_price: number
  cancel_if_price?: number | null
  trend_alignment?: 'with_macro' | 'range_boundary' | 'counter_macro'
  macro_1d_trend?: 'bullish' | 'bearish' | 'range'
  sniper_grade?: string
  applied_risk_multiplier?: number | null
  created_at?: string | null
  expires_at?: string | null
  thesis: string
  invalidation_reason: string
  rationale: string
  goal_role?: string
  no_chase_vacuum_zone?: string
  retreat_structure_zone?: string
  estimated_margin_usdt?: number | null
  estimated_notional_usdt?: number | null
  estimated_risk_usdt?: number | null
  estimated_profit_usdt?: number | null
  goal_contribution_pct?: number | null
  status: string
  resting_order_id?: string | null
  resting_order_price?: number | null
  resting_order_quantity?: number | null
  resting_order_placed_at?: string | null
  last_prefill_review_at?: string | null
  prefill_review_count?: number
  entry_price?: number | null
  entry_time?: string | null
  entry_defer_until?: string | null
  entry_wait_count?: number
  current_stop_loss?: number | null
  breakeven_moved?: boolean
  closed_at?: string | null
  realized_pnl?: number | null
  status_reason?: string | null
}

export type WakeupTriggerKind = 'breakout_retest' | 'candle_close' | 'price_cross' | 'scheduled_time'
export type WakeupTriggerPurpose = 'replan' | 'entry_check' | 'position_guard'
export type WakeupTriggerStatus = 'watching' | 'armed' | 'triggered' | 'expired' | 'cancelled'

export interface WakeupTrigger {
  trigger_id: string
  symbol?: string | null
  kind: WakeupTriggerKind
  purpose: WakeupTriggerPurpose
  label: string
  note?: string
  direction?: 'above' | 'below' | null
  target_price?: number | null
  timeframe?: string | null
  consecutive_bars?: number
  break_direction?: 'above' | 'below' | null
  break_level?: number | null
  retest_zone_low?: number | null
  retest_zone_high?: number | null
  require_break_close?: boolean
  invalidation_price?: number | null
  wake_at?: string | null
  linked_plan_id?: string | null
  source: 'ai' | 'human'
  status: WakeupTriggerStatus
  one_shot?: boolean
  cooldown_minutes?: number
  created_at?: string | null
  expires_at?: string | null
  armed_at?: string | null
  extreme_after_break?: number | null
  last_checked_at?: string | null
  last_triggered_at?: string | null
  trigger_count?: number
  triggered_reason?: string | null
}

export interface CreateWakeupTriggerPayload {
  kind: WakeupTriggerKind
  purpose?: WakeupTriggerPurpose
  symbol?: string
  label?: string
  note?: string
  direction?: 'above' | 'below'
  target_price?: number
  timeframe?: '15m' | '1h' | '4h' | '1d'
  consecutive_bars?: number
  break_direction?: 'above' | 'below'
  break_level?: number
  retest_zone_low?: number
  retest_zone_high?: number
  require_break_close?: boolean
  invalidation_price?: number
  wake_at?: string
  wake_after_minutes?: number
  linked_plan_id?: string
  expires_hours?: number
  one_shot?: boolean
}

export interface ChartSnapshotMeta {
  symbol: string
  timeframes?: string[]
  mime_type?: string
  size_bytes?: number
  generated_at?: string | null
  data_url?: string
}

export interface TradingPlaybook {
  playbook_id: string
  agent_id: string
  session_id: string
  version: number
  capital_plan: CapitalAllocationPlan
  strategic_view: StrategicHorizonView
  tactical_view: TacticalHorizonView
  action_plans: ActionPlanItem[]
  wakeup_triggers?: WakeupTrigger[]
  revision_summary: string
  trigger_reason: string
  last_update_scope?: 'strategic' | 'tactical'
  author_source?: 'ai_planner' | 'manual_form' | 'manual_json' | 'manual_edited'
  planner_model_name?: string | null
  manual_lock?: boolean
  manual_lock_breach_policy?: 'alert_and_pause' | 'auto_handover_planner'
  manual_lock_breached_at?: string | null
  manual_lock_breach_reason?: string | null
  active_directives_snapshot: string[]
  news_references?: NewsReference[]
  macro_calendar_events?: MacroCalendarEvent[]
  web_news_fetched_at?: string | null
  web_news_sources?: string[]
  vision_charts_used?: boolean
  chart_snapshots?: ChartSnapshotMeta[]
  as_of: string
  next_tactical_review_at?: string | null
  next_strategic_review_at?: string | null
  goal_cooldown_until?: string | null
  recent_stop_outs?: Record<string, any>[]
  recent_trade_outcomes?: Array<{
    symbol?: string
    plan_id?: string
    direction?: 'long' | 'short' | string
    entry_price?: number
    exit_price?: number
    realized_pnl?: number
    closed_at?: string
    trend_alignment?: string
    [key: string]: any
  }>
  last_falsification_alert_at?: string | null
}

export interface TradePostMortem {
  review_id: string
  agent_id: string
  playbook_version?: number | null
  symbol: string
  side: 'long' | 'short'
  planned_entry?: number | null
  actual_entry?: number | null
  exit_price?: number | null
  realized_pnl: number
  return_pct: number
  holding_hours: number
  discipline_score: number
  plan_adherence: 'followed' | 'partial' | 'deviated'
  outcome: 'win' | 'loss' | 'breakeven'
  summary: string
  what_went_well: string[]
  what_went_wrong: string[]
  improvement_action: string
  created_at: string
}

export interface TraderLesson {
  lesson_id: string
  agent_id: string
  title: string
  rule_text: string
  category: string
  confidence: number
  evidence_count: number
  pinned: boolean
  enabled: boolean
  source: 'ai' | 'human'
  updated_at: string
}

export interface CommitteeDirective {
  directive_id: string
  agent_id: string
  content: string
  scope: 'global' | 'symbol'
  symbol?: string | null
  active: boolean
  expires_at?: string | null
  created_at: string
}

export interface MissedExecutionActionHint {
  type: 'replan_tactical' | 'replan_strategic' | 'start_agent' | 'open_strategy' | 'focus_plan' | 'open_warroom'
  label: string
  plan_id?: string | null
}

export interface MissedExecutionItem {
  id: string
  source: 'live' | 'event'
  severity: 'critical' | 'warning' | 'info'
  category: 'overdue' | 'blocked' | 'deferred'
  target_type: string
  symbol?: string | null
  title: string
  expected_desc: string
  expected_at?: string | null
  reason: string
  occurred_at: string
  overdue_minutes?: number | null
  plan_id?: string | null
  trigger_id?: string | null
  action_hint?: MissedExecutionActionHint | null
  acknowledged: boolean
}

export interface MissedExecutionSummary {
  total: number
  unreadTotal: number
  unreadAlertCount: number
  criticalCount: number
  warningCount: number
  infoCount: number
  overdueCount: number
  blockedCount: number
  deferredCount: number
}

export interface MissedExecutionsRes {
  items: MissedExecutionItem[]
  summary: MissedExecutionSummary
}

/** 目标利润配置 */
export interface TargetProfitConfig {
  /** 目标利润类型 */
  type: 'fixed' | 'percentage'
  /** fixed: 目标利润金额(USDT)；percentage: 本金百分比 */
  value: number
}

/** 策略配置 */
export interface StrategyConfig {
  tradingStyle: TradingStyle
  symbols: string[]
  /** 初始本金(USDT) */
  initialCapital: number
  /** 目标利润 */
  targetProfit: TargetProfitConfig
  /** 交易周期 */
  tradingCycle: TradingCycle
  /** 单次交易最小金额(USDT) */
  minOrderAmount: number
  /** 单笔最大保证金(USDT)（已取消前端强制配置，保留可选兼容旧记录） */
  maxOrderAmount?: number
  /** 全部持仓保证金占账户权益的上限(1-100%) */
  maxPositionRatio?: number
  /** 每次 reduce_* 动作减少当前仓位的比例(1-100%) */
  reducePositionRatio?: number
  /** 最大杠杆倍数(1-125) */
  maxLeverage: number
  /** 合约保证金模式: isolated=逐仓（默认）, cross=全仓 */
  marginMode?: MarginMode
  /** 持仓方向限制: 仅做多/仅做空/均可 */
  positionDirection: PositionDirection
  /** 市场模式: 自动识别/仅趋势/仅震荡 */
  marketMode?: MarketMode
  /** 震荡策略做多 RSI 阈值 */
  rangeRsiLongThreshold?: number
  /** 震荡策略做空 RSI 阈值 */
  rangeRsiShortThreshold?: number
  /** 震荡策略入场时距离布林轨道的容忍比例 */
  rangeEntryBandTolerance?: number
  /** 震荡策略止盈模式 */
  rangeTakeProfitMode?: 'mid_band' | 'opposite_band'
  /** 备注 */
  remark?: string
  /** 是否注入消息面（服务端按 newsIntelligenceAgentId 查资讯） */
  useNewsAnalysis?: boolean
  /** 消息面采集任务 ID（news_intelligence_agents） */
  newsIntelligenceAgentId?: string
  /** 单次决策最多带入的资讯条数 */
  newsContextMaxItems?: number
  /** 是否注入技术面（按交易对查 technical_analysis_records） */
  useTechnicalAnalysis?: boolean
  /** 技术分析执行周期 */
  technicalAnalysisTimeframe?: TechnicalAnalysisTimeframe
  /** 额外纳入决策的高周期背景列表 */
  technicalAnalysisContextTimeframes?: TechnicalAnalysisTimeframe[]
  /** 决策模式：trader | rule */
  decisionMode?: DecisionMode
  /** 交易员运行预算与复核节奏 */
  traderConfig?: TraderConfig
  /** 不可由交易员绕过的账户与订单硬约束 */
  hardRiskPolicy?: HardRiskPolicy
  /** 仅供交易员参考、不参与代码否决的交易偏好 */
  preferences?: Record<string, unknown>
  /** 回测 LLM 响应处理：始终实时调用，或实时调用并保存成功响应；两者都不读缓存 */
  llmCacheMode?: 'fresh' | 'record'
  /** 规则模式配置 */
  ruleConfig?: RuleConfig
  /** 主计划大脑模型管理主键（Planner LLM，专注 4H+ 高价值大波段） */
  decisionLlmModelId?: number
  /** 辅助执行小脑模型管理主键（Executor LLM，如 DeepSeek，负责触价终审/防守/复盘；留空复用主脑） */
  executorLlmModelId?: number
  /** 决策 LLM 温度 */
  decisionLlmTemperature?: number
  /** 技术面自动分析所用模型（库中无记录时） */
  technicalAnalysisLlmModelId?: number
  /** 技术面分析回溯天数 */
  technicalAnalysisLookbackDays?: number
  /** 技术面分析 LLM 温度 */
  technicalAnalysisTemperature?: number
}

/** Agent 列表项 */
export interface AgentListItem {
  id: string
  name: string
  exchangeId: string
  exchange?: ExchangeCode
  /** 绑定的交易所账号名称/备注 */
  exchangeAccountName?: string
  /** 绑定账号是否为模拟盘 */
  exchangeIsSandbox?: boolean
  /** 绑定账号环境标识 */
  exchangeEnvironment?: 'sandbox' | 'live'
  /** 绑定账号脱敏 API Key */
  exchangeApiKeyMasked?: string
  /** 绑定账号是否只读 */
  exchangeReadOnly?: boolean
  /** LLM 模型 ID */
  llmModelId?: number
  /** LLM 模型名称 */
  llmModelName?: string
  remark?: string
  status: AgentStatus
  /** 是否置顶（默认进入的 Agent） */
  isPinned?: boolean
  lastRunAt?: string
  createdAt: string
  updatedAt: string
  /** 策略配置 */
  strategyConfig?: StrategyConfig
  /** 今日收益率(%) */
  todayProfit?: number
  /** 总收益(USDT) */
  totalProfit?: number
  /** 胜率(%) */
  winRate?: number
  /** 总交易笔数 */
  totalTrades?: number
}

/** 创建/编辑 Agent DTO */
export interface CreateAgentDto {
  name: string
  exchangeId: string
  /** LLM 模型 ID */
  llmModelId?: number
  remark?: string
  /** 策略配置 */
  strategyConfig?: StrategyConfig
}

export type UpdateAgentDto = Partial<CreateAgentDto>

/** 将 Agent 表上的旧版 llmModelId 回填到策略配置的 decisionLlmModelId（仅展示/编辑用） */
export function mergeLegacyDecisionLlm(
  config: StrategyConfig,
  legacyAgentLlmModelId?: number
): StrategyConfig {
  const merged = { ...config }
  const mode = merged.decisionMode ?? 'trader'
  if (mode !== 'rule' && merged.decisionLlmModelId == null && legacyAgentLlmModelId != null) {
    merged.decisionLlmModelId = legacyAgentLlmModelId
  }
  return merged
}

/** 提交时把策略中的决策 LLM 同步到 Agent 基础字段，兼容后端回退链 */
export function syncAgentLlmFromStrategy(payload: CreateAgentDto): CreateAgentDto {
  const cfg = payload.strategyConfig
  if (cfg?.decisionMode === 'trader' && cfg.decisionLlmModelId != null) {
    return { ...payload, llmModelId: cfg.decisionLlmModelId }
  }
  if (cfg?.decisionMode === 'rule') {
    return { ...payload, llmModelId: undefined }
  }
  return payload
}

/** 更新策略配置 DTO */
export interface UpdateStrategyConfigDto {
  strategyConfig: StrategyConfig
}

/** 收益曲线数据点 */
export interface ProfitCurvePoint {
  time: string
  value: string
  cumulative?: string
  cumulativeRate?: string | null
  equity?: string
  unrealizedPnl?: string
  unrealizedPnlRate?: string
}

/** 收益曲线响应 */
export interface AgentProfitCurveRes {
  points: ProfitCurvePoint[]
  period?: string
}

/** 操作类型 */
export type OperationType = 'open_long' | 'open_short' | 'close_long' | 'close_short' | 'adjust' | 'cancel_order' | 'other'

/** Agent 操作记录项（含思维链可内嵌） */
export interface AgentOperationItem {
  id: string
  agentId: string
  type: OperationType
  symbol?: string
  exchange?: ExchangeCode
  side?: 'buy' | 'sell'
  quantity?: string
  price?: string
  reason?: string
  result?: 'success' | 'failed' | 'partial'
  createdAt: string
  /** 思维链详情（可内嵌或单独接口） */
  chainOfThought?: ChainOfThoughtStep[]
}

/** 思维链单步 */
export interface ChainOfThoughtStep {
  step: number
  thought: string
  conclusion?: string
}

/** 操作记录列表响应 */
export interface AgentOperationsRes {
  list: AgentOperationItem[]
  total: number
}

export interface TraderRuntimeEvent {
  id: string
  decisionId?: string
  type: string
  payload: Record<string, unknown>
  occurredAt: string
}

export interface TraderRuntimeRes {
  sessionId: string
  state: Record<string, unknown> | null
  stateRevision: number
  nextReviewAt?: string
  turns: Record<string, unknown>[]
  events: TraderRuntimeEvent[]
}

export interface PositionHistoryItem {
  posId: string
  symbol: string
  instId?: string
  side: 'long' | 'short'
  quantity: string
  maxQuantity?: string
  contracts?: string
  openAvgPrice: string
  closeAvgPrice: string
  realizedPnl: string
  pnl?: string
  pnlRatio?: string | null
  fee?: string | null
  fundingFee?: string | null
  leverage?: string | null
  marginMode?: string | null
  closeType: string
  openTime?: string | null
  closeTime?: string | null
}

export interface PositionHistorySummary {
  total: number
  winCount: number
  lossCount: number
  breakevenCount: number
  winRate: number
  totalRealizedPnl: string
}

export interface PositionHistoryRes {
  list: PositionHistoryItem[]
  total: number
  summary?: PositionHistorySummary
  agentStartedAt?: string | null
  onlyAfterAgentStart?: boolean
  message?: string
}

export interface ExportPlannerPromptResult {
  promptText: string
  marketOverview: Record<string, any>
  capitalSnapshot: Record<string, any>
  schemaTemplate: Record<string, any>
}

export interface SniperRiskDirective {
  trend_alignment: 'with_macro' | 'range_boundary' | 'counter_macro'
  macro_1d_trend: 'bullish' | 'bearish' | 'range'
  grade_code: 'A' | 'B' | 'C'
  grade_label: string
  base_risk_pct: number
  trend_multiplier: number
  capital_multiplier: number
  effective_risk_pct: number
  effective_leverage_cap: number
  min_tp1_close_ratio: number
  allow_scale_in: boolean
  consecutive_losses: number
  auto_downgraded_from_1d: boolean
  blocked_reason?: string | null
  note: string
}

export interface ManualPlaybookPlanPreview {
  index: number
  symbol: string
  scenario_name: string
  direction: 'long' | 'short'
  mid_entry: number
  stop_loss_price: number
  suggested_safe_sl: number
  cancel_if_price?: number | null
  estimated_quantity: number
  estimated_notional_usdt: number
  estimated_margin_usdt: number
  effective_leverage: number
  effective_risk_pct?: number
  effective_tp1_close_ratio?: number
  max_loss_usdt: number
  tp1_profit_usdt: number
  tp2_profit_usdt: number
  total_target_profit_usdt: number
  rr_tp1: number | null
  rr_tp2: number | null
  tp2_move_pct: number
  swing_grade: 'high_value_4h' | 'moderate' | 'low_value_short'
  swing_grade_label: string
  sniper_directive?: SniperRiskDirective
  errors: string[]
  warnings: string[]
}

export interface ManualPlaybookDryRunResult {
  valid: boolean
  errors: string[]
  warnings: string[]
  accountEquityUsdt: number
  availableBalanceUsdt: number
  plans: ManualPlaybookPlanPreview[]
  parsedPayload: Record<string, any>
}

export interface ManualPlaybookPayload {
  raw_json?: string
  revision_summary?: string
  strategic_view?: Record<string, any>
  tactical_view?: Record<string, any>
  action_plans?: Record<string, any>[]
  wakeup_triggers?: Record<string, any>[]
  author_source?: 'manual_form' | 'manual_json' | 'manual_edited'
  planner_model_name?: string
  manual_lock?: boolean
  manual_lock_breach_policy?: 'alert_and_pause' | 'auto_handover_planner'
  preserve_open_positions?: boolean
}

export const agentsApi = {
  getList(): Promise<{ list: AgentListItem[]; total: number }> {
    return request.get('/v1/trading-agents') as Promise<{ list: AgentListItem[]; total: number }>
  },

  getById(id: string): Promise<AgentListItem> {
    return request.get(`/v1/trading-agents/${id}`) as Promise<AgentListItem>
  },

  create(dto: CreateAgentDto): Promise<AgentListItem> {
    return request.post('/v1/trading-agents', dto) as Promise<AgentListItem>
  },

  update(id: string, dto: UpdateAgentDto): Promise<AgentListItem> {
    return request.put(`/v1/trading-agents/${id}`, dto) as Promise<AgentListItem>
  },

  delete(id: string): Promise<void> {
    return request.delete(`/v1/trading-agents/${id}`) as Promise<void>
  },

  setPinned(id: string, pinned: boolean): Promise<{ id: string; isPinned: boolean }> {
    return request.post(`/v1/trading-agents/${id}/pin`, { pinned }) as Promise<{
      id: string
      isPinned: boolean
    }>
  },

  start(id: string): Promise<{ success: boolean; message?: string }> {
    return request.post(`/v1/trading-agents/${id}/start`, undefined, { timeout: 30000 }) as Promise<{
      success: boolean
      message?: string
    }>
  },

  stop(id: string, options?: { closePositions?: boolean }): Promise<{ success: boolean; message?: string }> {
    return request.post(`/v1/trading-agents/${id}/stop`, undefined, {
      ...(options?.closePositions ? { params: { close_positions: true } } : {}),
      timeout: 30000,
    }) as Promise<{ success: boolean; message?: string }>
  },

  getLiveStatus(id: string): Promise<LiveAgentStatusRes> {
    return request.get(`/v1/trading-agents/${id}/live-status`) as Promise<LiveAgentStatusRes>
  },

  triggerDecision(id: string): Promise<{ success: boolean; decision?: Record<string, unknown> }> {
    return request.post(`/v1/trading-agents/${id}/trigger-decision`, undefined, { timeout: 150000 }) as Promise<{
      success: boolean
      decision?: Record<string, unknown>
    }>
  },

  getProfitCurve(id: string, params?: { period?: string; startDate?: string; endDate?: string }): Promise<AgentProfitCurveRes> {
    return request.get(`/v1/trading-agents/${id}/profit-curve`, { params }) as Promise<AgentProfitCurveRes>
  },

  getPositions(id: string): Promise<{ list: import('./positions').PositionListItem[]; total: number }> {
    return request.get(`/v1/trading-agents/${id}/positions`, { timeout: 30000 }) as Promise<{ list: import('./positions').PositionListItem[]; total: number }>
  },

  getPositionHistory(
    id: string,
    params?: { limit?: number; symbol?: string; onlyAgentSymbols?: boolean; onlyAfterAgentStart?: boolean }
  ): Promise<PositionHistoryRes> {
    return request.get(`/v1/trading-agents/${id}/positions/history`, { params, timeout: 30000 }) as Promise<PositionHistoryRes>
  },

  getOrders(id: string, params?: { status?: string; page?: number; pageSize?: number }): Promise<import('./orders').OrderListRes> {
    return request.get(`/v1/trading-agents/${id}/orders`, { params, timeout: 30000 }) as Promise<import('./orders').OrderListRes>
  },

  cancelOrder(id: string, body: { symbol: string; orderId: string; instId?: string }): Promise<{ orderId: string }> {
    return request.post(`/v1/trading-agents/${id}/orders/cancel`, body, { timeout: 30000 }) as Promise<{ orderId: string }>
  },

  cancelAllOrders(id: string): Promise<{ cancelledIds: string[]; errors: string[] }> {
    return request.post(`/v1/trading-agents/${id}/orders/cancel-all`, undefined, { timeout: 30000 }) as Promise<{
      cancelledIds: string[]
      errors: string[]
    }>
  },

  closePosition(
    id: string,
    body: { symbol: string; side: 'long' | 'short'; ratio?: number }
  ): Promise<{ orderId?: string; symbol: string; side: string; quantity?: string; avgPrice?: string }> {
    return request.post(`/v1/trading-agents/${id}/positions/close`, body, { timeout: 30000 }) as Promise<{
      orderId?: string
      symbol: string
      side: string
      quantity?: string
      avgPrice?: string
    }>
  },

  getOperations(id: string, params?: { limit?: number }): Promise<AgentOperationsRes> {
    return request.get(`/v1/trading-agents/${id}/operations`, { params }) as Promise<AgentOperationsRes>
  },

  getTraderRuntime(id: string, params?: { limit?: number }): Promise<TraderRuntimeRes> {
    return request.get(`/v1/trading-agents/${id}/trader-runtime`, { params }) as Promise<TraderRuntimeRes>
  },

  getStrategyConfig(id: string): Promise<{ strategyConfig: StrategyConfig | null }> {
    return request.get(`/v1/trading-agents/${id}/strategy-config`) as Promise<{ strategyConfig: StrategyConfig | null }>
  },

  updateStrategyConfig(id: string, dto: UpdateStrategyConfigDto): Promise<{ success: boolean }> {
    return request.put(`/v1/trading-agents/${id}/strategy-config`, dto) as Promise<{ success: boolean }>
  },

  getPlaybook(id: string): Promise<TradingPlaybook | null> {
    return request.get(`/v1/trading-agents/${id}/playbook`) as Promise<TradingPlaybook | null>
  },

  getPlaybookHistory(id: string, limit = 20): Promise<{ list: TradingPlaybook[]; total: number }> {
    return request.get(`/v1/trading-agents/${id}/playbook/history`, { params: { limit } }) as Promise<{
      list: TradingPlaybook[]
      total: number
    }>
  },

  replanPlaybook(
    id: string,
    body?: { scope?: 'tactical' | 'strategic'; reason?: string }
  ): Promise<TradingPlaybook> {
    return request.post(`/v1/trading-agents/${id}/playbook/replan`, body || {}, {
      timeout: 150000,
    }) as Promise<TradingPlaybook>
  },

  actOnPlan(
    id: string,
    planId: string,
    body: { action: 'pause' | 'resume' | 'void'; reason?: string }
  ): Promise<TradingPlaybook> {
    return request.post(`/v1/trading-agents/${id}/playbook/plans/${planId}/action`, body, {
      timeout: 30000,
    }) as Promise<TradingPlaybook>
  },

  createWakeupTrigger(id: string, body: CreateWakeupTriggerPayload): Promise<TradingPlaybook> {
    return request.post(`/v1/trading-agents/${id}/playbook/triggers`, body, {
      timeout: 30000,
    }) as Promise<TradingPlaybook>
  },

  cancelWakeupTrigger(id: string, triggerId: string): Promise<TradingPlaybook> {
    return request.delete(`/v1/trading-agents/${id}/playbook/triggers/${triggerId}`, {
      timeout: 30000,
    }) as Promise<TradingPlaybook>
  },

  exportPlaybookPrompt(id: string): Promise<ExportPlannerPromptResult> {
    return request.get(`/v1/trading-agents/${id}/playbook/export-prompt`, {
      timeout: 30000,
    }) as Promise<ExportPlannerPromptResult>
  },

  dryRunManualPlaybook(id: string, body: ManualPlaybookPayload): Promise<ManualPlaybookDryRunResult> {
    return request.post(`/v1/trading-agents/${id}/playbook/dry-run`, body, {
      timeout: 30000,
    }) as Promise<ManualPlaybookDryRunResult>
  },

  saveManualPlaybook(id: string, body: ManualPlaybookPayload): Promise<TradingPlaybook> {
    return request.put(`/v1/trading-agents/${id}/playbook/manual`, body, {
      timeout: 30000,
    }) as Promise<TradingPlaybook>
  },

  updatePlaybookLock(
    id: string,
    body: {
      manual_lock: boolean
      manual_lock_breach_policy?: 'alert_and_pause' | 'auto_handover_planner'
      resume_paused_plans?: boolean
    }
  ): Promise<TradingPlaybook> {
    return request.put(`/v1/trading-agents/${id}/playbook/lock`, body, {
      timeout: 30000,
    }) as Promise<TradingPlaybook>
  },

  getDirectives(id: string): Promise<{ list: CommitteeDirective[]; total: number }> {
    return request.get(`/v1/trading-agents/${id}/directives`) as Promise<{ list: CommitteeDirective[]; total: number }>
  },

  createDirective(
    id: string,
    body: { content: string; scope?: 'global' | 'symbol'; symbol?: string }
  ): Promise<CommitteeDirective> {
    return request.post(`/v1/trading-agents/${id}/directives`, body) as Promise<CommitteeDirective>
  },

  deleteDirective(id: string, directiveId: string): Promise<{ success: boolean }> {
    return request.delete(`/v1/trading-agents/${id}/directives/${directiveId}`) as Promise<{ success: boolean }>
  },

  getPostMortems(id: string, limit = 30): Promise<{ list: TradePostMortem[]; total: number }> {
    return request.get(`/v1/trading-agents/${id}/post-mortems`, { params: { limit } }) as Promise<{
      list: TradePostMortem[]
      total: number
    }>
  },

  reconcilePostMortems(id: string): Promise<{ updated: number; total: number }> {
    return request.post(`/v1/trading-agents/${id}/post-mortems/reconcile`, undefined, {
      timeout: 30000,
    }) as Promise<{ updated: number; total: number }>
  },

  getLessons(id: string): Promise<{ list: TraderLesson[]; total: number }> {
    return request.get(`/v1/trading-agents/${id}/lessons`) as Promise<{ list: TraderLesson[]; total: number }>
  },

  createLesson(
    id: string,
    body: { title: string; rule_text: string; category?: string; pinned?: boolean }
  ): Promise<TraderLesson> {
    return request.post(`/v1/trading-agents/${id}/lessons`, body) as Promise<TraderLesson>
  },

  updateLesson(
    id: string,
    lessonId: string,
    body: Partial<{ title: string; rule_text: string; category: string; pinned: boolean; enabled: boolean }>
  ): Promise<TraderLesson> {
    return request.put(`/v1/trading-agents/${id}/lessons/${lessonId}`, body) as Promise<TraderLesson>
  },

  deleteLesson(id: string, lessonId: string): Promise<{ success: boolean }> {
    return request.delete(`/v1/trading-agents/${id}/lessons/${lessonId}`) as Promise<{ success: boolean }>
  },

  getMissedExecutions(
    id: string,
    params?: { days?: number; limit?: number }
  ): Promise<MissedExecutionsRes> {
    return request.get(`/v1/trading-agents/${id}/missed-executions`, { params }) as Promise<MissedExecutionsRes>
  },

  ackMissedExecutions(
    id: string,
    body: { alertIds?: string[]; ackAll?: boolean }
  ): Promise<{ updated: number }> {
    return request.post(`/v1/trading-agents/${id}/missed-executions/ack`, body) as Promise<{ updated: number }>
  },
}
