#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易 Agent 相关 Schema
"""
from datetime import datetime
from typing import Optional, List, Dict, Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator

from models.inner_models.trading_agent_model import (
    TradingAgentStatus,
    TradingStyle,
    TradingCycle,
    PositionDirection,
    OperationType,
    OperationResult
)


# ==================== 策略配置 Schema ====================

class RuleConfigSchema(BaseModel):
    """传统规则决策配置"""
    preset: Optional[str] = Field(
        default=None,
        description="规则预设: balanced_auto, trend_rider, range_scalper, conservative",
    )
    enabledRules: Optional[List[str]] = Field(
        default=None,
        description="启用的规则 ID 列表；不填则使用预设或默认全集",
    )
    disabledRules: Optional[List[str]] = Field(
        default=None,
        description="从预设/默认集中排除的规则 ID",
    )
    composition: str = Field(
        default="priority_stack",
        description="规则组合策略: priority_stack（一期仅支持此项）",
    )
    overrides: Optional[Dict[str, Dict[str, Any]]] = Field(
        default=None,
        description="按规则 ID 覆盖参数",
    )


class TraderConfigSchema(BaseModel):
    """交易员回合运行配置；这些限制资源和执行权限，不评价交易质量。"""

    executionMode: Literal["shadow", "live"] = Field(
        default="shadow",
        description="shadow=只记录订单意图；live=允许送入风险内核和执行层",
    )
    maxToolCallsPerTurn: int = Field(default=6, ge=0, le=20)
    maxOrderRevisionsPerTurn: int = Field(default=1, ge=0, le=3)
    turnTimeoutSeconds: int = Field(default=60, ge=5, le=300)
    cioReplanTimeoutSeconds: int = Field(
        default=210,
        ge=30,
        le=300,
        description="CIO 制定/重估作战计划表的单次 LLM 调用超时时间（秒），默认 210 秒，避免深度思考模型撰写战略研报时提前超时回退",
    )
    defaultReviewIntervalMinutes: int = Field(default=15, ge=1, le=1440)
    requireExplicitConfirm: bool = Field(
        default=False,
        description="为 false 时 RiskKernel 原样批准的提案直接自动提交；为 true 时始终二次询问模型确认",
    )
    enableWakeupGate: bool = Field(
        default=True,
        description="是否启用事件驱动零 Token 预筛选网关（空仓横盘低波时跳过 LLM 调用，显著省流）",
    )
    wakeupMinAtrRatio: float = Field(
        default=0.4,
        ge=0.05,
        le=5.0,
        description="空仓时触发 LLM 唤醒的最小波动倍数（相对 ATR14，默认 0.4）",
    )
    wakeupMinPriceChangePct: float = Field(
        default=0.5,
        ge=0.05,
        le=20.0,
        description="无 ATR 时的最小价格涨跌幅唤醒阈值(%)，默认 0.5%",
    )
    wakeupHeartbeatMinutes: int = Field(
        default=120,
        ge=15,
        le=1440,
        description="即使持续横盘也保底唤醒一次 LLM 的心跳间隔(分钟)，默认 120 分钟",
    )
    defaultOhlcvLimit: int = Field(
        default=30,
        ge=10,
        le=200,
        description="get_ohlcv 工具默认返回 K 线根数（越小越省 Token，默认 30）",
    )
    usePlaybook: bool = Field(
        default=True,
        description="是否启用计划驱动 CIO 作战计划模式（制定长短期计划表 + 零 Token 守望执行 + 自动复盘）",
    )
    tacticalReviewMode: Literal["interval", "fixed_times"] = Field(
        default="fixed_times",
        description="短期战术复核方式：fixed_times=每日固定时刻对齐 1D/12H 收线（默认 08:05 / 20:05 BJT）；interval=固定间隔小时",
    )
    tacticalReviewHours: int = Field(
        default=12,
        ge=1,
        le=168,
        description="短期战术计划表定时复核间隔(小时)，默认 12 小时，可与长期战略拆分以节省 Token",
    )
    tacticalReviewTimes: List[str] = Field(
        default_factory=lambda: ["08:05", "20:05"],
        description="每日固定战术复核时刻列表（HH:MM 格式，默认 08:05 / 20:05 对齐日线与 12H 收盘后 5 分钟）",
    )
    tacticalReviewTimezoneOffsetHours: int = Field(
        default=8,
        ge=-12,
        le=14,
        description="每日固定复核时刻的时区偏移小时（默认 +8 北京时间）",
    )
    strategicReviewDays: int = Field(
        default=7,
        ge=1,
        le=60,
        description="长期战略方向复核间隔(天)，默认 7 天",
    )
    enableWebNewsForPlaybook: bool = Field(
        default=True,
        description="CIO 制定/修订作战计划前是否从「消息面分析」模块异步读取已落库的最新资讯与宏观财经日历（默认开启，零外部网络阻塞）",
    )
    enableMacroCalendarGuard: bool = Field(
        default=True,
        description="是否启用高危宏观事件（非农/CPI/PCE/FOMC）联动：数据前自动复核预挂单避险 + 数据公布后自动触发战术重估",
    )
    macroPreEventReviewMinutes: int = Field(
        default=30,
        ge=5,
        le=180,
        description="高危宏观数据公布前多少分钟自动唤醒 AI 复核当前预挂限价单是否撤单避险（默认 30 分钟）",
    )
    macroPostEventReplanMinutes: int = Field(
        default=15,
        ge=5,
        le=90,
        description="高危宏观数据公布后多少分钟自动触发一次战术重估以消化公布值与新趋势（默认 15 分钟）",
    )
    enableVolatilityShockWakeup: bool = Field(
        default=True,
        description="是否启用 7x24h 零 Token 异常波动紧急唤醒（突发大涨大跌打破低频定时静默立即重估）",
    )
    volatilityShockAtrMultiplier: float = Field(
        default=2.8,
        ge=1.5,
        le=10.0,
        description="异常波动唤醒的 ATR 倍数阈值（单根/实时位移 >= N×ATR，默认 2.8）",
    )
    volatilityShockMinMovePct: float = Field(
        default=3.0,
        ge=0.8,
        le=25.0,
        description="异常波动唤醒的最小绝对涨跌幅阈值(%)，默认 3.0%；在仓静守期需达 1.5 倍极端黑天鹅阈值才打破静守",
    )
    volatilityShockCooldownMinutes: int = Field(
        default=60,
        ge=10,
        le=720,
        description="异常波动紧急唤醒后的冷却防抖分钟数（默认 60 分钟）",
    )
    entryExecutionStyle: Literal["resting_limit", "watcher_confirm"] = Field(
        default="watcher_confirm",
        description="入场执行方式：watcher_confirm=本地零Token守望触价后AI终审（默认）；resting_limit=左侧预挂限价单",
    )
    postConfirmOrderStyle: Literal["market", "maker_pullback"] = Field(
        default="maker_pullback",
        description="入场终审通过后的下单微观执行方式：maker_pullback=在确认K线回撤35%-50%处挂短效Maker限价单（省手续费、防追高）；market=立即市价吃单",
    )
    postConfirmPullbackRatio: float = Field(
        default=0.4,
        ge=0.1,
        le=0.65,
        description="确认后 Maker 回抽限价单的 K 线实体回撤比例（默认 0.40，即 40%）",
    )
    postConfirmLimitExpireMinutes: int = Field(
        default=45,
        ge=5,
        le=240,
        description="确认后短效 Maker 回抽限价单的有效期（分钟，默认 45 分钟即 3 根 15m K 线，超时自动撤单）",
    )
    usePostOnlyForPullback: bool = Field(
        default=True,
        description="确认后回抽限价单是否使用 OKX post_only（只做 Maker，绝不吃单付 Taker 费）",
    )
    freezeTacticalReplanInPosition: bool = Field(
        default=True,
        description="当所有标的均处于持仓静守期且已挂交易所保护单时，冻结常规周期性战术重估，交由交易所 OCO 安静执行",
    )
    requireCandleCloseForPositionGuard: bool = Field(
        default=True,
        description="TP1 达成前，持仓防守哨兵（position_guard）必须经 1H/4H 已收盘实体击穿确认才允许触发或主动离场，严禁盘中毛刺恐慌市价割肉",
    )
    enableChartVision: bool = Field(
        default=False,
        description="是否渲染 K 线图片传给多模态模型看图；默认关闭（直接用精确数值摘要更快更稳、零大图开销）",
    )
    autoLearnLessons: bool = Field(
        default=False,
        description="平仓复盘后是否允许 AI 自动增删改经验纪律库；默认关闭（仅生成复盘报告供人工查阅，避免幻觉自责规则污染策略）",
    )
    preFillAlertDistancePct: float = Field(
        default=0.6,
        ge=0.1,
        le=5.0,
        description="价格逼近预挂限价单多少百分比内时唤醒 AI 复核是否撤单/改价（默认 0.6%）",
    )
    preFillReviewCooldownMinutes: int = Field(
        default=20,
        ge=5,
        le=240,
        description="同一预挂单接近预警复核冷却时间（分钟），默认 20 分钟防止重复消耗 Token",
    )
    watcherPollSeconds: int = Field(
        default=60,
        ge=30,
        le=300,
        description="实盘零 Token 计划守望器轮询间隔(秒)，默认 60 秒（1 分钟）",
    )
    defaultTp1CloseRatio: float = Field(
        default=0.5,
        gt=0.0,
        le=1.0,
        description="触达 TP1 时的默认减仓比例（0-1），默认 0.5（减半仓）",
    )
    moveSlToBreakevenOnTp1: bool = Field(
        default=True,
        description="触达 TP1 减仓后是否自动将剩余仓位止损移至成本保本价（含手续费缓冲）",
    )
    maxLessons: int = Field(
        default=20,
        ge=5,
        le=50,
        description="AI 长期经验纪律库容量上限（默认 20 条，防 Prompt 膨胀）",
    )
    playbookAuthorMode: Literal["auto", "manual_locked"] = Field(
        default="auto",
        description="主计划表主权模式：auto=主脑模型自动巡航规划，manual_locked=人工主计划锁定（屏蔽常规自动重规划，仅运行执行核验与证伪熔断）",
    )
    sniperMode: bool = Field(
        default=True,
        description="极简 4H+ 波段狙击模式（默认开启）：单主脑输出狙击卡后由三维公式自动算仓并直挂交易所原生限价/突破委托+OCO，跳过盘中 AI 入场终审/预挂单复核/持仓复核与自动八股文复盘",
    )
    baseRiskPerTradePct: float = Field(
        default=2.0,
        gt=0.1,
        le=15.0,
        description="单笔基准止损风险占权益比(%)；狙击模式按 R_final = R_base × M_共振 × M_阶段 自动缩放",
    )
    manualLockBreachPolicy: Literal["alert_and_pause", "auto_handover_planner"] = Field(
        default="alert_and_pause",
        description="人工锁定主计划触发战略证伪线或极端黑天鹅时的处置策略：alert_and_pause=撤单暂停并告警，auto_handover_planner=自动解锁移交主脑模型重规划",
    )

    @field_validator("tacticalReviewTimes", mode="before")
    @classmethod
    def _normalize_review_times(cls, v: Any) -> List[str]:
        import re

        if v is None:
            return ["08:05", "20:05"]
        if isinstance(v, str):
            raw_list = [x.strip() for x in re.split(r"[,，\s]+", v) if x.strip()]
        elif isinstance(v, list):
            raw_list = list(v)
        else:
            return ["08:05", "20:05"]
        seen = set()
        parsed = []
        for item in raw_list:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item or "").strip())
            if not m:
                continue
            hh, mm = int(m.group(1)), int(m.group(2))
            label = f"{hh:02d}:{mm:02d}"
            if label not in seen:
                seen.add(label)
                parsed.append((hh, mm, label))
        parsed.sort(key=lambda x: (x[0], x[1]))
        return [x[2] for x in parsed[:12]] or ["08:05", "20:05"]


class HardRiskPolicySchema(BaseModel):
    """不可由交易员绕过的账户、仓位、损失和订单硬约束。"""

    allowedSymbols: Optional[List[str]] = Field(default=None, description="授权交易对白名单")
    allowedDirections: Optional[List[Literal["long", "short"]]] = Field(
        default=None, description="授权持仓方向"
    )
    minOrderNotionalUSDT: Optional[float] = Field(default=None, ge=1.0, description="单笔最小名义金额(USDT)")
    maxOrderNotionalUSDT: Optional[float] = Field(default=None, ge=1.0, description="单笔最大名义金额(USDT)")
    maxOrderMarginUSDT: Optional[float] = Field(default=None, ge=1.0, description="单笔最大保证金(USDT)")
    maxMarginUsagePct: Optional[float] = Field(default=None, ge=1.0, le=100.0, description="最大保证金使用率(%)")
    maxSymbolExposurePct: Optional[float] = Field(default=None, ge=1.0, le=10000.0, description="单标的最大名义敞口(%)")
    maxGrossExposurePct: Optional[float] = Field(default=None, ge=1.0, le=10000.0, description="组合最大总敞口(%)")
    maxRiskPerTradePct: Optional[float] = Field(default=None, gt=0.0, le=50.0, description="单笔最大止损风险占权益比(%)")
    maxPortfolioRiskPct: Optional[float] = Field(default=None, gt=0.0, le=100.0, description="组合最大总止损风险占权益比(%)")
    maxDrawdownPct: Optional[float] = Field(default=None, gt=0.0, le=100.0, description="账户最大回撤熔断阈值(%)")
    maxLeverage: Optional[float] = Field(default=None, ge=1.0, le=125.0, description="最大杠杆硬上限")
    requireProtectiveStop: bool = Field(default=True, description="新增/加仓是否强制要求保护性止损")
    killSwitch: bool = Field(default=False, description="紧急熔断开关：开启后禁止所有交易下单")
    version: Optional[str] = Field(default="hard-risk-v1")

    @model_validator(mode="after")
    def validate_bounds(self) -> "HardRiskPolicySchema":
        if (
            self.minOrderNotionalUSDT is not None
            and self.maxOrderNotionalUSDT is not None
            and self.minOrderNotionalUSDT > self.maxOrderNotionalUSDT
        ):
            raise ValueError("hardRiskPolicy.minOrderNotionalUSDT 不能大于 maxOrderNotionalUSDT")
        if (
            self.maxRiskPerTradePct is not None
            and self.maxPortfolioRiskPct is not None
            and self.maxRiskPerTradePct > self.maxPortfolioRiskPct
        ):
            raise ValueError("hardRiskPolicy.maxRiskPerTradePct 不能大于 maxPortfolioRiskPct")
        return self

    class Config:
        extra = "ignore"


class TargetProfitConfig(BaseModel):
    """目标利润配置"""
    type: str = Field(
        default="percentage",
        description="目标利润类型: 'fixed'=固定金额, 'percentage'=本金百分比"
    )
    value: float = Field(
        default=10.0,
        description="目标利润值（fixed时为USDT金额，percentage时为百分比）"
    )


class StrategyConfigSchema(BaseModel):
    """
    简化的策略配置 - 用户只需配置6个核心参数
    系统会根据这些参数自动推导其他交易策略细节
    """

    @model_validator(mode="before")
    @classmethod
    def reject_removed_llm_mode(cls, value: Any) -> Any:
        if isinstance(value, dict) and "useLLM" in value:
            raise ValueError("useLLM 已废弃；请显式使用 decisionMode=trader 或 rule")
        return value

    # 1. 交易对
    symbols: List[str] = Field(
        default_factory=list, 
        description="交易对列表，如 ['BTCUSDT', 'ETHUSDT']"
    )
    
    # 2. 交易风格（激进/均衡/稳定）
    tradingStyle: TradingStyle = Field(
        default=TradingStyle.BALANCED, 
        description="交易风格: aggressive=激进, balanced=均衡, conservative=稳定"
    )
    
    # 3. 初始本金
    initialCapital: float = Field(
        default=1000.0, 
        ge=10.0,
        description="初始本金(USDT)"
    )
    
    # 4. 目标利润（具体值或本金的百分比）
    targetProfit: TargetProfitConfig = Field(
        default_factory=TargetProfitConfig,
        description="目标利润配置"
    )
    
    # 5. 交易周期（当前系统统一按短线执行，保留字段做兼容）
    tradingCycle: TradingCycle = Field(
        default=TradingCycle.SHORT_TERM,
        description="交易周期（兼容字段）：当前系统统一按 short_term=短线 执行"
    )
    
    # 6. 单次交易上下限
    minOrderAmount: float = Field(
        default=10.0, 
        ge=1.0,
        description="单笔最小交易金额(USDT)"
    )
    maxOrderAmount: Optional[float] = Field(
        default=None,
        gt=0,
        description="（已可选/兼容字段）单笔最大保证金(USDT)；不填时不限制单笔上限，由总保证金占用与杠杆控制",
    )
    pendingOrderMaxBars: int = Field(
        default=6,
        ge=1,
        le=24,
        description="短线限价挂单最多存活的执行周期数，默认 6 根 K 线",
    )
    pendingOrderMaxDistancePct: Optional[float] = Field(
        default=None,
        ge=0.1,
        le=20.0,
        description="活动挂单允许偏离现价的最大百分比；不填时随交易风格推导",
    )
    aggressiveTrendStarterFraction: float = Field(
        default=0.35,
        ge=0.2,
        le=0.5,
        description="激进风格强趋势两段入场中，主动首仓占单笔风险预算的比例",
    )

    # 独立持仓上限；为空时兼容旧配置，继续按交易风格推导。
    maxPositionRatio: Optional[float] = Field(
        default=None,
        ge=1.0,
        le=100.0,
        description="全部持仓最大保证金占账户权益的比例(%)；配置后优先于交易风格预设",
    )

    reducePositionRatio: float = Field(
        default=50.0,
        ge=1.0,
        le=100.0,
        description="模型选择 reduce_long/reduce_short 时，单次减少当前仓位的比例(%)",
    )
    
    # 7. 最大杠杆倍数与合约保证金模式
    maxLeverage: float = Field(
        default=5.0,
        ge=1.0,
        le=125.0,
        description="最大杠杆倍数；激进至少 2x，均衡允许 1x 到上限，稳定固定 1x"
    )
    marginMode: Literal["isolated", "cross"] = Field(
        default="isolated",
        description="合约保证金模式: isolated=逐仓（小资金实盘推荐默认）, cross=全仓",
    )
    
    # 8. 持仓方向限制
    positionDirection: PositionDirection = Field(
        default=PositionDirection.BOTH,
        description="持仓方向: long_only=仅做多, short_only=仅做空, both=均可"
    )
    
    # 备注（可选）
    remark: Optional[str] = Field(
        default=None, 
        description="备注"
    )
    
    decisionMode: Literal["trader", "rule"] = Field(
        default="trader",
        description="决策模式: trader=自主交易员, rule=传统规则引擎",
    )

    traderConfig: TraderConfigSchema = Field(
        default_factory=TraderConfigSchema,
        description="交易员回合预算、复核节奏等运行配置",
    )
    hardRiskPolicy: Optional[HardRiskPolicySchema] = Field(
        default=None,
        description="不可由交易员绕过的账户、仓位、损失和订单硬约束",
    )
    preferences: Optional[Dict[str, Any]] = Field(
        default=None,
        description="仅供交易员参考的目标、持有周期和交易偏好，不作为代码否决条件",
    )

    llmCacheMode: Literal["fresh", "record"] = Field(
        default="fresh",
        description=(
            "回测 LLM 响应处理: fresh=每次调用模型且不读缓存（默认）；"
            "record=每次调用模型并仅保存解析成功的响应，同样不读缓存"
        ),
    )

    ruleConfig: Optional[RuleConfigSchema] = Field(
        default=None,
        description="规则模式配置（decisionMode=rule 时生效）",
    )
    
    # 交易员使用的模型配置（模型是推理引擎，不再对应旧 decisionMode=llm）
    llm: Optional[Dict[str, Any]] = Field(
        default=None,
        description="交易员模型配置；未提供时由运行时使用默认托管模型配置"
    )
    decisionLlmModelId: Optional[int] = Field(
        default=None,
        description="主计划大脑模型管理主键（Planner LLM，负责 4H+ 高价值波段主计划制定）；优先于 Agent 表 llm_model_id",
    )
    executorLlmModelId: Optional[int] = Field(
        default=None,
        description="辅助执行小脑模型管理主键（Executor LLM，如 DeepSeek，负责入场终审/持仓防守/预挂单复核/复盘）；留空时默认复用 decisionLlmModelId",
    )
    decisionLlmTemperature: float = Field(
        default=0.3,
        ge=0.0,
        le=2.0,
        description="决策 LLM 温度",
    )

    # 消息面 / 技术事实（作为交易员可用事实，不是固定信号规则）
    useNewsAnalysis: bool = Field(
        default=False,
        description="是否使用消息面：为 true 时由服务层按 newsIntelligenceAgentId 查询资讯并注入决策 Prompt",
    )
    newsIntelligenceAgentId: Optional[str] = Field(
        default=None,
        description="消息面采集任务 ID（news_intelligence_agents.id），须属于同一用户",
    )
    newsContextMaxItems: int = Field(
        default=15,
        ge=1,
        le=50,
        description="注入决策时最多携带的资讯条数（按 sort_time 倒序，且 sort_time<=决策时点）",
    )
    useTechnicalAnalysis: bool = Field(
        default=False,
        description="是否使用技术面：为 true 时按交易对查询 technical_analysis_records 成功记录并注入",
    )
    marketMode: str = Field(
        default="auto",
        description="市场模式: auto=自动识别趋势/震荡, trend_only=仅做趋势, range_only=仅做震荡",
    )
    rangeRsiLongThreshold: float = Field(
        default=35.0,
        ge=10.0,
        le=50.0,
        description="震荡策略做多 RSI 阈值，低于该值才考虑接下沿做多",
    )
    rangeRsiShortThreshold: float = Field(
        default=65.0,
        ge=50.0,
        le=90.0,
        description="震荡策略做空 RSI 阈值，高于该值才考虑摸上沿做空",
    )
    rangeEntryBandTolerance: float = Field(
        default=0.005,
        ge=0.0,
        le=0.05,
        description="震荡策略入场时距离布林上下轨的容忍比例，例如 0.005 表示 0.5%",
    )
    rangeTakeProfitMode: str = Field(
        default="mid_band",
        description="震荡策略止盈模式: mid_band=布林中轨止盈, opposite_band=对侧轨道止盈",
    )
    technicalAnalysisTimeframe: Optional[str] = Field(
        default=None,
        description=(
            "决策执行节奏参考周期；未配置时回测对齐 K 线 interval，实盘默认 15m；"
            "1m/5m/15m 不单独生成技术报告，仅用于标注执行层"
        ),
    )
    technicalAnalysisContextTimeframes: Optional[List[str]] = Field(
        default=None,
        description="额外纳入决策的高周期背景列表，如 ['1h', '4h', '1d', '1w']；不填则按执行周期自动推导",
    )
    technicalAnalysisLlmModelId: Optional[int] = Field(
        default=None,
        description=(
            "库中无技术面记录时自动拉取分析所用的模型管理主键；"
            "当前 TECHNICAL_ANALYSIS_LLM_ENABLED=False，该字段暂不生效"
        ),
    )
    technicalAnalysisLookbackDays: int = Field(
        default=30,
        ge=1,
        le=365,
        description="自动技术分析 K 线回溯天数",
    )
    technicalAnalysisTemperature: float = Field(
        default=0.3,
        ge=0.0,
        le=2.0,
        description="自动技术分析 LLM 温度",
    )

    @model_validator(mode="after")
    def enforce_style_leverage_policy(self) -> "StrategyConfigSchema":
        if self.tradingStyle == TradingStyle.CONSERVATIVE:
            self.maxLeverage = 1.0
        elif self.tradingStyle == TradingStyle.AGGRESSIVE and self.maxLeverage < 2:
            raise ValueError("激进交易风格必须允许至少 2x 杠杆")
        elif self.tradingStyle == TradingStyle.ULTRA_AGGRESSIVE and self.maxLeverage < 20:
            raise ValueError("超激进交易风格必须允许至少 20x 杠杆")
        if self.maxOrderAmount is not None and self.maxOrderAmount * self.maxLeverage < self.minOrderAmount:
            raise ValueError("单笔最大保证金乘以最大杠杆不能小于单笔最小交易金额")
        return self

    class Config:
        from_attributes = True

    def get_derived_params(self) -> Dict[str, Any]:
        """
        根据用户配置的核心参数，自动推导其他交易策略参数
        这些推导参数供交易引擎内部使用
        """
        derived = {}
        
        # 根据交易风格推导参数
        if self.tradingStyle == TradingStyle.ULTRA_AGGRESSIVE:
            derived["maxPositionRatio"] = 90.0       # 最大持仓比例
            derived["maxDailyTrades"] = 100          # 单日最大交易次数
            derived["priceDeviationUpper"] = 2.5     # 挂单价格偏离上限
            derived["priceDeviationLower"] = 2.5     # 挂单价格偏离下限
            derived["leverage"] = min(25.0, float(self.maxLeverage))
        elif self.tradingStyle == TradingStyle.AGGRESSIVE:
            derived["maxPositionRatio"] = 50.0       # 最大持仓比例
            derived["maxDailyTrades"] = 100          # 单日最大交易次数
            derived["priceDeviationUpper"] = 2.0     # 挂单价格偏离上限
            derived["priceDeviationLower"] = 2.0     # 挂单价格偏离下限
            derived["leverage"] = 5.0                # 默认杠杆
        elif self.tradingStyle == TradingStyle.CONSERVATIVE:
            derived["maxPositionRatio"] = 20.0
            derived["maxDailyTrades"] = 20
            derived["priceDeviationUpper"] = 0.5
            derived["priceDeviationLower"] = 0.5
            derived["leverage"] = 1.0
        else:  # BALANCED
            derived["maxPositionRatio"] = 30.0
            derived["maxDailyTrades"] = 50
            derived["priceDeviationUpper"] = 1.0
            derived["priceDeviationLower"] = 1.0
            derived["leverage"] = 2.0

        # 用户显式配置的持仓比例优先；旧配置缺失时保持 20/30/50 的风格预设。
        if self.maxPositionRatio is not None:
            derived["maxPositionRatio"] = float(self.maxPositionRatio)
        derived["reducePositionRatio"] = float(self.reducePositionRatio)
        
        # 交易风格定义杠杆权限：激进必须使用，均衡可选，稳定固定 1x。
        derived["leverage"] = min(derived["leverage"], self.maxLeverage)
        derived["maxLeverage"] = (
            1.0 if self.tradingStyle == TradingStyle.CONSERVATIVE
            else self.maxLeverage
        )
        derived["positionDirection"] = self.positionDirection.value
        derived["pendingOrderMaxBars"] = self.pendingOrderMaxBars
        derived["pendingOrderMaxDistancePct"] = (
            self.pendingOrderMaxDistancePct
            if self.pendingOrderMaxDistancePct is not None
            else derived["priceDeviationUpper"]
        )
        derived["aggressiveTrendStarterFraction"] = float(
            self.aggressiveTrendStarterFraction
        )
        derived["marketMode"] = self.marketMode
        derived["rangeRsiLongThreshold"] = self.rangeRsiLongThreshold
        derived["rangeRsiShortThreshold"] = self.rangeRsiShortThreshold
        derived["rangeEntryBandTolerance"] = self.rangeEntryBandTolerance
        derived["rangeTakeProfitMode"] = self.rangeTakeProfitMode
        
        # 当前策略统一收敛为短线：忽略中线/长线输入，统一输出更高频的分析参数
        derived["tradingCycle"] = TradingCycle.SHORT_TERM.value
        derived["holdingPeriodHours"] = 8
        derived["analysisTimeframe"] = "15m"
        derived["signalSensitivity"] = "high"
        
        # 计算目标利润的绝对值
        if self.targetProfit.type == "percentage":
            derived["targetProfitAmount"] = self.initialCapital * self.targetProfit.value / 100
        else:
            derived["targetProfitAmount"] = self.targetProfit.value
        
        derived["targetProfitPercentage"] = (derived["targetProfitAmount"] / self.initialCapital) * 100
        
        return derived


def expand_strategy_config_for_backtest(
    config: Optional[Dict[str, Any]],
    *,
    interval: Optional[str] = None,
) -> Dict[str, Any]:
    """
    将用户保存的策略 JSON 与 get_derived_params 合并，供回测引擎使用。

    数据库存的是「简化配置」；leverage 等字段仍由系统推导，maxPositionRatio
    可由用户显式配置，旧配置缺失时按交易风格推导；
    若不合并，VirtualAccount 会按 leverage=1、风控按默认阈值执行。

    若传入 interval 且用户未显式配置 technicalAnalysisTimeframe，
    将执行/分析周期对齐到回测 K 线周期，避免 1h 回测却默认用 15m 语义。
    """
    raw = dict(config or {})
    try:
        schema = StrategyConfigSchema(**raw)
        derived = schema.get_derived_params()
        merged = {**raw, **derived}
    except Exception:
        merged = dict(raw)

    if interval:
        interval_norm = str(interval).strip().lower()
        merged.setdefault("interval", interval_norm)
        if not raw.get("technicalAnalysisTimeframe"):
            merged["technicalAnalysisTimeframe"] = interval_norm
            # get_derived_params 对短线硬编码 analysisTimeframe=15m，回测需覆盖以对齐步进
            merged["analysisTimeframe"] = interval_norm
    return merged


# 实盘与回测共用配置展开入口
expand_strategy_config = expand_strategy_config_for_backtest


# ==================== Trading Agent Schema ====================

class TradingAgentListParams(BaseModel):
    """列表查询参数"""
    status: Optional[TradingAgentStatus] = Field(None, description="运行状态")


class TradingAgentListItem(BaseModel):
    """交易 Agent 列表项"""
    id: str = Field(..., description="Agent ID")
    name: str = Field(..., description="Agent 名称")
    exchangeId: Optional[str] = Field(None, description="交易所账户ID")
    exchange: Optional[str] = Field(None, description="交易所标识")
    exchangeAccountName: Optional[str] = Field(None, description="绑定的交易所账户名称/备注")
    exchangeIsSandbox: Optional[bool] = Field(None, description="绑定交易所账户是否为模拟盘")
    exchangeEnvironment: Optional[str] = Field(None, description="绑定交易所账户环境：sandbox/live")
    exchangeApiKeyMasked: Optional[str] = Field(None, description="绑定交易所账户脱敏 API Key")
    exchangeReadOnly: Optional[bool] = Field(None, description="绑定交易所账户是否只读")
    llmModelId: Optional[int] = Field(None, description="LLM 模型ID")
    llmModelName: Optional[str] = Field(None, description="LLM 模型名称")
    status: TradingAgentStatus = Field(..., description="运行状态")
    remark: Optional[str] = Field(None, description="备注")
    isPinned: bool = Field(False, description="是否置顶（默认进入的 Agent）")
    lastRunAt: Optional[str] = Field(None, description="最近运行时间")
    createdAt: str = Field(..., description="创建时间")
    updatedAt: Optional[str] = Field(None, description="更新时间")
    strategyConfig: Optional[StrategyConfigSchema] = Field(None, description="策略配置")

    class Config:
        from_attributes = True


class TradingAgentListResponse(BaseModel):
    """列表响应"""
    list: List[TradingAgentListItem] = Field(..., description="Agent 列表")
    total: int = Field(..., description="总数")


class CreateTradingAgentRequest(BaseModel):
    """创建交易 Agent 请求"""
    name: str = Field(..., description="Agent 名称", min_length=1, max_length=100)
    exchangeId: Optional[str] = Field(None, description="交易所账户ID")
    llmModelId: Optional[int] = Field(None, description="LLM 模型ID")
    remark: Optional[str] = Field(None, description="备注", max_length=255)
    strategyConfig: Optional[StrategyConfigSchema] = Field(None, description="策略配置")

    class Config:
        json_schema_extra = {
            "example": {
                "name": "BTC趋势跟踪",
                "exchangeId": "exchange-account-id",
                "llmModelId": 1,
                "remark": "测试Agent",
                "strategyConfig": {
                    "symbols": ["BTCUSDT", "ETHUSDT"],
                    "tradingStyle": "balanced",
                    "initialCapital": 1000,
                    "targetProfit": {
                        "type": "percentage",
                        "value": 10
                    },
                    "tradingCycle": "short_term",
                    "minOrderAmount": 10,
                    "maxOrderAmount": 500,
                    "maxLeverage": 5,
                    "positionDirection": "both"
                }
            }
        }


class UpdateTradingAgentRequest(BaseModel):
    """更新交易 Agent 请求"""
    name: Optional[str] = Field(None, description="Agent 名称", max_length=100)
    exchangeId: Optional[str] = Field(None, description="交易所账户ID")
    llmModelId: Optional[int] = Field(None, description="LLM 模型ID")
    remark: Optional[str] = Field(None, description="备注", max_length=255)
    strategyConfig: Optional[StrategyConfigSchema] = Field(None, description="策略配置")


class UpdateStrategyConfigRequest(BaseModel):
    """更新策略配置请求"""
    strategyConfig: StrategyConfigSchema = Field(..., description="策略配置")


# ==================== 操作记录 Schema ====================

class ChainOfThoughtStep(BaseModel):
    """思维链单步"""
    step: int = Field(..., description="步骤序号")
    thought: str = Field(..., description="当前步骤的分析思考")
    conclusion: Optional[str] = Field(None, description="该步骤的结论")


class AgentOperationItem(BaseModel):
    """Agent 操作记录项"""
    id: str = Field(..., description="记录ID")
    agentId: str = Field(..., description="Agent ID")
    type: OperationType = Field(..., description="操作类型")
    symbol: Optional[str] = Field(None, description="交易对")
    side: Optional[str] = Field(None, description="买/卖方向")
    quantity: Optional[str] = Field(None, description="数量")
    price: Optional[str] = Field(None, description="价格")
    reason: Optional[str] = Field(None, description="操作原因")
    result: Optional[OperationResult] = Field(None, description="执行结果")
    createdAt: str = Field(..., description="创建时间")
    chainOfThought: Optional[List[ChainOfThoughtStep]] = Field(None, description="思维链详情")

    class Config:
        from_attributes = True


class AgentOperationsResponse(BaseModel):
    """操作记录列表响应"""
    list: List[AgentOperationItem] = Field(..., description="操作记录列表")
    total: int = Field(..., description="总数")


# ==================== 收益曲线 Schema ====================

class ProfitCurvePoint(BaseModel):
    """收益曲线数据点"""
    time: str = Field(..., description="时间")
    value: str = Field(..., description="当期收益")
    cumulative: Optional[str] = Field(None, description="累计收益")


class AgentProfitCurveResponse(BaseModel):
    """收益曲线响应"""
    points: List[ProfitCurvePoint] = Field(..., description="收益数据点")
    period: Optional[str] = Field(None, description="时间周期")


# ==================== 启停操作响应 ====================

class AgentActionResponse(BaseModel):
    """Agent 启停操作响应"""
    success: bool = Field(..., description="是否成功")
    message: Optional[str] = Field(None, description="消息")
