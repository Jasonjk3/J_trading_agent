import type { ResearchKeyLevels, ResearchKlineBar, ResearchTimeframe } from '@/api/deepResearch'
import type {
  AnalyzedPositionItem,
  CorrelationMatrixData,
  CreatePositionAiDiagnosisDto,
  ExternalPositionHint,
  HealthScoreDimension,
  HistoryPositionInsightsRes,
  HistoryScatterPoint,
  PortfolioAnalysisRes,
  PortfolioHealthScore,
  PortfolioSummaryKpis,
  PositionAiDiagnosisReport,
  PositionAiReportListItem,
  PositionAnalysisAccountOption,
  PositionDetailRes,
  PositionProtectionOrder,
  ProtectionPlanOption,
  SetPositionTpSlDto,
  SetPositionTpSlRes,
  StressTestPositionImpact,
  StressTestReq,
  StressTestRes,
} from '@/api/positionAnalysis'
import type { ExchangeCode, PositionSide } from '@/api/positions'

const MOCK_ACCOUNTS: PositionAnalysisAccountOption[] = [
  {
    accountId: 'acc-okx-main',
    exchange: 'okx',
    remark: 'OKX 主力合约账户',
    totalEqUsd: 42860.5,
    availableUsd: 26310.2,
    frozenUsd: 16550.3,
    positionCount: 4,
    readOnly: false,
  },
  {
    accountId: 'acc-okx-hedge',
    exchange: 'okx',
    remark: 'OKX 稳健对冲子账户',
    totalEqUsd: 18420.0,
    availableUsd: 14180.0,
    frozenUsd: 4240.0,
    positionCount: 2,
    readOnly: false,
  },
]

function hoursAgoIso(hours: number): string {
  return new Date(Date.now() - hours * 3600 * 1000).toISOString()
}

function roundPx(val: number, ref?: number): number {
  const base = Math.abs(ref ?? val)
  const digits = base >= 1000 ? 1 : base >= 100 ? 2 : base >= 1 ? 4 : 5
  return Number(val.toFixed(digits))
}

function createInitialPositions(): AnalyzedPositionItem[] {
  return [
    {
      id: 'acc-okx-main_pos-btc-long',
      accountId: 'acc-okx-main',
      accountRemark: 'OKX 主力合约账户',
      exchange: 'okx',
      symbol: 'BTC-USDT-SWAP',
      instType: 'SWAP',
      side: 'long',
      quantity: 0.48,
      costPrice: 93820.0,
      trueBreakevenPrice: 93965.4,
      markPrice: 96940.0,
      liqPrice: 84620.0,
      liqDistancePct: 12.71,
      liqBufferAtr: 4.38,
      dailyAtrPct: 2.9,
      notional: 46531.2,
      marginUsed: 4653.12,
      lever: 10,
      mgnMode: 'cross',
      unrealizedPnl: 1497.6,
      unrealizedPnlRate: 32.18,
      cumFundingFee: -42.8,
      cumTradeFee: -26.9,
      fundingRatePct: 0.0112,
      estFunding8h: -5.21,
      estFundingDaily: -15.63,
      adlLevel: 2,
      openedAt: hoursAgoIso(52),
      holdHours: 52,
      hasStopLoss: true,
      hasTakeProfit: true,
      protectionOrders: [
        {
          algoId: 'algo-btc-oco-01',
          ordType: 'oco',
          tpTriggerPx: 101500.0,
          slTriggerPx: 94400.0,
          sz: 0.48,
          coveragePct: 100,
          createdAt: hoursAgoIso(18),
        },
      ],
      riskAtStopUsd: 0,
      riskAtStopPct: 0,
      alignmentScore: 84,
      alignmentStatus: 'aligned',
      riskLevel: 'low',
      riskTags: ['保本止损生效', '多周期顺势'],
      betaToBtc: 1.0,
    },
    {
      id: 'acc-okx-main_pos-eth-long',
      accountId: 'acc-okx-main',
      accountRemark: 'OKX 主力合约账户',
      exchange: 'okx',
      symbol: 'ETH-USDT-SWAP',
      instType: 'SWAP',
      side: 'long',
      quantity: 9.5,
      costPrice: 3448.0,
      trueBreakevenPrice: 3461.8,
      markPrice: 3342.5,
      liqPrice: 3112.0,
      liqDistancePct: 6.9,
      liqBufferAtr: 1.57,
      dailyAtrPct: 4.4,
      notional: 31753.75,
      marginUsed: 2116.92,
      lever: 15,
      mgnMode: 'isolated',
      unrealizedPnl: -1002.25,
      unrealizedPnlRate: -47.34,
      cumFundingFee: -58.4,
      cumTradeFee: -19.2,
      fundingRatePct: 0.0185,
      estFunding8h: -5.87,
      estFundingDaily: -17.62,
      adlLevel: 4,
      openedAt: hoursAgoIso(76),
      holdHours: 76,
      hasStopLoss: false,
      hasTakeProfit: false,
      protectionOrders: [],
      riskAtStopUsd: null,
      riskAtStopPct: null,
      alignmentScore: 34,
      alignmentStatus: 'counter',
      riskLevel: 'critical',
      riskTags: ['未设止损', '距强平 < 2 ATR', '15x 高杠杆', '逆短期趋势'],
      betaToBtc: 1.28,
    },
    {
      id: 'acc-okx-main_pos-sol-short',
      accountId: 'acc-okx-main',
      accountRemark: 'OKX 主力合约账户',
      exchange: 'okx',
      symbol: 'SOL-USDT-SWAP',
      instType: 'SWAP',
      side: 'short',
      quantity: 78,
      costPrice: 236.4,
      trueBreakevenPrice: 235.85,
      markPrice: 229.8,
      liqPrice: 274.2,
      liqDistancePct: 19.32,
      liqBufferAtr: 3.12,
      dailyAtrPct: 6.2,
      notional: 17924.4,
      marginUsed: 3584.88,
      lever: 5,
      mgnMode: 'cross',
      unrealizedPnl: 514.8,
      unrealizedPnlRate: 14.36,
      cumFundingFee: 21.6,
      cumTradeFee: -11.4,
      fundingRatePct: 0.0142,
      estFunding8h: 2.55,
      estFundingDaily: 7.64,
      adlLevel: 2,
      openedAt: hoursAgoIso(29),
      holdHours: 29,
      hasStopLoss: true,
      hasTakeProfit: true,
      protectionOrders: [
        {
          algoId: 'algo-sol-oco-02',
          ordType: 'oco',
          tpTriggerPx: 214.0,
          slTriggerPx: 239.5,
          sz: 78,
          coveragePct: 100,
          createdAt: hoursAgoIso(24),
        },
      ],
      riskAtStopUsd: 241.8,
      riskAtStopPct: 0.56,
      alignmentScore: 68,
      alignmentStatus: 'aligned',
      riskLevel: 'low',
      riskTags: ['正资金费收益', '对冲多头敞口'],
      betaToBtc: 1.54,
    },
    {
      id: 'acc-okx-main_pos-doge-long',
      accountId: 'acc-okx-main',
      accountRemark: 'OKX 主力合约账户',
      exchange: 'okx',
      symbol: 'DOGE-USDT-SWAP',
      instType: 'SWAP',
      side: 'long',
      quantity: 42000,
      costPrice: 0.3985,
      trueBreakevenPrice: 0.4002,
      markPrice: 0.3892,
      liqPrice: 0.352,
      liqDistancePct: 9.56,
      liqBufferAtr: 1.33,
      dailyAtrPct: 7.2,
      notional: 16346.4,
      marginUsed: 1362.2,
      lever: 12,
      mgnMode: 'isolated',
      unrealizedPnl: -390.6,
      unrealizedPnlRate: -28.67,
      cumFundingFee: -31.5,
      cumTradeFee: -9.8,
      fundingRatePct: 0.024,
      estFunding8h: -3.92,
      estFundingDaily: -11.77,
      adlLevel: 3,
      openedAt: hoursAgoIso(38),
      holdHours: 38,
      hasStopLoss: false,
      hasTakeProfit: false,
      protectionOrders: [],
      riskAtStopUsd: null,
      riskAtStopPct: null,
      alignmentScore: 46,
      alignmentStatus: 'neutral',
      riskLevel: 'high',
      riskTags: ['未设止损', '高波动山寨', '资金费偏高'],
      betaToBtc: 1.72,
    },
    {
      id: 'acc-okx-hedge_pos-btc-short',
      accountId: 'acc-okx-hedge',
      accountRemark: 'OKX 稳健对冲子账户',
      exchange: 'okx',
      symbol: 'BTC-USDT-SWAP',
      instType: 'SWAP',
      side: 'short',
      quantity: 0.14,
      costPrice: 97450.0,
      trueBreakevenPrice: 97520.0,
      markPrice: 96940.0,
      liqPrice: 128400.0,
      liqDistancePct: 32.45,
      liqBufferAtr: 11.19,
      dailyAtrPct: 2.9,
      notional: 13571.6,
      marginUsed: 4523.87,
      lever: 3,
      mgnMode: 'cross',
      unrealizedPnl: 71.4,
      unrealizedPnlRate: 1.58,
      cumFundingFee: 14.2,
      cumTradeFee: -8.1,
      fundingRatePct: 0.0112,
      estFunding8h: 1.52,
      estFundingDaily: 4.56,
      adlLevel: 1,
      openedAt: hoursAgoIso(19),
      holdHours: 19,
      hasStopLoss: true,
      hasTakeProfit: false,
      protectionOrders: [
        {
          algoId: 'algo-btc-sl-03',
          ordType: 'conditional',
          tpTriggerPx: null,
          slTriggerPx: 99200.0,
          sz: 0.14,
          coveragePct: 100,
          createdAt: hoursAgoIso(19),
        },
      ],
      riskAtStopUsd: 245.0,
      riskAtStopPct: 1.33,
      alignmentScore: 42,
      alignmentStatus: 'counter',
      riskLevel: 'low',
      riskTags: ['低杠杆保护', '套保空单'],
      betaToBtc: 1.0,
    },
    {
      id: 'acc-okx-hedge_pos-arb-long',
      accountId: 'acc-okx-hedge',
      accountRemark: 'OKX 稳健对冲子账户',
      exchange: 'okx',
      symbol: 'ARB-USDT-SWAP',
      instType: 'SWAP',
      side: 'long',
      quantity: 12000,
      costPrice: 0.942,
      trueBreakevenPrice: 0.9445,
      markPrice: 0.986,
      liqPrice: 0.728,
      liqDistancePct: 26.17,
      liqBufferAtr: 4.94,
      dailyAtrPct: 5.3,
      notional: 11832.0,
      marginUsed: 2958.0,
      lever: 4,
      mgnMode: 'isolated',
      unrealizedPnl: 528.0,
      unrealizedPnlRate: 17.85,
      cumFundingFee: -9.6,
      cumTradeFee: -7.1,
      fundingRatePct: 0.0105,
      estFunding8h: -1.24,
      estFundingDaily: -3.73,
      adlLevel: 1,
      openedAt: hoursAgoIso(64),
      holdHours: 64,
      hasStopLoss: true,
      hasTakeProfit: true,
      protectionOrders: [
        {
          algoId: 'algo-arb-oco-04',
          ordType: 'oco',
          tpTriggerPx: 1.12,
          slTriggerPx: 0.935,
          sz: 12000,
          coveragePct: 100,
          createdAt: hoursAgoIso(40),
        },
      ],
      riskAtStopUsd: 84.0,
      riskAtStopPct: 0.46,
      alignmentScore: 79,
      alignmentStatus: 'aligned',
      riskLevel: 'low',
      riskTags: ['结构完好', '高盈亏比'],
      betaToBtc: 1.38,
    },
  ]
}

let mockPositionsState: AnalyzedPositionItem[] = createInitialPositions()

const PAIR_CORR_TABLE: Record<string, number> = {
  'BTC|ETH': 0.89,
  'BTC|SOL': 0.84,
  'BTC|DOGE': 0.79,
  'BTC|ARB': 0.81,
  'ETH|SOL': 0.87,
  'ETH|DOGE': 0.82,
  'ETH|ARB': 0.91,
  'SOL|DOGE': 0.86,
  'SOL|ARB': 0.83,
  'DOGE|ARB': 0.76,
}

function getBaseAsset(symbol: string): string {
  return symbol.split('-')[0].toUpperCase()
}

function lookupCorrelation(symA: string, symB: string): number {
  const a = getBaseAsset(symA)
  const b = getBaseAsset(symB)
  if (a === b) return 1
  return PAIR_CORR_TABLE[`${a}|${b}`] ?? PAIR_CORR_TABLE[`${b}|${a}`] ?? 0.74
}

function ensureExternalPosition(hint?: ExternalPositionHint): AnalyzedPositionItem | null {
  if (!hint?.symbol) return null
  const existing = mockPositionsState.find(
    (p) =>
      (hint.positionId && p.id === hint.positionId) ||
      (p.symbol === hint.symbol && (!hint.side || p.side === hint.side) && (!hint.accountId || p.accountId === hint.accountId))
  )
  if (existing) return existing

  const side: PositionSide = hint.side || 'long'
  const markPrice = Number(hint.markPrice) || 100
  const costPrice = Number(hint.costPrice) || markPrice * (side === 'long' ? 0.985 : 1.015)
  const notional = Number(hint.notional) || 12000
  const quantity = Number(hint.quantity) || Number((notional / markPrice).toFixed(4))
  const unrealizedPnl =
    hint.unrealizedPnl != null && Number.isFinite(hint.unrealizedPnl)
      ? hint.unrealizedPnl
      : (side === 'long' ? markPrice - costPrice : costPrice - markPrice) * quantity
  const lever = 10
  const marginUsed = notional / lever
  const liqPrice = roundPx(side === 'long' ? costPrice * 0.91 : costPrice * 1.09, markPrice)
  const liqDistancePct = Number(((Math.abs(markPrice - liqPrice) / markPrice) * 100).toFixed(2))
  const dailyAtrPct = 4.2
  const liqBufferAtr = Number((liqDistancePct / dailyAtrPct).toFixed(2))

  const synthesized: AnalyzedPositionItem = {
    id: hint.positionId || `ext_${hint.symbol}_${side}`,
    accountId: hint.accountId || MOCK_ACCOUNTS[0].accountId,
    accountRemark: MOCK_ACCOUNTS.find((a) => a.accountId === hint.accountId)?.remark || 'OKX 实盘联动账户',
    exchange: 'okx',
    symbol: hint.symbol,
    instType: hint.symbol.includes('SWAP') ? 'SWAP' : 'MARGIN',
    side,
    quantity,
    costPrice,
    trueBreakevenPrice: roundPx(costPrice * (side === 'long' ? 1.0015 : 0.9985), markPrice),
    markPrice,
    liqPrice,
    liqDistancePct,
    liqBufferAtr,
    dailyAtrPct,
    notional,
    marginUsed,
    lever,
    mgnMode: 'cross',
    unrealizedPnl,
    unrealizedPnlRate: marginUsed > 0 ? Number(((unrealizedPnl / marginUsed) * 100).toFixed(2)) : 0,
    cumFundingFee: -12.4,
    cumTradeFee: -7.2,
    fundingRatePct: 0.012,
    estFunding8h: side === 'long' ? -(notional * 0.00012) : notional * 0.00012,
    estFundingDaily: side === 'long' ? -(notional * 0.00036) : notional * 0.00036,
    adlLevel: 2,
    openedAt: hoursAgoIso(16),
    holdHours: 16,
    hasStopLoss: false,
    hasTakeProfit: false,
    protectionOrders: [],
    riskAtStopUsd: null,
    riskAtStopPct: null,
    alignmentScore: unrealizedPnl >= 0 ? 72 : 41,
    alignmentStatus: unrealizedPnl >= 0 ? 'aligned' : 'counter',
    riskLevel: liqBufferAtr < 2 ? 'high' : 'medium',
    riskTags: ['来自持仓管理联动', '未设止损'],
    betaToBtc: getBaseAsset(hint.symbol) === 'BTC' ? 1.0 : 1.32,
  }
  mockPositionsState = [synthesized, ...mockPositionsState]
  return synthesized
}

function getScopedAccounts(accountId?: string | null): PositionAnalysisAccountOption[] {
  if (accountId) {
    const matched = MOCK_ACCOUNTS.filter((a) => a.accountId === accountId)
    if (matched.length) return matched
  }
  return MOCK_ACCOUNTS
}

function getScopedPositions(params?: {
  accountId?: string | null
  exchange?: ExchangeCode
  side?: PositionSide
}): AnalyzedPositionItem[] {
  return mockPositionsState.filter((p) => {
    if (params?.accountId && p.accountId !== params.accountId) return false
    if (params?.exchange && p.exchange !== params.exchange) return false
    if (params?.side && p.side !== params.side) return false
    return true
  })
}

function computeRiskTags(pos: AnalyzedPositionItem): { riskLevel: AnalyzedPositionItem['riskLevel']; riskTags: string[] } {
  const tags: string[] = []
  let severity = 0

  if (!pos.hasStopLoss) {
    tags.push('未设止损')
    severity += 2
  } else if (pos.riskAtStopUsd !== null && pos.riskAtStopUsd <= 0) {
    tags.push('保本止损生效')
  }

  if (pos.liqBufferAtr !== null && pos.liqBufferAtr < 1.8) {
    tags.push('距强平 < 2 ATR')
    severity += 2
  } else if (pos.liqBufferAtr !== null && pos.liqBufferAtr < 2.8) {
    tags.push('强平缓冲偏紧')
    severity += 1
  }

  if (pos.lever >= 12) {
    tags.push(`${pos.lever}x 高杠杆`)
    severity += 1
  }

  if (pos.alignmentStatus === 'counter') {
    tags.push('逆势持仓')
    severity += 1
  } else if (pos.alignmentStatus === 'aligned' && pos.alignmentScore >= 75) {
    tags.push('多周期顺势')
  }

  if (pos.estFundingDaily > 0) {
    tags.push('正资金费收益')
  } else if (Math.abs(pos.estFundingDaily) > pos.notional * 0.0006) {
    tags.push('资金费偏高')
  }

  const riskLevel: AnalyzedPositionItem['riskLevel'] =
    severity >= 4 ? 'critical' : severity >= 2 ? 'high' : severity >= 1 ? 'medium' : 'low'
  return { riskLevel, riskTags: tags.slice(0, 4) }
}

function buildPortfolioHealth(kpis: PortfolioSummaryKpis, corr: CorrelationMatrixData): PortfolioHealthScore {
  const levScore = Math.max(4, Math.min(25, Math.round(25 - Math.max(0, kpis.effectiveLeverage - 1.5) * 4.2)))
  const slRatio = kpis.positionCount > 0 ? (kpis.positionCount - kpis.unprotectedCount) / kpis.positionCount : 1
  const slScore = Math.round(slRatio * 25)
  const minAtr = kpis.minLiqBufferAtr ?? 5
  const liqScore = minAtr >= 3.5 ? 20 : minAtr >= 2.2 ? 14 : minAtr >= 1.5 ? 9 : 4
  const concPenalty = (kpis.hhiConcentration > 0.35 ? 4 : 0) + (corr.highRiskPairs.length > 0 ? 4 : 0)
  const divScore = Math.max(4, 15 - concPenalty)
  const trendScore = Math.max(3, Math.min(15, Math.round((kpis.weightedAlignmentScore / 100) * 15)))

  const total = Math.max(0, Math.min(100, levScore + slScore + liqScore + divScore + trendScore))
  const grade: PortfolioHealthScore['grade'] = total >= 82 ? 'A' : total >= 68 ? 'B' : total >= 52 ? 'C' : 'D'
  const label = grade === 'A' ? '健康稳健' : grade === 'B' ? '整体可控' : grade === 'C' ? '风险偏高' : '急需减险'

  const dimensions: HealthScoreDimension[] = [
    {
      key: 'leverage',
      label: '杠杆与保证金安全',
      score: levScore,
      maxScore: 25,
      status: levScore >= 19 ? 'good' : levScore >= 13 ? 'warn' : 'danger',
      detail: `有效总杠杆 ${kpis.effectiveLeverage.toFixed(2)}x，保证金占用 ${kpis.marginUsagePct.toFixed(1)}%`,
      suggestion: kpis.effectiveLeverage > 3 ? '建议将有效杠杆降至 2.5x 以内，留足剧烈插针缓冲。' : '当前杠杆水平可控，保持保证金冗余。',
    },
    {
      key: 'protection',
      label: '止损保护完整度',
      score: slScore,
      maxScore: 25,
      status: kpis.unprotectedCount === 0 ? 'good' : kpis.unprotectedCount === 1 ? 'warn' : 'danger',
      detail:
        kpis.unprotectedCount === 0
          ? '全部持仓均已配置交易所止损单'
          : `${kpis.unprotectedCount} / ${kpis.positionCount} 笔持仓处于裸奔无止损状态`,
      suggestion:
        kpis.unprotectedCount > 0
          ? '优先为高杠杆逆势裸仓补设交易所策略止损，杜绝极端穿仓风险。'
          : '止损覆盖完整，可随盈利推进逐步上移保本损。',
    },
    {
      key: 'liquidation',
      label: '强平 ATR 安全缓冲',
      score: liqScore,
      maxScore: 20,
      status: minAtr >= 3 ? 'good' : minAtr >= 1.8 ? 'warn' : 'danger',
      detail:
        kpis.minLiqBufferAtr != null
          ? `全组合最近强平缓冲仅 ${kpis.minLiqBufferAtr.toFixed(2)}x 日内 ATR（距强平 ${kpis.minLiqDistancePct?.toFixed(1)}%）`
          : '当前无强平风险',
      suggestion: minAtr < 2 ? '存在单日剧烈波动即触及强平的仓位，建议减仓或追加保证金。' : '强平安全垫整体充足。',
    },
    {
      key: 'correlation',
      label: '分散度与相关性风险',
      score: divScore,
      maxScore: 15,
      status: corr.highRiskPairs.length === 0 ? 'good' : 'warn',
      detail: `平均两两相关性 ${corr.avgPairwiseCorr.toFixed(2)}，HHI 集中度 ${(kpis.hhiConcentration * 100).toFixed(0)}%`,
      suggestion:
        corr.highRiskPairs.length > 0
          ? '多头持仓高度同向共振，建议削弱高 Beta 山寨仓位或维持空单对冲。'
          : '币种分散度良好，相关性可控。',
    },
    {
      key: 'trend',
      label: '顺势度与资金费效率',
      score: trendScore,
      maxScore: 15,
      status: trendScore >= 11 ? 'good' : trendScore >= 8 ? 'warn' : 'danger',
      detail: `市值加权顺势度 ${kpis.weightedAlignmentScore}/100，预计日资金费 ${kpis.estFundingDailyTotal >= 0 ? '+' : ''}${kpis.estFundingDailyTotal.toFixed(1)} USDT`,
      suggestion:
        kpis.estFundingDailyTotal < -25
          ? '多头持仓每日资金费磨损较明显，若横盘超 48 小时需收缩弱势多单。'
          : '整体持仓方向与资金费效率基本合理。',
    },
  ]

  const summary =
    kpis.unprotectedCount > 0
      ? `当前组合综合评分 ${total} 分（${label}）：存在 ${kpis.unprotectedCount} 笔未设止损仓位，且最低强平缓冲仅 ${minAtr.toFixed(2)} ATR，建议优先处理高风险裸仓。`
      : `当前组合综合评分 ${total} 分（${label}）：全仓均已设置止损保护，净敞口与杠杆水平处于健康区间。`

  return { total, grade, label, summary, dimensions }
}

function buildCorrelation(positions: AnalyzedPositionItem[]): CorrelationMatrixData {
  const uniqueSymbols = Array.from(new Set(positions.map((p) => p.symbol)))
  if (!uniqueSymbols.includes('BTC-USDT-SWAP')) {
    uniqueSymbols.unshift('BTC-USDT-SWAP')
  }
  const matrix = uniqueSymbols.map((a) => uniqueSymbols.map((b) => lookupCorrelation(a, b)))

  let pairSum = 0
  let pairCount = 0
  const totalNotional = positions.reduce((s, p) => s + p.notional, 0) || 1
  const highRiskPairs: CorrelationMatrixData['highRiskPairs'] = []

  for (let i = 0; i < positions.length; i += 1) {
    for (let j = i + 1; j < positions.length; j += 1) {
      const p1 = positions[i]
      const p2 = positions[j]
      if (p1.symbol === p2.symbol) continue
      const corr = lookupCorrelation(p1.symbol, p2.symbol)
      pairSum += corr
      pairCount += 1
      const combinedSharePct = Number((((p1.notional + p2.notional) / totalNotional) * 100).toFixed(1))
      const sameDirection = p1.side === p2.side
      if (sameDirection && corr >= 0.8 && combinedSharePct >= 30) {
        highRiskPairs.push({
          symbolA: p1.symbol,
          symbolB: p2.symbol,
          correlation: corr,
          combinedSharePct,
          sameDirection,
          warning: `${getBaseAsset(p1.symbol)} 与 ${getBaseAsset(p2.symbol)} 同为${p1.side === 'long' ? '多头' : '空头'}且相关性达 ${corr.toFixed(2)}，合计占名义敞口 ${combinedSharePct}%，下跌时易同步回撤。`,
        })
      }
    }
  }

  return {
    symbols: uniqueSymbols,
    matrix,
    avgPairwiseCorr: pairCount > 0 ? Number((pairSum / pairCount).toFixed(2)) : 0,
    highRiskPairs,
  }
}

function computePortfolioSnapshot(params?: {
  accountId?: string | null
  exchange?: ExchangeCode
  side?: PositionSide
  externalHint?: ExternalPositionHint
}): PortfolioAnalysisRes {
  if (params?.externalHint?.symbol) {
    ensureExternalPosition(params.externalHint)
  }

  const scopedAccounts = getScopedAccounts(params?.accountId)
  const positions = getScopedPositions(params)

  const totalEquityUsd = scopedAccounts.reduce((s, a) => s + a.totalEqUsd, 0) || 1
  const availableUsd = scopedAccounts.reduce((s, a) => s + a.availableUsd, 0)
  const marginUsedUsd = positions.reduce((s, p) => s + p.marginUsed, 0)
  const longExposureUsd = positions.filter((p) => p.side === 'long').reduce((s, p) => s + p.notional, 0)
  const shortExposureUsd = positions.filter((p) => p.side === 'short').reduce((s, p) => s + p.notional, 0)
  const grossExposureUsd = longExposureUsd + shortExposureUsd
  const netExposureUsd = longExposureUsd - shortExposureUsd
  const totalUnrealizedPnl = positions.reduce((s, p) => s + p.unrealizedPnl, 0)
  const unprotectedCount = positions.filter((p) => !p.hasStopLoss).length
  const riskAtStopUsd = positions.reduce((s, p) => s + Math.max(0, p.riskAtStopUsd ?? p.marginUsed * 0.45), 0)
  const liqDists = positions.map((p) => p.liqDistancePct).filter((v): v is number => v !== null)
  const liqAtrs = positions.map((p) => p.liqBufferAtr).filter((v): v is number => v !== null)
  const estFunding8hTotal = positions.reduce((s, p) => s + p.estFunding8h, 0)
  const estFundingDailyTotal = positions.reduce((s, p) => s + p.estFundingDaily, 0)
  const btcEquivalentExposureUsd = positions.reduce(
    (s, p) => s + (p.side === 'long' ? 1 : -1) * p.notional * p.betaToBtc,
    0
  )

  const symbolTotals = new Map<string, number>()
  positions.forEach((p) => symbolTotals.set(p.symbol, (symbolTotals.get(p.symbol) ?? 0) + p.notional))
  let hhi = 0
  if (grossExposureUsd > 0) {
    symbolTotals.forEach((val) => {
      const share = val / grossExposureUsd
      hhi += share * share
    })
  }

  const weightedAlignmentScore =
    grossExposureUsd > 0
      ? Math.round(positions.reduce((s, p) => s + p.alignmentScore * p.notional, 0) / grossExposureUsd)
      : 70

  const kpis: PortfolioSummaryKpis = {
    totalEquityUsd: Number(totalEquityUsd.toFixed(2)),
    availableUsd: Number(availableUsd.toFixed(2)),
    marginUsedUsd: Number(marginUsedUsd.toFixed(2)),
    marginUsagePct: Number(((marginUsedUsd / totalEquityUsd) * 100).toFixed(1)),
    grossExposureUsd: Number(grossExposureUsd.toFixed(2)),
    longExposureUsd: Number(longExposureUsd.toFixed(2)),
    shortExposureUsd: Number(shortExposureUsd.toFixed(2)),
    netExposureUsd: Number(netExposureUsd.toFixed(2)),
    netExposurePct: Number(((netExposureUsd / totalEquityUsd) * 100).toFixed(1)),
    effectiveLeverage: Number((grossExposureUsd / totalEquityUsd).toFixed(2)),
    totalUnrealizedPnl: Number(totalUnrealizedPnl.toFixed(2)),
    totalUnrealizedPnlPct: Number(((totalUnrealizedPnl / totalEquityUsd) * 100).toFixed(2)),
    positionCount: positions.length,
    unprotectedCount,
    riskAtStopUsd: Number(riskAtStopUsd.toFixed(2)),
    riskAtStopPct: Number(((riskAtStopUsd / totalEquityUsd) * 100).toFixed(2)),
    minLiqDistancePct: liqDists.length ? Math.min(...liqDists) : null,
    minLiqBufferAtr: liqAtrs.length ? Math.min(...liqAtrs) : null,
    estFunding8hTotal: Number(estFunding8hTotal.toFixed(2)),
    estFundingDailyTotal: Number(estFundingDailyTotal.toFixed(2)),
    btcEquivalentExposureUsd: Number(btcEquivalentExposureUsd.toFixed(2)),
    hhiConcentration: Number(hhi.toFixed(3)),
    weightedAlignmentScore,
  }

  const correlation = buildCorrelation(positions)
  const health = buildPortfolioHealth(kpis, correlation)

  const accountCounts = new Map<string, number>()
  mockPositionsState.forEach((p) => accountCounts.set(p.accountId, (accountCounts.get(p.accountId) ?? 0) + 1))
  const accounts = MOCK_ACCOUNTS.map((a) => ({
    ...a,
    positionCount: accountCounts.get(a.accountId) ?? a.positionCount,
  }))

  return {
    asOf: new Date().toISOString(),
    accounts,
    selectedAccountId: params?.accountId || null,
    health,
    kpis,
    positions,
    correlation,
  }
}

export async function mockGetPortfolioAnalysis(params?: {
  accountId?: string | null
  exchange?: ExchangeCode
  side?: PositionSide
  corrWindowDays?: number
  externalHint?: ExternalPositionHint
}): Promise<PortfolioAnalysisRes> {
  await new Promise((r) => setTimeout(r, 180))
  return computePortfolioSnapshot(params)
}

export async function mockRunStressTest(req: StressTestReq): Promise<StressTestRes> {
  const snapshot = computePortfolioSnapshot({ accountId: req.accountId })
  const volMult = req.volatilityMultiplier ?? 1
  const impacts: StressTestPositionImpact[] = []
  let projectedPnlDelta = 0
  let liquidationCount = 0
  let stopLossCount = 0

  for (const pos of snapshot.positions) {
    const movePct = req.btcShockPct * pos.betaToBtc * volMult
    let targetPrice = Math.max(pos.markPrice * 0.05, pos.markPrice * (1 + movePct / 100))
    const slPx = pos.protectionOrders.find((o) => o.slTriggerPx != null)?.slTriggerPx ?? null
    const tpPx = pos.protectionOrders.find((o) => o.tpTriggerPx != null)?.tpTriggerPx ?? null

    let triggeredStatus: StressTestPositionImpact['triggeredStatus'] = 'safe'
    let triggerPrice: number | null = null
    let note = '仍在安全波动区间内'

    const hitsStop =
      req.respectStopLoss &&
      slPx !== null &&
      ((pos.side === 'long' && targetPrice <= slPx) || (pos.side === 'short' && targetPrice >= slPx))

    const hitsTp =
      req.respectStopLoss &&
      tpPx !== null &&
      ((pos.side === 'long' && targetPrice >= tpPx) || (pos.side === 'short' && targetPrice <= tpPx))

    const hitsLiq =
      pos.liqPrice !== null &&
      ((pos.side === 'long' && targetPrice <= pos.liqPrice) || (pos.side === 'short' && targetPrice >= pos.liqPrice))

    if (hitsStop && slPx !== null) {
      const liqBeforeStop =
        pos.liqPrice !== null &&
        ((pos.side === 'long' && pos.liqPrice > slPx) || (pos.side === 'short' && pos.liqPrice < slPx))
      if (liqBeforeStop) {
        triggeredStatus = 'liquidation'
        triggerPrice = pos.liqPrice
        targetPrice = pos.liqPrice!
        liquidationCount += 1
        note = '强平价先于止损价触发，将直接爆仓！'
      } else {
        triggeredStatus = 'stop_loss'
        triggerPrice = slPx
        targetPrice = slPx
        stopLossCount += 1
        note = `于止损位 ${roundPx(slPx, pos.markPrice)} 截断亏损`
      }
    } else if (hitsLiq && pos.liqPrice !== null) {
      triggeredStatus = 'liquidation'
      triggerPrice = pos.liqPrice
      targetPrice = pos.liqPrice
      liquidationCount += 1
      note = pos.hasStopLoss ? '穿透强平线，触发强制平仓' : '裸仓未设止损，冲击将直接击穿强平价！'
    } else if (hitsTp && tpPx !== null) {
      triggeredStatus = 'take_profit'
      triggerPrice = tpPx
      targetPrice = tpPx
      note = `触及预设止盈位 ${roundPx(tpPx, pos.markPrice)} 自动落袋`
    }

    const signedDir = pos.side === 'long' ? 1 : -1
    const delta =
      triggeredStatus === 'liquidation'
        ? -(pos.marginUsed + Math.max(0, pos.unrealizedPnl))
        : (targetPrice - pos.markPrice) * pos.quantity * signedDir

    projectedPnlDelta += delta
    impacts.push({
      positionId: pos.id,
      symbol: pos.symbol,
      side: pos.side,
      lever: pos.lever,
      betaToBtc: pos.betaToBtc,
      notional: pos.notional,
      projectedMovePct: Number(movePct.toFixed(2)),
      projectedPrice: roundPx(targetPrice, pos.markPrice),
      projectedPnlDelta: Number(delta.toFixed(2)),
      projectedTotalPnl: Number((pos.unrealizedPnl + delta).toFixed(2)),
      triggeredStatus,
      triggerPrice,
      note,
    })
  }

  impacts.sort((a, b) => a.projectedPnlDelta - b.projectedPnlDelta)
  const projectedEquityUsd = Math.max(0, snapshot.kpis.totalEquityUsd + projectedPnlDelta)
  const projectedEquityChangePct =
    snapshot.kpis.totalEquityUsd > 0 ? (projectedPnlDelta / snapshot.kpis.totalEquityUsd) * 100 : 0
  const projectedMarginUsagePct =
    projectedEquityUsd > 0 ? Math.min(200, (snapshot.kpis.marginUsedUsd / projectedEquityUsd) * 100) : 200

  return {
    btcShockPct: req.btcShockPct,
    respectStopLoss: req.respectStopLoss,
    currentEquityUsd: snapshot.kpis.totalEquityUsd,
    projectedPnlDelta: Number(projectedPnlDelta.toFixed(2)),
    projectedEquityUsd: Number(projectedEquityUsd.toFixed(2)),
    projectedEquityChangePct: Number(projectedEquityChangePct.toFixed(2)),
    projectedMarginUsagePct: Number(projectedMarginUsagePct.toFixed(1)),
    liquidationCount,
    stopLossCount,
    impacts,
  }
}

function generateMockKlines(
  endPrice: number,
  timeframe: ResearchTimeframe,
  trend: 'up' | 'down' | 'range',
  seed: number,
  count = 72
): ResearchKlineBar[] {
  const stepSecMap: Record<ResearchTimeframe, number> = {
    '15m': 900,
    '1h': 3600,
    '4h': 14400,
    '1d': 86400,
  }
  const volMap: Record<ResearchTimeframe, number> = {
    '15m': 0.0038,
    '1h': 0.008,
    '4h': 0.015,
    '1d': 0.026,
  }
  const stepSec = stepSecMap[timeframe]
  const vol = volMap[timeframe]
  const now = Date.now()
  let state = seed * 7919 + timeframe.charCodeAt(0) * 104729
  const rand = () => {
    state = (state * 1664525 + 1013904223) % 4294967296
    return state / 4294967296
  }

  const closes: number[] = [100]
  const drift = trend === 'up' ? vol * 0.14 : trend === 'down' ? -vol * 0.14 : 0
  for (let i = 1; i < count; i += 1) {
    const wave = Math.sin(i / 6 + seed) * vol * 0.35
    const shock = (rand() - 0.49) * vol * 1.4
    closes.push(Math.max(10, closes[i - 1] * (1 + drift + wave * 0.35 + shock)))
  }

  const ratio = endPrice / closes[closes.length - 1]
  const bars: ResearchKlineBar[] = []
  let prev = closes[0] * ratio
  for (let i = 0; i < count; i += 1) {
    const ts = new Date(now - (count - 1 - i) * stepSec * 1000).toISOString()
    const close = roundPx(closes[i] * ratio, endPrice)
    const open = i === 0 ? roundPx(close * (1 + (rand() - 0.5) * vol * 0.4), endPrice) : prev
    const high = roundPx(Math.max(open, close) * (1 + rand() * vol * 0.7), endPrice)
    const low = roundPx(Math.max(0.00001, Math.min(open, close) * (1 - rand() * vol * 0.7)), endPrice)
    const volume = Math.round((900 + rand() * 3400) * (1 + (Math.abs(close - open) / Math.max(open, 0.0001)) * 35))
    bars.push({ time: ts, open, high, low, close, volume })
    prev = close
  }
  return bars
}

function buildProtectionPlans(pos: AnalyzedPositionItem, equityUsd: number, keyLevels: ResearchKeyLevels): ProtectionPlanOption[] {
  const atrAbs = pos.markPrice * (pos.dailyAtrPct / 100)
  const dir = pos.side === 'long' ? 1 : -1

  const makePlan = (
    key: ProtectionPlanOption['key'],
    label: string,
    description: string,
    slPx: number,
    tp1Px: number,
    tp2Px: number,
    recommended: boolean
  ): ProtectionPlanOption => {
    const slPrice = roundPx(slPx, pos.markPrice)
    const tp1Price = roundPx(tp1Px, pos.markPrice)
    const tp2Price = roundPx(tp2Px, pos.markPrice)
    const pnlAtSl = (slPrice - pos.costPrice) * pos.quantity * dir
    const maxLossUsd = Number(Math.max(0, -pnlAtSl).toFixed(2))
    const maxLossPctOfEquity = Number(((maxLossUsd / Math.max(equityUsd, 1)) * 100).toFixed(2))
    const expectedProfit1Usd = Number(Math.max(0, (tp1Price - pos.markPrice) * pos.quantity * dir).toFixed(2))
    const riskFromMark = Math.max(Math.abs(pos.markPrice - slPrice), pos.markPrice * 0.002)
    const rewardFromMark = Math.abs(tp1Price - pos.markPrice)
    const riskRewardRatio = Number((rewardFromMark / riskFromMark).toFixed(2))

    return {
      key,
      label,
      description,
      stopLossPrice: slPrice,
      takeProfit1Price: tp1Price,
      takeProfit2Price: tp2Price,
      maxLossUsd,
      maxLossPctOfEquity,
      expectedProfit1Usd,
      riskRewardRatio,
      recommended,
    }
  }

  const plans: ProtectionPlanOption[] = [
    makePlan(
      'tight',
      '保守紧止损（0.8×ATR）',
      '快速控制下行回撤，适合高杠杆或逆势仓位防守。',
      pos.markPrice - dir * atrAbs * 0.8,
      pos.markPrice + dir * atrAbs * 1.4,
      pos.markPrice + dir * atrAbs * 2.4,
      pos.riskLevel === 'critical' || pos.riskLevel === 'high'
    ),
    makePlan(
      'standard',
      '结构位标准风控（推荐）',
      '贴合量化支撑/阻力结构失效位，避免被日内噪音轻易扫损。',
      pos.side === 'long' ? keyLevels.strongSupport[0] * 0.994 : keyLevels.strongResistance[0] * 1.006,
      pos.side === 'long' ? keyLevels.strongResistance[0] : keyLevels.strongSupport[0],
      pos.side === 'long' ? keyLevels.strongResistance[1] ?? keyLevels.strongResistance[0] * 1.04 : keyLevels.strongSupport[1] ?? keyLevels.strongSupport[0] * 0.96,
      pos.riskLevel !== 'critical' && pos.riskLevel !== 'high'
    ),
    makePlan(
      'swing',
      '波段宽幅止损（1.8×ATR）',
      '为趋势波段留出充分洗盘空间，需配合低杠杆使用。',
      pos.markPrice - dir * atrAbs * 1.8,
      pos.markPrice + dir * atrAbs * 2.6,
      pos.markPrice + dir * atrAbs * 4.2,
      false
    ),
  ]

  if (pos.unrealizedPnl > 0) {
    plans.unshift(
      makePlan(
        'breakeven',
        '移动保本止损（锁定零回撤）',
        '将止损上移至真实保本价上方，确保本笔盈利单不再转亏。',
        pos.trueBreakevenPrice + dir * pos.markPrice * 0.002,
        pos.side === 'long' ? keyLevels.strongResistance[0] : keyLevels.strongSupport[0],
        pos.side === 'long' ? keyLevels.strongResistance[1] ?? pos.markPrice * 1.06 : keyLevels.strongSupport[1] ?? pos.markPrice * 0.94,
        true
      )
    )
  }

  return plans
}

export async function mockGetPositionDetail(params: {
  accountId?: string | null
  positionId?: string | null
  symbol?: string | null
  side?: PositionSide | null
  externalHint?: ExternalPositionHint
}): Promise<PositionDetailRes> {
  await new Promise((r) => setTimeout(r, 160))

  if (params.externalHint?.symbol) {
    ensureExternalPosition(params.externalHint)
  }

  let pos =
    mockPositionsState.find((p) => params.positionId && p.id === params.positionId) ||
    mockPositionsState.find(
      (p) =>
        params.symbol &&
        p.symbol === params.symbol &&
        (!params.side || p.side === params.side) &&
        (!params.accountId || p.accountId === params.accountId)
    ) ||
    mockPositionsState.find((p) => !params.accountId || p.accountId === params.accountId) ||
    mockPositionsState[0]

  const accountEquityUsd =
    MOCK_ACCOUNTS.find((a) => a.accountId === pos.accountId)?.totalEqUsd ?? MOCK_ACCOUNTS[0].totalEqUsd

  const seed = pos.symbol.split('').reduce((acc, ch) => acc + ch.charCodeAt(0), 0)
  const dirTrend: 'up' | 'down' | 'range' =
    pos.alignmentStatus === 'aligned'
      ? pos.side === 'long'
        ? 'up'
        : 'down'
      : pos.alignmentStatus === 'counter'
        ? pos.side === 'long'
          ? 'down'
          : 'up'
        : 'range'

  const klineSeries: Record<ResearchTimeframe, ResearchKlineBar[]> = {
    '1d': generateMockKlines(pos.markPrice, '1d', dirTrend, seed + 1),
    '4h': generateMockKlines(pos.markPrice, '4h', dirTrend, seed + 2),
    '1h': generateMockKlines(pos.markPrice, '1h', pos.unrealizedPnl >= 0 ? (pos.side === 'long' ? 'up' : 'down') : 'range', seed + 3),
    '15m': generateMockKlines(pos.markPrice, '15m', 'range', seed + 4),
  }

  const atr = pos.markPrice * (pos.dailyAtrPct / 100)
  const keyLevels: ResearchKeyLevels = {
    strongResistance: [roundPx(pos.markPrice + atr * 1.15, pos.markPrice), roundPx(pos.markPrice + atr * 2.25, pos.markPrice)],
    pivotPrice: roundPx(pos.markPrice * (pos.side === 'long' ? 0.992 : 1.008), pos.markPrice),
    strongSupport: [roundPx(pos.markPrice - atr * 1.05, pos.markPrice), roundPx(pos.markPrice - atr * 2.1, pos.markPrice)],
    watchZone: [roundPx(pos.markPrice - atr * 0.4, pos.markPrice), roundPx(pos.markPrice + atr * 0.45, pos.markPrice)],
    invalidationPrice: roundPx(pos.side === 'long' ? pos.markPrice - atr * 1.35 : pos.markPrice + atr * 1.35, pos.markPrice),
  }

  const h1Bars = klineSeries['1h']
  const openIdx = Math.max(8, h1Bars.length - Math.min(48, Math.max(6, Math.round(pos.holdHours))))
  const addIdx = Math.min(h1Bars.length - 5, openIdx + 12)
  const tradeMarkers: PositionDetailRes['tradeMarkers'] = [
    {
      id: `mk-open-${pos.id}`,
      time: h1Bars[openIdx].time,
      action: pos.side === 'long' ? 'open_long' : 'open_short',
      label: pos.side === 'long' ? '开多建仓' : '开空建仓',
      price: roundPx(pos.costPrice * (pos.side === 'long' ? 0.996 : 1.004), pos.markPrice),
      quantity: Number((pos.quantity * 0.65).toFixed(4)),
      source: pos.symbol.startsWith('BTC') ? 'agent' : 'manual',
    },
    {
      id: `mk-add-${pos.id}`,
      time: h1Bars[addIdx].time,
      action: pos.side === 'long' ? 'add_long' : 'add_short',
      label: pos.side === 'long' ? '回踩加多' : '反弹加空',
      price: roundPx(pos.costPrice * (pos.side === 'long' ? 1.006 : 0.994), pos.markPrice),
      quantity: Number((pos.quantity * 0.35).toFixed(4)),
      source: 'manual',
    },
  ]

  const isProfit = pos.unrealizedPnl >= 0
  const dir = pos.side === 'long' ? 1 : -1
  const mfeMovePct = isProfit ? Math.max(Math.abs(pos.unrealizedPnlRate) * 1.32, 18) : 14.5
  const maeMovePct = isProfit ? -6.8 : Math.min(pos.unrealizedPnlRate * 1.18, -18)
  const mfePnlUsd = Number(((pos.marginUsed * mfeMovePct) / 100).toFixed(2))
  const maePnlUsd = Number(((pos.marginUsed * maeMovePct) / 100).toFixed(2))
  const mfePrice = roundPx(pos.costPrice + (dir * mfePnlUsd) / Math.max(pos.quantity, 0.0001), pos.markPrice)
  const maePrice = roundPx(pos.costPrice + (dir * maePnlUsd) / Math.max(pos.quantity, 0.0001), pos.markPrice)
  const profitGivebackPct =
    mfePnlUsd > 0 && pos.unrealizedPnl < mfePnlUsd
      ? Number((((mfePnlUsd - pos.unrealizedPnl) / mfePnlUsd) * 100).toFixed(1))
      : 0

  const isBtc = pos.symbol.startsWith('BTC')
  const origin: PositionDetailRes['origin'] = isBtc
    ? {
        source: 'agent',
        agentId: 'agent-trend-01',
        agentName: 'BTC 趋势共振交易 Agent',
        openedReason: '日线与 4H 多头排列共振，回踩 EMA20 缩量企稳后自动分批建仓',
        originalThesis: 'ETF 净流入配合突破回踩确认，目标测试 101,500 阻力带；若有效跌破 92,800 则多头结构破坏离场。',
        plannedTpPrice: 101500,
        plannedSlPrice: 92800,
        thesisStatus: 'intact',
        thesisCheckNote: '当前价格稳步运行在均线与开仓成本上方，多周期结构完好且已将止损上移至保本位上方。',
      }
    : {
        source: 'manual',
        openedReason:
          pos.side === 'long'
            ? '博弈盘中急跌反抽与补涨机会，左侧分批入场'
            : '高位放量滞涨且资金费率过热，建立对冲空单平滑账户回撤',
        originalThesis:
          pos.side === 'long'
            ? '预期跟随 BTC 走强完成箱体突破，但入场后未及时挂出硬止损。'
            : '利用相对弱势标的做空对冲，锁定组合 Beta 风险。',
        plannedTpPrice: pos.protectionOrders[0]?.tpTriggerPx ?? null,
        plannedSlPrice: pos.protectionOrders[0]?.slTriggerPx ?? null,
        thesisStatus: pos.alignmentStatus === 'counter' ? 'invalidated' : pos.alignmentStatus === 'neutral' ? 'weakening' : 'intact',
        thesisCheckNote:
          pos.alignmentStatus === 'counter'
            ? '短中期结构已连续跌破关键支撑，原左侧反弹假设正在失效，需立即止损或降杠杆。'
            : pos.alignmentStatus === 'neutral'
              ? '目前处于箱体震荡区间，动量趋弱，建议收紧防守位等待方向明朗。'
              : '行情演变与开仓计划高度一致，继续按既定止盈止损执行即可。',
      }

  const alignMap = (bias: 'strong_bullish' | 'bullish' | 'neutral' | 'bearish' | 'strong_bearish') => {
    if (bias === 'neutral') return 'neutral' as const
    const isBull = bias === 'bullish' || bias === 'strong_bullish'
    return (isBull && pos.side === 'long') || (!isBull && pos.side === 'short') ? ('aligned' as const) : ('counter' as const)
  }

  const biases: Array<'strong_bullish' | 'bullish' | 'neutral' | 'bearish' | 'strong_bearish'> =
    pos.alignmentStatus === 'aligned'
      ? pos.side === 'long'
        ? ['strong_bullish', 'bullish', 'bullish', 'neutral']
        : ['bearish', 'strong_bearish', 'bearish', 'neutral']
      : pos.alignmentStatus === 'counter'
        ? pos.side === 'long'
          ? ['neutral', 'bearish', 'strong_bearish', 'bearish']
          : ['bullish', 'bullish', 'neutral', 'bullish']
        : ['bullish', 'neutral', 'bearish', 'neutral']

  const tfLabels: Array<{ tf: ResearchTimeframe; label: string; atrMult: number }> = [
    { tf: '1d', label: '日线（宏观趋势）', atrMult: 1.0 },
    { tf: '4h', label: '4小时（波段结构）', atrMult: 0.52 },
    { tf: '1h', label: '1小时（日内节奏）', atrMult: 0.27 },
    { tf: '15m', label: '15分钟（短期触发）', atrMult: 0.13 },
  ]

  const timeframes: PositionDetailRes['timeframes'] = tfLabels.map((item, idx) => {
    const b = biases[idx]
    const al = alignMap(b)
    return {
      timeframe: item.tf,
      label: item.label,
      marketBias: b,
      alignment: al,
      emaAlignment:
        b.includes('bullish') ? 'EMA20 > EMA50 多头排列' : b.includes('bearish') ? 'EMA20 < EMA50 空头压制' : '均线缠绕箱体整理',
      rsi14: b.includes('bullish') ? 61.5 - idx * 2 : b.includes('bearish') ? 38.2 + idx * 1.5 : 50.4,
      macdStatus: b.includes('bullish') ? '零轴上方金叉扩散' : b.includes('bearish') ? '死叉绿柱放量' : '零轴附近粘合',
      atrPct: Number((pos.dailyAtrPct * item.atrMult).toFixed(2)),
      keySignal:
        b.includes('bullish') ? '高点抬高，回踩均线买盘承接较强' : b.includes('bearish') ? '反弹受阻于均线压制，下方支撑测试频繁' : '缩量窄幅收敛，等待方向选择',
      impactOnPosition:
        al === 'aligned' ? '顺势助力：与当前持仓方向一致' : al === 'counter' ? '逆势压制：对当前持仓形成阻力/回撤压力' : '中性震荡：暂未破坏持仓逻辑',
    }
  })

  const fundingAnnualizedPct = Number((pos.fundingRatePct * 3 * 365).toFixed(1))
  const fundingImpactOnPosition: PositionDetailRes['derivatives']['fundingImpactOnPosition'] =
    pos.estFundingDaily > 0 ? 'favorable' : Math.abs(pos.fundingRatePct) >= 0.018 ? 'unfavorable' : 'neutral'

  const derivatives: PositionDetailRes['derivatives'] = {
    fundingRatePct: pos.fundingRatePct,
    fundingAnnualizedPct,
    fundingImpactOnPosition,
    openInterestUsd: isBtc ? 18650000000 : 4280000000,
    openInterestChange24hPct: pos.alignmentStatus === 'counter' ? -3.4 : 5.2,
    longAccountPct: pos.fundingRatePct > 0.015 ? 64.2 : 53.8,
    shortAccountPct: pos.fundingRatePct > 0.015 ? 35.8 : 46.2,
    crowdingRisk: pos.fundingRatePct > 0.018 ? 'high' : pos.fundingRatePct > 0.012 ? 'medium' : 'low',
    basisPct: Number((pos.fundingRatePct * 9.5).toFixed(3)),
    summary:
      fundingImpactOnPosition === 'unfavorable'
        ? `资金费率年化达 ${fundingAnnualizedPct}% 且多头账户占比偏高，对多单存在持续费率磨损与多杀多插针隐患。`
        : fundingImpactOnPosition === 'favorable'
          ? `当前正资金费率为你的空单每日贡献约 +${pos.estFundingDaily.toFixed(2)} USDT 持仓收益，套保效率良好。`
          : '资金费率与全网多空比处于中性健康区间，暂无极端拥挤信号。',
  }

  const base = getBaseAsset(pos.symbol)
  const newsItems: PositionDetailRes['newsItems'] = [
    {
      id: `news-1-${base}`,
      title: `现货 ETF 近 3 日持续净流入，机构对 ${base} 衍生品对冲需求升温`,
      sourceName: '本地消息面采集 · 机构资金流',
      publishedAt: hoursAgoIso(4),
      impactOnPosition: pos.side === 'long' ? 'favorable' : 'unfavorable',
      importance: 'high',
      note: pos.side === 'long' ? '增量买盘支撑中线多头逻辑' : '警惕现货买盘拉升导致空单被轧空',
    },
    {
      id: `news-2-${base}`,
      title: '本周四晚间公布核心宏观通胀与就业数据，期权隐含波动率抬升',
      sourceName: '本地消息面采集 · 宏观日历',
      publishedAt: hoursAgoIso(9),
      impactOnPosition: pos.lever >= 10 ? 'unfavorable' : 'neutral',
      importance: 'high',
      note: pos.lever >= 10 ? '高杠杆持仓在数据窗口面临双向插针风险，务必提前挂好硬止损' : '事件窗口波动放大，注意控制仓位',
    },
    {
      id: `news-3-${base}`,
      title: `${base} 生态周活地址环比增长 11%，但交易所短期存量略有抬升`,
      sourceName: '本地消息面采集 · 链上监测',
      publishedAt: hoursAgoIso(15),
      impactOnPosition: 'neutral',
      importance: 'medium',
      note: '多空信号交织，重点观察上方关键阻力位放量情况',
    },
  ]

  const protectionPlans = buildProtectionPlans(pos, accountEquityUsd, keyLevels)

  return {
    asOf: new Date().toISOString(),
    position: pos,
    accountEquityUsd,
    klineSeries,
    keyLevels,
    tradeMarkers,
    mfeMae: {
      mfePrice,
      mfePnlUsd,
      mfePnlPct: Number(mfeMovePct.toFixed(2)),
      mfeAt: hoursAgoIso(Math.max(3, Math.round(pos.holdHours * 0.35))),
      maePrice,
      maePnlUsd,
      maePnlPct: Number(maeMovePct.toFixed(2)),
      maeAt: hoursAgoIso(Math.max(1, Math.round(pos.holdHours * 0.72))),
      profitGivebackPct,
      givebackWarning:
        profitGivebackPct >= 45
          ? `曾浮盈 +${mfePnlUsd.toFixed(0)} USDT，现已回吐 ${profitGivebackPct}%，建议启用移动止盈/保本损。`
          : null,
    },
    origin,
    timeframes,
    derivatives,
    newsItems,
    protectionPlans,
  }
}

export async function mockGetHistoryInsights(params?: {
  accountId?: string | null
  days?: number
}): Promise<HistoryPositionInsightsRes> {
  await new Promise((r) => setTimeout(r, 150))
  const days = params?.days ?? 30

  const scatterPoints: HistoryScatterPoint[] = [
    { id: 'h-1', symbol: 'BTC-USDT-SWAP', side: 'long', lever: 5, holdHours: 18, pnlUsd: 820, pnlRatePct: 24.5, closeType: 'manual', closedAt: hoursAgoIso(24) },
    { id: 'h-2', symbol: 'ETH-USDT-SWAP', side: 'long', lever: 15, holdHours: 68, pnlUsd: -940, pnlRatePct: -52.4, closeType: 'liquidation', closedAt: hoursAgoIso(52) },
    { id: 'h-3', symbol: 'SOL-USDT-SWAP', side: 'long', lever: 5, holdHours: 11, pnlUsd: 410, pnlRatePct: 16.2, closeType: 'manual', closedAt: hoursAgoIso(70) },
    { id: 'h-4', symbol: 'BTC-USDT-SWAP', side: 'short', lever: 10, holdHours: 42, pnlUsd: -380, pnlRatePct: -19.8, closeType: 'manual', closedAt: hoursAgoIso(95) },
    { id: 'h-5', symbol: 'ETH-USDT-SWAP', side: 'long', lever: 4, holdHours: 22, pnlUsd: 590, pnlRatePct: 21.0, closeType: 'manual', closedAt: hoursAgoIso(120) },
    { id: 'h-6', symbol: 'DOGE-USDT-SWAP', side: 'long', lever: 20, holdHours: 54, pnlUsd: -620, pnlRatePct: -68.5, closeType: 'partial_liquidation', closedAt: hoursAgoIso(144) },
    { id: 'h-7', symbol: 'ARB-USDT-SWAP', side: 'long', lever: 3, holdHours: 15, pnlUsd: 290, pnlRatePct: 14.8, closeType: 'manual', closedAt: hoursAgoIso(170) },
    { id: 'h-8', symbol: 'SOL-USDT-SWAP', side: 'short', lever: 5, holdHours: 9, pnlUsd: 335, pnlRatePct: 13.4, closeType: 'manual', closedAt: hoursAgoIso(205) },
    { id: 'h-9', symbol: 'BTC-USDT-SWAP', side: 'long', lever: 8, holdHours: 16, pnlUsd: 640, pnlRatePct: 26.2, closeType: 'manual', closedAt: hoursAgoIso(240) },
    { id: 'h-10', symbol: 'ETH-USDT-SWAP', side: 'short', lever: 12, holdHours: 49, pnlUsd: -430, pnlRatePct: -29.4, closeType: 'manual', closedAt: hoursAgoIso(270) },
    { id: 'h-11', symbol: 'BTC-USDT-SWAP', side: 'long', lever: 5, holdHours: 12, pnlUsd: 495, pnlRatePct: 18.6, closeType: 'manual', closedAt: hoursAgoIso(310) },
    { id: 'h-12', symbol: 'DOGE-USDT-SWAP', side: 'short', lever: 15, holdHours: 61, pnlUsd: -510, pnlRatePct: -44.2, closeType: 'liquidation', closedAt: hoursAgoIso(350) },
    { id: 'h-13', symbol: 'SOL-USDT-SWAP', side: 'long', lever: 4, holdHours: 14, pnlUsd: 375, pnlRatePct: 19.4, closeType: 'manual', closedAt: hoursAgoIso(390) },
    { id: 'h-14', symbol: 'BTC-USDT-SWAP', side: 'long', lever: 3, holdHours: 26, pnlUsd: 710, pnlRatePct: 22.8, closeType: 'manual', closedAt: hoursAgoIso(430) },
    { id: 'h-15', symbol: 'ARB-USDT-SWAP', side: 'long', lever: 10, holdHours: 38, pnlUsd: -260, pnlRatePct: -21.5, closeType: 'manual', closedAt: hoursAgoIso(470) },
    { id: 'h-16', symbol: 'ETH-USDT-SWAP', side: 'long', lever: 5, holdHours: 8, pnlUsd: 280, pnlRatePct: 11.5, closeType: 'manual', closedAt: hoursAgoIso(510) },
    { id: 'h-17', symbol: 'SOL-USDT-SWAP', side: 'long', lever: 12, holdHours: 44, pnlUsd: -345, pnlRatePct: -27.8, closeType: 'manual', closedAt: hoursAgoIso(555) },
    { id: 'h-18', symbol: 'BTC-USDT-SWAP', side: 'short', lever: 5, holdHours: 13, pnlUsd: 265, pnlRatePct: 12.1, closeType: 'manual', closedAt: hoursAgoIso(610) },
  ]

  const wins = scatterPoints.filter((p) => p.pnlUsd > 0)
  const losses = scatterPoints.filter((p) => p.pnlUsd < 0)
  const avgWinHoldHours = Number((wins.reduce((s, p) => s + p.holdHours, 0) / wins.length).toFixed(1))
  const avgLossHoldHours = Number((losses.reduce((s, p) => s + p.holdHours, 0) / losses.length).toFixed(1))
  const dispositionRatio = Number((avgLossHoldHours / Math.max(avgWinHoldHours, 0.1)).toFixed(2))
  const totalRealizedPnlUsd = Number(scatterPoints.reduce((s, p) => s + p.pnlUsd, 0).toFixed(2))

  return {
    days,
    totalClosed: scatterPoints.length,
    winRatePct: Number(((wins.length / scatterPoints.length) * 100).toFixed(1)),
    totalRealizedPnlUsd,
    avgWinHoldHours,
    avgLossHoldHours,
    dispositionRatio,
    dispositionDiagnosis: `亏损单平均持有 ${avgLossHoldHours}h，是盈利单（${avgWinHoldHours}h）的 ${dispositionRatio} 倍，存在明显「赚小钱早跑、亏大钱硬扛」处置效应，建议强制启用移动止盈与硬止损。`,
    optimalLeverageBucket: '3x - 5x',
    abnormalCloseCount: 3,
    abnormalCloseLossUsd: -2070,
    scatterPoints,
    leverageBuckets: [
      { bucket: '1x - 3x', count: 2, winRatePct: 100.0, avgPnlRatePct: 18.8, totalPnlUsd: 1000, profitFactor: null, liquidationCount: 0 },
      { bucket: '3x - 5x', count: 7, winRatePct: 100.0, avgPnlRatePct: 16.9, totalPnlUsd: 3175, profitFactor: null, liquidationCount: 0 },
      { bucket: '6x - 10x', count: 3, winRatePct: 33.3, avgPnlRatePct: -5.0, totalPnlUsd: 0, profitFactor: 1.0, liquidationCount: 0 },
      { bucket: '11x - 15x', count: 5, winRatePct: 0.0, avgPnlRatePct: -38.5, totalPnlUsd: -2225, profitFactor: 0, liquidationCount: 2 },
      { bucket: '> 15x', count: 1, winRatePct: 0.0, avgPnlRatePct: -68.5, totalPnlUsd: -620, profitFactor: 0, liquidationCount: 1 },
    ],
    sideComparison: [
      { side: 'long', label: '多头持仓', count: 13, winRatePct: 69.2, totalPnlUsd: 2450, avgPnlUsd: 188.46, avgHoldHours: 27.5, profitFactor: 2.13 },
      { side: 'short', label: '空头持仓', count: 5, winRatePct: 40.0, totalPnlUsd: -720, avgPnlUsd: -144.0, avgHoldHours: 34.8, profitFactor: 0.45 },
    ],
    closeTypeAudit: [
      { closeType: 'manual', label: '正常手动/策略平仓', count: 15, sharePct: 83.3, totalPnlUsd: 3800, tone: 'normal' },
      { closeType: 'liquidation', label: '强制平仓（爆仓）', count: 2, sharePct: 11.1, totalPnlUsd: -1450, tone: 'danger' },
      { closeType: 'partial_liquidation', label: '部分强平', count: 1, sharePct: 5.6, totalPnlUsd: -620, tone: 'warn' },
    ],
  }
}

let mockReportsState: PositionAiDiagnosisReport[] = [
  {
    id: 'pa-rep-eth-001',
    scope: 'single',
    accountId: 'acc-okx-main',
    accountRemark: 'OKX 主力合约账户',
    positionId: 'acc-okx-main_pos-eth-long',
    symbol: 'ETH-USDT-SWAP',
    side: 'long',
    mode: 'deep',
    status: 'completed',
    progressStep: '持仓深度诊断已完成',
    progressPercent: 100,
    llmModelId: 1,
    llmModelName: 'DeepSeek-R1（模拟演示）',
    userIntent: '不想在 3,300 附近被洗出去，但也不希望亏损超过 1,500 USDT',
    healthScoreAtAnalysis: 58,
    priceAtAnalysis: 3342.5,
    currentPrice: 3348.2,
    unrealizedPnlAtAnalysis: -1002.25,
    structured: {
      executiveSummary:
        'ETH 15x 逐仓多单当前处于裸奔无止损状态，距强平仅 1.57x 日内 ATR 且逆 1H/4H 短期趋势；建议立即减仓 40% 降杠杆，并为剩余仓位在 3,225 下方补设硬止损。',
      verdictAction: 'REDUCE_RISK',
      verdictLabel: '减仓降杠杆 + 补设止损',
      urgency: 'immediate',
      confidence: 86,
      supportingPoints: [
        { title: '日线仍在宏观震荡下沿附近', detail: '3,260 ~ 3,300 为前期密集成交区，短线超卖后存在反抽测试 3,410 均线的机会。', dimension: 'technical' },
        { title: 'BTC 主仓走强提供间接托底', detail: 'BTC-USDT-SWAP 维持多头排列，若大盘站稳 97,500，ETH 存在补涨修复动量。', dimension: 'technical' },
      ],
      riskPoints: [
        { title: '裸仓无止损且强平缓冲告急', detail: '当前强平价 3,112 仅距现价 6.9%（1.57 ATR），周四宏观数据窗口极易一根针直接打穿。', dimension: 'risk' },
        { title: '高资金费率与多头拥挤磨损', detail: 'ETH 资金费率年化超 20%，每日磨损约 17.6 USDT，横盘消耗对高杠杆多单极不友好。', dimension: 'derivatives' },
        { title: '与 BTC/DOGE 多单高度共振', detail: '组合内多头相关性 0.86+，一旦大盘回撤 -5%，ETH 逐仓将首当其冲触发爆仓。', dimension: 'risk' },
      ],
      suggestedSlPrice: 3225.0,
      suggestedTpPrices: [3455.0, 3580.0],
      suggestedReducePct: 40,
      playbooks: [
        {
          condition: '立即执行（风控优先）',
          triggerPrice: '现价 3,342 附近',
          action: '先平掉 40% 仓位并将剩余仓位补设条件止损于 3,225',
          sizeSuggestion: '减仓 3.8 ETH，保留 5.7 ETH',
          rationale: '可将最大潜在亏损锁定在 1,350 USDT 以内，同时把强平缓冲拉宽至 2.4+ ATR。',
        },
        {
          condition: '反抽修复剧本',
          triggerPrice: '反弹至 3,450 ~ 3,465（真实保本区）',
          action: '再减仓 30% 并把剩余止损上移至 3,360',
          sizeSuggestion: '落袋减压，彻底消除高杠杆心理负担',
          rationale: '利用 4H 阻力位主动降暴露，避免再次坐过山车。',
        },
        {
          condition: '结构失效剧本',
          triggerPrice: '1H 实体跌破 3,225',
          action: '严格执行止损全部离场，绝不补保证金扛单',
          sizeSuggestion: '平仓 100%',
          rationale: '跌破关键支撑代表左侧博弈失败，保存本金等待右侧信号。',
        },
      ],
      riskWarnings: [
        '禁止在浮亏状态下继续加仓摊平 15x 逐仓，历史统计显示你在 11x 以上杠杆胜率为 0%。',
        '周四晚间宏观数据公布前务必确保全部持仓已有交易所端止损保护。',
      ],
    },
    reportMd: `# ETH-USDT-SWAP 多单深度持仓诊断\n\n## 核心裁决：减仓降杠杆 + 补设止损（紧急）\n- 现价：\`3,342.5\` | 成本价：\`3,448.0\` | 强平价：\`3,112.0\`（缓冲 \`1.57 ATR\`）\n- 建议立即减仓 **40%** 并于 **3,225.0** 设置交易所条件止损，将总风险锁定在 1,350 USDT 以内。\n\n## 执行剧本\n1. **现价降险**：先平 3.8 ETH，释放保证金并拉远强平距离。\n2. **保本修复**：若反弹至 3,455 真实保本区，再减仓 30%。\n3. **严格止损**：有效跌破 3,225 全部离场。`,
    createdAt: hoursAgoIso(2),
    completedAt: hoursAgoIso(2),
  },
]

const AI_STEPS: Array<{ step: string; percent: number; delayMs: number }> = [
  { step: '正在快照持仓风控字段、保证金缓冲与交易所挂单保护...', percent: 24, delayMs: 420 },
  { step: '正在对齐 1D / 4H / 1H / 15m 多周期趋势与衍生品拥挤度...', percent: 52, delayMs: 480 },
  { step: '正在关联本地消息面与持仓 MFE / MAE 执行画像...', percent: 76, delayMs: 450 },
  { step: 'AI 持仓风控官正在推演 If-Then 操盘剧本并定稿...', percent: 100, delayMs: 460 },
]

export async function mockCreateAiDiagnosis(
  dto: CreatePositionAiDiagnosisDto,
  onProgress?: (step: string, percent: number) => void
): Promise<PositionAiDiagnosisReport> {
  for (const s of AI_STEPS) {
    onProgress?.(s.step, s.percent)
    await new Promise((r) => setTimeout(r, s.delayMs))
  }

  const portfolio = computePortfolioSnapshot({ accountId: dto.accountId })
  const pos =
    dto.scope === 'single'
      ? portfolio.positions.find((p) => (dto.positionId && p.id === dto.positionId) || (dto.symbol && p.symbol === dto.symbol)) ||
        portfolio.positions[0]
      : null

  const id = `pa-rep-${Date.now()}`
  const now = new Date().toISOString()

  let report: PositionAiDiagnosisReport
  if (dto.scope === 'portfolio' || !pos) {
    const verdictAction = portfolio.kpis.unprotectedCount > 0 ? 'SET_PROTECTION' : portfolio.kpis.effectiveLeverage > 3 ? 'REDUCE_RISK' : 'HOLD'
    const verdictLabel =
      verdictAction === 'SET_PROTECTION' ? '立即补齐裸仓止损并降杠杆' : verdictAction === 'REDUCE_RISK' ? '收缩高 Beta 净多头敞口' : '组合健康，维持跟踪'
    report = {
      id,
      scope: 'portfolio',
      accountId: dto.accountId ?? null,
      accountRemark: dto.accountId ? portfolio.accounts.find((a) => a.accountId === dto.accountId)?.remark ?? '指定账号' : '全部实盘账号汇总',
      positionId: null,
      symbol: null,
      side: null,
      mode: dto.mode,
      status: 'completed',
      progressStep: '组合持仓深度诊断已完成',
      progressPercent: 100,
      llmModelId: dto.llmModelId ?? 1,
      llmModelName: dto.llmModelName || 'DeepSeek-R1（模拟演示）',
      userIntent: dto.userIntent ?? null,
      healthScoreAtAnalysis: portfolio.health.total,
      priceAtAnalysis: null,
      currentPrice: null,
      unrealizedPnlAtAnalysis: portfolio.kpis.totalUnrealizedPnl,
      structured: {
        executiveSummary: `组合健康评分 ${portfolio.health.total}/100，有效总杠杆 ${portfolio.kpis.effectiveLeverage}x，净敞口 ${portfolio.kpis.netExposureUsd >= 0 ? '+' : ''}${portfolio.kpis.netExposureUsd.toLocaleString()} USDT；当前存在 ${portfolio.kpis.unprotectedCount} 笔未设止损仓位，建议优先治理高 Beta 裸仓，保留 BTC 核心顺势仓与 SOL 对冲空单。`,
        verdictAction,
        verdictLabel,
        urgency: portfolio.kpis.unprotectedCount > 0 ? 'immediate' : 'medium',
        confidence: 84,
        supportingPoints: [
          { title: 'BTC 主仓顺势且已锁定保本', detail: 'BTC 多单盈利并已挂出保本止损，为整个账户提供了稳固的利润安全垫。', dimension: 'technical' },
          { title: 'SOL 空单形成有效组合对冲', detail: '空单不仅对冲了部分下行 Beta，还能每天赚取正资金费收益。', dimension: 'derivatives' },
        ],
        riskPoints: [
          { title: '高相关性同向敞口聚集', detail: `等效 BTC 净敞口达 ${portfolio.kpis.btcEquivalentExposureUsd.toFixed(0)} USDT，若大盘突跌 10%，无止损高杠杆多单将发生级联强平。`, dimension: 'risk' },
          { title: '裸仓风控缺口拉低健康度', detail: `目前有 ${portfolio.kpis.unprotectedCount} 笔持仓未在交易所端挂出条件止损单，极端插针下手动止损来不及响应。`, dimension: 'risk' },
        ],
        suggestedSlPrice: null,
        suggestedTpPrices: [],
        suggestedReducePct: 25,
        playbooks: [
          {
            condition: '第 1 优先级：消除裸仓风险',
            action: '在单仓穿透面板为 ETH / DOGE 一键下发交易所条件止损单',
            sizeSuggestion: '覆盖 100% 仓位',
            rationale: '将组合最大止损风险（Risk-at-Stop）控制在总权益 5% 以内。',
          },
          {
            condition: '第 2 优先级：压缩有效杠杆',
            action: '逢反抽削减 12x~15x 高杠杆山寨多单，把有效总杠杆压回 2.2x 以下',
            sizeSuggestion: '削减约 25% 弱势多头名义价值',
            rationale: '释放保证金后，即便遇到 -15% 极端插针也能维持 0 强平。',
          },
          {
            condition: '第 3 优先级：宏观事件前风控锁仓',
            action: '关键宏观数据发布前 2 小时核对 SOL 对冲比例与各仓保本损',
            sizeSuggestion: '维持净多头敞口 ≤ 1.5× 权益',
            rationale: '避免单边方向押注在事件波动中被双向收割。',
          },
        ],
        riskWarnings: [
          '当大盘下跌 -10% 时，当前未设止损的高杠杆逐仓将优先爆仓，请先在压力测试模拟后再决定是否持有过夜。',
        ],
      },
      reportMd: `# 组合持仓深度风控诊断\n\n- **健康度评分**：${portfolio.health.total}/100（${portfolio.health.label}）\n- **有效杠杆**：${portfolio.kpis.effectiveLeverage}x | **裸仓数**：${portfolio.kpis.unprotectedCount}/${portfolio.kpis.positionCount}\n- **核心建议**：${verdictLabel}\n\n> 优先为未设止损的高波动多单补设条件止损，将组合有效杠杆压缩至 2.2x 以内。`,
      createdAt: now,
      completedAt: now,
    }
  } else {
    const verdictAction = !pos.hasStopLoss
      ? pos.riskLevel === 'critical'
        ? 'REDUCE_RISK'
        : 'SET_PROTECTION'
      : pos.unrealizedPnl > 0
        ? 'MOVE_SL_BREAKEVEN'
        : 'HOLD'
    const labelMap: Record<typeof verdictAction, string> = {
      REDUCE_RISK: '减仓降杠杆 + 补设止损',
      SET_PROTECTION: '立即补设交易所止损',
      MOVE_SL_BREAKEVEN: '移动保本损 + 分批止盈',
      HOLD: '结构健康，继续持有',
    }
    const dir = pos.side === 'long' ? 1 : -1
    const atr = pos.markPrice * (pos.dailyAtrPct / 100)
    const sl = roundPx(pos.markPrice - dir * atr * 1.05, pos.markPrice)
    const tp1 = roundPx(pos.markPrice + dir * atr * 1.45, pos.markPrice)
    const tp2 = roundPx(pos.markPrice + dir * atr * 2.55, pos.markPrice)

    report = {
      id,
      scope: 'single',
      accountId: pos.accountId,
      accountRemark: pos.accountRemark,
      positionId: pos.id,
      symbol: pos.symbol,
      side: pos.side,
      mode: dto.mode,
      status: 'completed',
      progressStep: '单仓深度诊断已完成',
      progressPercent: 100,
      llmModelId: dto.llmModelId ?? 1,
      llmModelName: dto.llmModelName || 'DeepSeek-R1（模拟演示）',
      userIntent: dto.userIntent ?? null,
      healthScoreAtAnalysis: portfolio.health.total,
      priceAtAnalysis: pos.markPrice,
      currentPrice: pos.markPrice,
      unrealizedPnlAtAnalysis: pos.unrealizedPnl,
      structured: {
        executiveSummary: `${pos.symbol}（${pos.side === 'long' ? '多头' : '空头'} ${pos.lever}x）当前顺势度 ${pos.alignmentScore}/100，强平缓冲 ${pos.liqBufferAtr ?? '—'} ATR。建议执行「${labelMap[verdictAction]}」，防守位锚定 ${sl}，第一止盈目标看至 ${tp1}。`,
        verdictAction,
        verdictLabel: labelMap[verdictAction],
        urgency: pos.riskLevel === 'critical' ? 'immediate' : pos.riskLevel === 'high' ? 'high' : 'medium',
        confidence: 82,
        supportingPoints: [
          {
            title: pos.alignmentStatus === 'aligned' ? '大周期趋势与持仓方向共振' : '关键支撑/阻力区具备博弈性价比',
            detail: `当前多周期顺势度 ${pos.alignmentScore}/100，结合 1H/4H 关键位结构具备明确防守锚点。`,
            dimension: 'technical',
          },
          {
            title: '实时盈亏比可量化管理',
            detail: `以 ${sl} 为结构止损、${tp1} 为第一目标位，动态盈亏比约 1.4+，无需凭情绪盯盘。`,
            dimension: 'risk',
          },
        ],
        riskPoints: [
          {
            title: pos.hasStopLoss ? '警惕利润回吐与事件插针' : '当前无交易所硬止损保护',
            detail: pos.hasStopLoss
              ? `当前强平价 ${pos.liqPrice ?? '—'}，需注意宏观数据发布前后的瞬时滑点。`
              : `裸仓暴露在日均 ${pos.dailyAtrPct}% 波动中，建议立刻使用一键 TP/SL 下发保护单。`,
            dimension: 'risk',
          },
          {
            title: '资金费率与持仓时长成本',
            detail: `已持有 ${pos.holdHours}h，预计每日资金费影响 ${pos.estFundingDaily >= 0 ? '+' : ''}${pos.estFundingDaily.toFixed(2)} USDT。`,
            dimension: 'derivatives',
          },
        ],
        suggestedSlPrice: sl,
        suggestedTpPrices: [tp1, tp2],
        suggestedReducePct: verdictAction === 'REDUCE_RISK' ? 35 : verdictAction === 'MOVE_SL_BREAKEVEN' ? 30 : null,
        playbooks: [
          {
            condition: '核心风控动作',
            triggerPrice: `止损锚定 ${sl}`,
            action: pos.hasStopLoss ? '更新止损至结构位/保本位' : '立即下发条件止损保护单',
            sizeSuggestion: '覆盖 100% 仓位',
            rationale: '将单笔最大风险锁死在可承受范围内。',
          },
          {
            condition: '盈利兑现剧本',
            triggerPrice: `触及第一目标 ${tp1}`,
            action: '分批止盈 40%，并将剩余止损上移至真实保本价',
            sizeSuggestion: `减仓 ${(pos.quantity * 0.4).toFixed(4)}`,
            rationale: '先落袋降低心理波动，再用利润博弈第二目标位。',
          },
          {
            condition: '趋势延续剧本',
            triggerPrice: `放量站稳 ${tp2}`,
            action: '启用追踪止盈保护剩余利润',
            sizeSuggestion: '留 30%~40% 底仓跟随主升/主跌浪',
            rationale: '避免“盈利单过早离场”的处置效应。',
          },
        ],
        riskWarnings: [
          '以上价格锚点基于当前盘口与 ATR 量化推导，若遇重大突发新闻导致波动率骤增，请及时重跑诊断。',
        ],
      },
      reportMd: `# ${pos.symbol} ${pos.side === 'long' ? '多头' : '空头'}持仓深度诊断\n\n- **动作建议**：${labelMap[verdictAction]}\n- **建议止损**：\`${sl}\` | **建议分批止盈**：\`${tp1}\` / \`${tp2}\`\n- **当前盈亏**：${pos.unrealizedPnl >= 0 ? '+' : ''}${pos.unrealizedPnl.toFixed(2)} USDT（${pos.unrealizedPnlRate.toFixed(2)}%）\n\n> 执行纪律优先：先挂交易所端硬止损，再博弈目标区间。`,
      createdAt: now,
      completedAt: now,
    }
  }

  mockReportsState = [report, ...mockReportsState]
  return report
}

export async function mockListAiReports(params?: {
  scope?: string
  symbol?: string
}): Promise<{ list: PositionAiReportListItem[]; total: number }> {
  const filtered = mockReportsState.filter((r) => {
    if (params?.scope && r.scope !== params.scope) return false
    if (params?.symbol && r.symbol !== params.symbol) return false
    return true
  })
  return {
    list: filtered.map((r) => ({
      id: r.id,
      scope: r.scope,
      accountRemark: r.accountRemark,
      symbol: r.symbol,
      side: r.side,
      mode: r.mode,
      status: r.status,
      llmModelName: r.llmModelName,
      verdictAction: r.structured.verdictAction,
      verdictLabel: r.structured.verdictLabel,
      confidence: r.structured.confidence,
      healthScoreAtAnalysis: r.healthScoreAtAnalysis,
      executiveSummary: r.structured.executiveSummary,
      createdAt: r.createdAt,
    })),
    total: filtered.length,
  }
}

export async function mockGetAiReportDetail(id: string): Promise<PositionAiDiagnosisReport> {
  const found = mockReportsState.find((r) => r.id === id)
  if (!found) {
    throw new Error('诊断报告不存在')
  }
  return found
}

export async function mockDeleteAiReport(id: string): Promise<{ deleted: boolean }> {
  mockReportsState = mockReportsState.filter((r) => r.id !== id)
  return { deleted: true }
}

export async function mockSetPositionTpSl(dto: SetPositionTpSlDto): Promise<SetPositionTpSlRes> {
  await new Promise((r) => setTimeout(r, 260))
  const algoId = `algo-mock-${Date.now().toString().slice(-6)}`
  const newOrder: PositionProtectionOrder = {
    algoId,
    ordType: dto.ordType,
    tpTriggerPx: dto.tpTriggerPx ?? null,
    slTriggerPx: dto.slTriggerPx ?? null,
    sz: dto.sz,
    coveragePct: dto.coveragePct,
    createdAt: new Date().toISOString(),
  }

  const idx = mockPositionsState.findIndex(
    (p) => p.id === dto.positionId || (p.symbol === dto.symbol && p.side === dto.side && p.accountId === dto.accountId)
  )
  if (idx !== -1) {
    const pos = { ...mockPositionsState[idx] }
    const nextOrders = [newOrder, ...pos.protectionOrders.filter((o) => o.algoId !== algoId)]
    pos.protectionOrders = nextOrders
    pos.hasStopLoss = nextOrders.some((o) => o.slTriggerPx != null)
    pos.hasTakeProfit = nextOrders.some((o) => o.tpTriggerPx != null)

    const slPx = newOrder.slTriggerPx ?? nextOrders.find((o) => o.slTriggerPx != null)?.slTriggerPx ?? null
    if (slPx != null) {
      const dir = pos.side === 'long' ? 1 : -1
      const pnlAtSl = (slPx - pos.costPrice) * pos.quantity * dir
      const eq = MOCK_ACCOUNTS.find((a) => a.accountId === pos.accountId)?.totalEqUsd ?? 40000
      pos.riskAtStopUsd = Number(Math.max(0, -pnlAtSl).toFixed(2))
      pos.riskAtStopPct = Number(((pos.riskAtStopUsd / eq) * 100).toFixed(2))
    }

    const updatedRisk = computeRiskTags(pos)
    pos.riskLevel = updatedRisk.riskLevel
    pos.riskTags = updatedRisk.riskTags
    mockPositionsState[idx] = pos
  }

  return {
    algoId,
    order: newOrder,
    message: `已模拟下发 OKX ${dto.ordType === 'oco' ? '双向止盈止损(OCO)' : '条件止盈止损'}策略单（${algoId}），组合健康评分已实时重算`,
  }
}
