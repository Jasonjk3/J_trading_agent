import type {
  CreateDeepResearchDto,
  DeepResearchListItem,
  DeepResearchReport,
  ResearchBias,
  ResearchKlineBar,
  ResearchTimeframe,
} from '@/api/deepResearch'

const STEP_SEQUENCE: Array<{ step: string; percent: number; delayMs: number }> = [
  { step: '正在采集 1d / 4h / 1h / 15m 多周期 K 线与共振指标...', percent: 22, delayMs: 650 },
  { step: '正在拉取资金费率、合约持仓量（OI）与多空拥挤度...', percent: 44, delayMs: 650 },
  { step: '正在检索「消息面分析」本地资讯库与宏观事件...', percent: 62, delayMs: 650 },
  { step: '多头分析师 vs 空头分析师并行对抗推演中...', percent: 84, delayMs: 850 },
  { step: '首席策略师正在综合裁决、标注关键价位并定稿...', percent: 100, delayMs: 650 },
]

/** 生成带可控趋势与关键位的拟真 K 线序列（用于演示图表与价位叠加） */
function generateMockKlines(
  endPrice: number,
  timeframe: ResearchTimeframe,
  trend: 'up' | 'down' | 'range',
  count = 64,
  seed = 1
): ResearchKlineBar[] {
  const stepSecondsMap: Record<ResearchTimeframe, number> = {
    '15m': 900,
    '1h': 3600,
    '4h': 14400,
    '1d': 86400,
  }
  const volScaleMap: Record<ResearchTimeframe, number> = {
    '15m': 0.0042,
    '1h': 0.0085,
    '4h': 0.0155,
    '1d': 0.028,
  }
  const stepSec = stepSecondsMap[timeframe]
  const vol = volScaleMap[timeframe]
  const now = Date.now()

  // 确定性伪随机，保证切换周期/重渲染图形稳定
  let state = seed * 9301 + timeframe.charCodeAt(0) * 49297
  const rand = () => {
    state = (state * 1664525 + 1013904223) % 4294967296
    return state / 4294967296
  }

  // 先生成收盘价路径再反推对齐到 endPrice
  const rawCloses: number[] = [100]
  const drift = trend === 'up' ? vol * 0.17 : trend === 'down' ? -vol * 0.15 : 0
  for (let i = 1; i < count; i += 1) {
    const wave = Math.sin(i / 5.5 + seed) * vol * 0.35
    const shock = (rand() - 0.49) * vol * 1.45
    const next = Math.max(10, rawCloses[i - 1] * (1 + drift + wave * 0.35 + shock))
    rawCloses.push(next)
  }

  const ratio = endPrice / rawCloses[rawCloses.length - 1]
  const bars: ResearchKlineBar[] = []
  let prevClose = rawCloses[0] * ratio

  for (let i = 0; i < count; i += 1) {
    const ts = new Date(now - (count - 1 - i) * stepSec * 1000).toISOString()
    const close = Number((rawCloses[i] * ratio).toFixed(endPrice >= 100 ? 2 : 4))
    const open = i === 0 ? Number((close * (1 + (rand() - 0.5) * vol * 0.5)).toFixed(endPrice >= 100 ? 2 : 4)) : prevClose
    const wickUp = Math.abs(rand()) * vol * 0.85 * Math.max(open, close)
    const wickDown = Math.abs(rand()) * vol * 0.85 * Math.max(open, close)
    const high = Number((Math.max(open, close) + wickUp).toFixed(endPrice >= 100 ? 2 : 4))
    const low = Number(Math.max(0.0001, Math.min(open, close) - wickDown).toFixed(endPrice >= 100 ? 2 : 4))
    const volume = Math.round((800 + rand() * 3200) * (1 + Math.abs(close - open) / Math.max(open, 1) * 45))
    bars.push({ time: ts, open, high, low, close, volume })
    prevClose = close
  }
  return bars
}

function makeAllTimeframeKlines(
  endPrice: number,
  dailyTrend: 'up' | 'down' | 'range',
  shortTrend: 'up' | 'down' | 'range',
  seed: number
): Record<ResearchTimeframe, ResearchKlineBar[]> {
  return {
    '1d': generateMockKlines(endPrice, '1d', dailyTrend, 64, seed + 1),
    '4h': generateMockKlines(endPrice, '4h', dailyTrend, 64, seed + 2),
    '1h': generateMockKlines(endPrice, '1h', shortTrend, 64, seed + 3),
    '15m': generateMockKlines(endPrice, '15m', shortTrend, 64, seed + 4),
  }
}

const INITIAL_REPORTS: DeepResearchReport[] = [
  {
    id: 'dr-btc-20261128',
    symbol: 'BTC-USDT-SWAP',
    instType: 'SWAP',
    mode: 'deep',
    status: 'completed',
    progressStep: '深度研判已完成',
    progressPercent: 100,
    llmModelId: 1,
    llmModelName: 'DeepSeek-R1（模拟演示）',
    newsAgentIds: ['news-macro-1', 'news-crypto-1'],
    customContext: '重点评估下周美联储议息会议预期与现货 ETF 净流入对 98,000 关口突破的影响。',
    priceAtAnalysis: 96420.5,
    currentPrice: 97180.0,
    change24hPct: 2.38,
    overallBias: 'bullish',
    confidence: 78,
    timeframes: [
      {
        timeframe: '1d',
        label: '日线（宏观趋势）',
        bias: 'strong_bullish',
        trendStrength: 'strong',
        emaAlignment: 'EMA20 > EMA50 > EMA200 多头排列',
        rsi14: 63.4,
        macdStatus: '零轴上方二次金叉扩张',
        bbPosition: '中上轨之间（74%）',
        atrPct: 2.95,
        volumeNote: '突破放量、回调缩量，筹码锁定良好',
        keySignal: '日线级别维持上升通道，回踩 EMA20 支撑有效',
      },
      {
        timeframe: '4h',
        label: '4小时（波段结构）',
        bias: 'bullish',
        trendStrength: 'moderate',
        emaAlignment: 'EMA20 上穿 EMA50 走平向上',
        rsi14: 58.2,
        macdStatus: '柱状体翻红，动能温和抬升',
        bbPosition: '上轨附近（81%）',
        atrPct: 1.48,
        volumeNote: '95,200 区域买盘承接明显',
        keySignal: '箱体收敛末端，关注 97,800 颈线放量突破',
      },
      {
        timeframe: '1h',
        label: '1小时（日内节奏）',
        bias: 'bullish',
        trendStrength: 'moderate',
        emaAlignment: '均线多头发散',
        rsi14: 61.8,
        macdStatus: '红柱略有缩短，防短线震荡',
        bbPosition: '中上轨（69%）',
        atrPct: 0.76,
        volumeNote: '美盘开盘时段成交活跃度最高',
        keySignal: '高点逐步抬高，但 97,500 上方存在密集成交抛压',
      },
      {
        timeframe: '15m',
        label: '15分钟（短期触发）',
        bias: 'neutral',
        trendStrength: 'weak',
        emaAlignment: '短期均线缠绕整理',
        rsi14: 52.6,
        macdStatus: '零轴附近粘合，等待方向选择',
        bbPosition: '布林带收口（51%）',
        atrPct: 0.34,
        volumeNote: '窄幅缩量蓄势',
        keySignal: '不建议现价追多，优先等回踩 95,200~95,600 或放量站稳 97,800',
      },
    ],
    klineSeries: makeAllTimeframeKlines(96420.5, 'up', 'up', 11),
    derivatives: {
      fundingRatePct: 0.0112,
      fundingAnnualizedPct: 12.26,
      fundingState: 'neutral',
      openInterestUsd: 18420000000,
      openInterestChange24hPct: 4.85,
      longAccountPct: 54.6,
      shortAccountPct: 45.4,
      orderbookBidPct: 57.2,
      basisPct: 0.14,
      summary: '资金费率温和未过热，OI 随价格同步上升 4.85%，说明增量资金偏主动买盘而非盲目高杠杆拥挤。',
    },
    newsItems: [
      {
        id: 'n-user-1',
        title: '用户补充关注：下周美联储议息会议预期与现货 ETF 净流入',
        summary: '市场定价 12 月降息 25bp 概率回升至 72%，同时美国 BTC 现货 ETF 连续 4 个交易日录得净流入。',
        sourceName: '用户手动补充',
        publishedAt: '2026-11-28T15:50:00',
        impact: 'bullish',
        importance: 'high',
        category: 'user_note',
        impactNote: '流动性预期改善叠加 ETF 持续净申购，为日线多头提供核心宏观顺风。',
      },
      {
        id: 'n-1',
        title: '美国 BTC 现货 ETF 单日净流入 4.18 亿美元，创近三周新高',
        summary: '贝莱德 IBIT 与富达 FBTC 领衔净申购，机构配置需求在 94,000 下方买盘承接强劲。',
        sourceName: '消息面分析 · 宏观资金采集',
        publishedAt: '2026-11-28T09:15:00',
        impact: 'bullish',
        importance: 'high',
        category: 'symbol',
        impactNote: '直接强化现货端买压，封杀深度回撤空间。',
      },
      {
        id: 'n-2',
        title: '核心 PCE 通胀环比符合预期，美债 10 年期收益率回落 6bp',
        summary: '通胀未出现二次抬头，美元指数（DXY）受阻 106.5 回落，风险资产估值压力缓和。',
        sourceName: '消息面分析 · 宏观政策',
        publishedAt: '2026-11-27T21:35:00',
        impact: 'bullish',
        importance: 'high',
        category: 'macro',
        impactNote: '降低宏观系统性利空风险，有利于风险偏好抬升。',
      },
      {
        id: 'n-3',
        title: '衍生品交易所监测：98,000~99,500 区间存在约 6.4 亿美元期权 Gamma 阻力墙',
        summary: '月末交割临近，做市商在 98,500 一线存在对冲抛压，首次测试易引发日内插针。',
        sourceName: '消息面分析 · 市场舆情',
        publishedAt: '2026-11-28T11:20:00',
        impact: 'bearish',
        importance: 'medium',
        category: 'sentiment',
        impactNote: '提示短线在 98,000 附近切忌重仓追高，警惕冲高回落洗盘。',
      },
    ],
    structured: {
      executiveSummary:
        'BTC-USDT-SWAP 处于日线与 4H 多头共振格局，现货 ETF 连续净流入与温和资金费率支撑结构健康；但 97,800~98,800 存在期权 Gamma 与前高密集成交压制，短期策略以「回踩低吸为主、突破确认加仓为辅」，严格以 93,800 作为多头结构失效位。',
      horizons: [
        {
          horizon: 'short',
          label: '短期走势',
          window: '24h ~ 72h',
          bias: 'bullish',
          headline: '高位窄幅蓄势，先回踩确认再冲击 98,000 压力带',
          coreDrivers: ['15m 布林带收口临近变盘', '95,200~95,600 买盘承接厚实', '98,000 上方期权对冲压制'],
          keyWatch: '观察 1H 放量站稳 97,800，或回踩 95,400 缩量止跌信号',
        },
        {
          horizon: 'medium',
          label: '中期波段',
          window: '1 ~ 2 周',
          bias: 'strong_bullish',
          headline: '若有效突破 98,800，将打开 102,500~105,000 波段空间',
          coreDrivers: ['ETF 机构持续净申购', '4H 上升趋势通道完整', 'OI 健康上升无过热挤兑'],
          keyWatch: '持续跟踪资金费率是否突破 0.04% 警戒线',
        },
        {
          horizon: 'macro',
          label: '宏观视角',
          window: '1 ~ 3 个月',
          bias: 'bullish',
          headline: '降息周期延续 + 机构配置深化，中期牛市结构未变',
          coreDrivers: ['美债收益率回落改善流动性预期', '合规资金入场抬高中枢底部'],
          keyWatch: '警惕美国通胀反复或监管政策突变引发美元走强',
        },
      ],
      keyLevels: {
        strongResistance: [97800, 99500],
        pivotPrice: 95600,
        strongSupport: [94200, 92400],
        watchZone: [95000, 95800],
        invalidationPrice: 93800,
      },
      bullArguments: [
        {
          title: '日线与 4H 多周期均线共振向上',
          detail: 'EMA20/50/200 标准多头排列，历次回踩 4H 中轨均获快速承接，上升斜率健康。',
          dimension: 'technical',
          weight: 'high',
        },
        {
          title: '杠杆结构健康，上涨具备增量买盘支撑',
          detail: '资金费率仅 0.0112%（年化 12.3%），远低于过热阈值；OI 同步增加 4.85%，空头回补与新增多头并存。',
          dimension: 'derivatives',
          weight: 'high',
        },
        {
          title: '宏观流动性与现货 ETF 形成双重顺风',
          detail: '核心 PCE 符合预期缓解鹰派担忧，ETF 单日净流入 4.18 亿美元提供持续现货买压。',
          dimension: 'macro',
          weight: 'high',
        },
      ],
      bearArguments: [
        {
          title: '98,000~99,500 存在显著期权 Gamma 墙与心理关口压制',
          detail: '月末交割前做市商对冲卖盘集中，首次冲击容易出现上影线插针与获利盘回吐。',
          dimension: 'derivatives',
          weight: 'high',
        },
        {
          title: '1H 级别出现轻度动能钝化，追高盈亏比偏低',
          detail: '当前价格距 4H 支撑 94,200 偏离超 2.3%，现价直接追多止损距离过大。',
          dimension: 'technical',
          weight: 'medium',
        },
        {
          title: '下周议息会议前市场可能提前去杠杆',
          detail: '重大宏观事件窗口前 48 小时，机构常降低风险敞口引发双向扫止损波动。',
          dimension: 'macro',
          weight: 'medium',
        },
      ],
      scenarios: [
        {
          key: 'base',
          title: '基准情景 · 回踩蓄势后震荡上行',
          probability: 55,
          triggerCondition: '回踩 95,000~95,800 区域获得缩量企稳确认',
          pathDescription: '先消化 1H 短线获利盘，在 95,400 一线完成换手后再次冲击 97,800~99,500 阻力区。',
          targetRange: '98,200 ~ 100,800',
          invalidation: '4H 实体跌破 93,800',
        },
        {
          key: 'bull',
          title: '乐观情景 · 放量强势突破十万关口',
          probability: 25,
          triggerCondition: '1H/4H 放量（> 2 倍均量）站稳 97,800 且资金费率维持 < 0.03%',
          pathDescription: '空头止损盘与趋势资金共振触发逼空行情，快速越过 99,500 直指 102,500+。',
          targetRange: '102,500 ~ 105,000',
          invalidation: '突破后 4H 内快速跌回 96,500 下方（假突破）',
        },
        {
          key: 'bear',
          title: '风险失效 · 假突破回落深洗多头',
          probability: 20,
          triggerCondition: '冲高 97,800 受阻收长上影，随后放量跌破 93,800 关键支撑',
          pathDescription: '引发短线多头连环止损，回测日线前高支撑带 91,500~92,400 寻找新平衡。',
          targetRange: '91,500 ~ 92,400',
          invalidation: '快速收回 95,600 分水岭之上',
        },
      ],
      riskWarnings: [
        '距离 98,000 关键阻力与期权交割压制较近，切忌在 15m 急拉阳线顶部追单。',
        '下周美联储议息会议前后隐含波动率上升，建议降低合约杠杆倍数（<= 3x）并严守止损。',
        '若单日资金费率快速飙升超过 0.05%，需果断分批减仓防范多头踩踏。',
      ],
      actionableChecklist: [
        '耐心观察区：95,000 ~ 95,800 区间出现 15m/1h 下影线企稳或底背离时分批介入',
        '右侧确认点：放量有效站稳 97,800 后回踩不破再考虑顺势加仓',
        '硬性风控线：以 93,800 作为结构失效防守位，单笔最大亏损控制在账户权益 1.5% 以内',
      ],
    },
    reportMd: `## 一、核心研判结论
当前 **BTC-USDT-SWAP**（现价 \`96,420.5\`）维持 **日线与 4H 多头共振**，综合评级 **偏多（置信度 78%）**。宏观面核心 PCE 企稳与现货 ETF 连续净流入提供实质性买盘支撑，且衍生品资金费率（\`0.0112%\`）尚未进入过热区，整体结构偏健康。

## 二、技术结构与多周期拆解
1. **大周期（1d / 4h）**：均线系统呈标准多头排列，价格沿上升通道运行，历次回踩 EMA20 均快速企稳，说明中期买方主导权稳固。
2. **小周期（1h / 15m）**：15m 布林带收口整理，1h MACD 红柱略有收敛，叠加 \`97,800 ~ 99,500\` 期权 Gamma 压制墙，**直接追多赔率不佳**，更合理的节奏是等回踩 \`95,000 ~ 95,800\` 消化浮筹。

## 三、宏观与资金面交叉验证
- **资金费率与持仓量**：费率温和、OI 24h 上升 \`+4.85%\`，属于典型的“温和增量推升”，而非情绪化高倍杠杆博弈。
- **消息面催化**：ETF 单日净流入 \`4.18 亿美元\` 与美债收益率回落形成共振；但需留意下周宏观事件窗口前可能出现的短线洗盘。

## 四、执行纪律与风控建议
> 本研报仅供投研辅助，不构成投资建议，请严格结合自身仓位与风控执行。

- **多空分水岭**：\`95,600\`（站稳其上偏多看待）
- **结构失效位**：\`93,800\`（4H 有效跌破则放弃短线做多剧本，转为观望）`,
    createdAt: '2026-11-28T15:52:00',
    completedAt: '2026-11-28T15:52:42',
  },
  {
    id: 'dr-eth-20261127',
    symbol: 'ETH-USDT-SWAP',
    instType: 'SWAP',
    mode: 'deep',
    status: 'completed',
    progressStep: '深度研判已完成',
    progressPercent: 100,
    llmModelId: 1,
    llmModelName: 'DeepSeek-R1（模拟演示）',
    newsAgentIds: ['news-crypto-1'],
    customContext: null,
    priceAtAnalysis: 2145.8,
    currentPrice: 2088.4,
    change24hPct: -2.67,
    overallBias: 'bearish',
    confidence: 69,
    timeframes: [
      {
        timeframe: '1d',
        label: '日线（宏观趋势）',
        bias: 'bearish',
        trendStrength: 'moderate',
        emaAlignment: '价格位于 EMA20/EMA50 下方承压',
        rsi14: 41.2,
        macdStatus: '零轴下方绿柱放大',
        bbPosition: '中下轨之间（28%）',
        atrPct: 3.65,
        volumeNote: '反弹缩量、下跌放量，弱势特征明显',
        keySignal: 'ETH/BTC 汇率持续走弱，日线尚未出现止跌底分型',
      },
      {
        timeframe: '4h',
        label: '4小时（波段结构）',
        bias: 'bearish',
        trendStrength: 'moderate',
        emaAlignment: '均线空头压制',
        rsi14: 43.8,
        macdStatus: '弱势反抽后再度拐头向下',
        bbPosition: '中轨下方（34%）',
        atrPct: 1.92,
        volumeNote: '2,220 附近反抽明显遇阻',
        keySignal: '2,220 为强阻力，跌破 2,080 将下探 1,980',
      },
      {
        timeframe: '1h',
        label: '1小时（日内节奏）',
        bias: 'neutral',
        trendStrength: 'weak',
        emaAlignment: '低位震荡修复',
        rsi14: 46.5,
        macdStatus: '绿柱缩短，短线存在技术性反抽需求',
        bbPosition: '中轨附近（48%）',
        atrPct: 0.95,
        volumeNote: '量能低迷',
        keySignal: '反抽 2,185~2,220 区域观察承压信号',
      },
      {
        timeframe: '15m',
        label: '15分钟（短期触发）',
        bias: 'neutral',
        trendStrength: 'weak',
        emaAlignment: '窄幅箱体波动',
        rsi14: 49.1,
        macdStatus: '零轴附近横盘',
        bbPosition: '中轨（50%）',
        atrPct: 0.44,
        volumeNote: '观望情绪浓厚',
        keySignal: '等待箱体破位，切忌低位盲目重仓抄底',
      },
    ],
    klineSeries: makeAllTimeframeKlines(2145.8, 'down', 'range', 23),
    derivatives: {
      fundingRatePct: 0.0285,
      fundingAnnualizedPct: 31.2,
      fundingState: 'overheated',
      openInterestUsd: 6250000000,
      openInterestChange24hPct: -1.8,
      longAccountPct: 64.2,
      shortAccountPct: 35.8,
      orderbookBidPct: 44.5,
      basisPct: 0.06,
      summary: '价格弱势但散户多空比高达 64.2%，资金费率偏高（年化 31%），存在典型的“抄底多头拥挤”风险。',
    },
    newsItems: [
      {
        id: 'n-eth-1',
        title: '以太坊主网 Gas 费用降至近 6 个月低位，L2 活跃度分化',
        summary: '链上销毁速率放缓，短期通缩叙事弱化，资金阶段性流向 BTC 与高弹性公链。',
        sourceName: '消息面分析 · 链上与舆情',
        publishedAt: '2026-11-27T14:20:00',
        impact: 'bearish',
        importance: 'medium',
        category: 'symbol',
        impactNote: '基本面缺乏短期强催化，导致 ETH 相对 BTC 弹性偏弱。',
      },
      {
        id: 'n-eth-2',
        title: '质押队列净流入维持稳定，长期筹码抛压有限',
        summary: '机构质押占比稳步维持在 28% 以上，2,000 整数关口下方存在长期价值买盘。',
        sourceName: '消息面分析 · 行业资讯',
        publishedAt: '2026-11-27T08:40:00',
        impact: 'bullish',
        importance: 'low',
        category: 'symbol',
        impactNote: '限制极端崩盘空间，更偏向震荡阴跌寻底。',
      },
    ],
    structured: {
      executiveSummary:
        'ETH-USDT-SWAP 处于日线与 4H 弱势空头压制中，且盘面出现「价格偏弱但散户抄底多单拥挤（多空比 64.2%）」的负向背离信号；短期在未放量收复 2,220 分水岭前，严禁左侧重仓抄底，重点防范跌破 2,080 引发多头清算。',
      horizons: [
        {
          horizon: 'short',
          label: '短期走势',
          window: '24h ~ 72h',
          bias: 'bearish',
          headline: '弱势反抽承压，重点考验 2,080 支撑防守',
          coreDrivers: ['4H 均线空头压制', '多空比偏高易引发向下清杠杆'],
          keyWatch: '观察 2,185~2,220 遇阻回落或 2,080 跌破情况',
        },
        {
          horizon: 'medium',
          label: '中期波段',
          window: '1 ~ 2 周',
          bias: 'neutral',
          headline: '大概率在 1,980 ~ 2,260 区间震荡筑底',
          coreDrivers: ['2,000 关口长线买盘承接', '等待 BTC 确立方向后补涨轮动'],
          keyWatch: 'ETH/BTC 汇率能否止跌回升',
        },
        {
          horizon: 'macro',
          label: '宏观视角',
          window: '1 ~ 3 个月',
          bias: 'bullish',
          headline: '长线随宏观宽松仍有修复空间，但需耐心等右侧信号',
          coreDrivers: ['宏观降息预期', '质押生态与 RWA 叙事中长期支撑'],
          keyWatch: '现货 ETF 资金净流入能否由负转正',
        },
      ],
      keyLevels: {
        strongResistance: [2220, 2310],
        pivotPrice: 2185,
        strongSupport: [2080, 1980],
        watchZone: [1980, 2040],
        invalidationPrice: 2260,
      },
      bullArguments: [
        {
          title: '2,000 整数心理关口存在较强历史买盘',
          detail: '链上质押锁仓稳定，若急跌至 1,980~2,040 区域，短线超卖反抽概率较高。',
          dimension: 'technical',
          weight: 'medium',
        },
        {
          title: 'BTC 强势格局下存在补涨轮动可能',
          detail: '若 BTC 放量突破 98,000，外溢流动性可能带动 ETH 展开修复行情。',
          dimension: 'macro',
          weight: 'medium',
        },
      ],
      bearArguments: [
        {
          title: '散户抄底拥挤 + 资金费率偏高，清算风险突出',
          detail: '多头账户占比高达 64.2%，在下跌趋势中极易成为向下扫流动性目标。',
          dimension: 'derivatives',
          weight: 'high',
        },
        {
          title: '日线与 4H 双重空头排列，反弹量能不足',
          detail: '每次反弹至 4H 中轨即缩量回落，缺乏主力资金主动扫货痕迹。',
          dimension: 'technical',
          weight: 'high',
        },
      ],
      scenarios: [
        {
          key: 'base',
          title: '基准情景 · 反抽遇阻后回测 2,040~2,080',
          probability: 52,
          triggerCondition: '1H 反抽 2,185 附近放量滞涨',
          pathDescription: '清理高倍抄底多单，向下测试 2,040~2,080 需求区后进入低位盘整。',
          targetRange: '2,020 ~ 2,080',
          invalidation: '4H 实体站稳 2,260 上方',
        },
        {
          key: 'bear',
          title: '风险情景 · 跌破 2,080 引发加速清算',
          probability: 30,
          triggerCondition: '放量跌破 2,080 且 BTC 同步回撤',
          pathDescription: '触发多头连环强平，快速下探 1,960~1,980 强支撑带。',
          targetRange: '1,950 ~ 1,980',
          invalidation: '快速收回 2,120 上方',
        },
        {
          key: 'bull',
          title: '反转情景 · 放量收复 2,220 扭转弱势',
          probability: 18,
          triggerCondition: '4H 放量阳线突破并站稳 2,220',
          pathDescription: '空头回补推动快速反攻 2,310~2,360 前期套牢区。',
          targetRange: '2,310 ~ 2,360',
          invalidation: '跌回 2,160 下方',
        },
      ],
      riskWarnings: [
        '逆势抄底是实盘高亏损主因，在日线止跌信号出现前切忌不断加仓摊薄成本。',
        '若做反抽空单，务必以 2,260 作为明确止损线，防止 BTC 突破带动 ETH 暴力轧空。',
      ],
      actionableChecklist: [
        '空仓观望或轻仓关注 2,185~2,220 压力区承压信号',
        '若计划博弈多头，耐心等待 1,980~2,040 放量止跌或右侧站稳 2,220',
        '严格控制单笔止损，拒绝扛单',
      ],
    },
    reportMd: `## 一、核心研判结论
**ETH-USDT-SWAP** 短期走势偏弱（综合评级 **偏空，置信度 69%**）。最大隐患并非单纯指标走弱，而是**结构弱势下的多头过度拥挤**（多空账户比 \`64.2%\`，资金费率年化 \`31.2%\`），向上缺乏追买动力，向下则存在充足的多头止损流动性。

## 二、应对策略
- **多空分水岭**：\`2,185 ~ 2,220\`
- 在有效收复该阻力区前，以防御与耐心等待为主，避免过早左侧重仓抄底。`,
    createdAt: '2026-11-27T18:30:00',
    completedAt: '2026-11-27T18:30:38',
  },
  {
    id: 'dr-sol-20261126',
    symbol: 'SOL-USDT-SWAP',
    instType: 'SWAP',
    mode: 'standard',
    status: 'completed',
    progressStep: '深度研判已完成',
    progressPercent: 100,
    llmModelId: 2,
    llmModelName: 'Qwen-Plus-Search（模拟演示）',
    newsAgentIds: ['news-crypto-1'],
    customContext: null,
    priceAtAnalysis: 238.4,
    currentPrice: 251.2,
    change24hPct: 5.37,
    overallBias: 'strong_bullish',
    confidence: 84,
    timeframes: [
      {
        timeframe: '1d',
        label: '日线（宏观趋势）',
        bias: 'strong_bullish',
        trendStrength: 'strong',
        emaAlignment: '全均线强势多头发散',
        rsi14: 68.5,
        macdStatus: '放量突破前高平台',
        bbPosition: '贴近上轨运行（91%）',
        atrPct: 4.85,
        volumeNote: '成交量连续 3 日高于 20 日均量 1.8 倍',
        keySignal: '强趋势主升段特征显著，回踩均线均为强承接',
      },
      {
        timeframe: '4h',
        label: '4小时（波段结构）',
        bias: 'strong_bullish',
        trendStrength: 'strong',
        emaAlignment: '沿 EMA10 阶梯抬升',
        rsi14: 66.2,
        macdStatus: '金叉持续发散',
        bbPosition: '上轨上方延伸（88%）',
        atrPct: 2.35,
        volumeNote: '买盘主动性极强',
        keySignal: '232 已由强阻力转化为强支撑',
      },
      {
        timeframe: '1h',
        label: '1小时（日内节奏）',
        bias: 'bullish',
        trendStrength: 'moderate',
        emaAlignment: '多头排列',
        rsi14: 64.0,
        macdStatus: '高位温和整固',
        bbPosition: '中上轨（73%）',
        atrPct: 1.18,
        volumeNote: '回调缩量健康',
        keySignal: '235~237 为短线强支撑区',
      },
      {
        timeframe: '15m',
        label: '15分钟（短期触发）',
        bias: 'bullish',
        trendStrength: 'moderate',
        emaAlignment: '短期多头',
        rsi14: 59.4,
        macdStatus: '水上金叉',
        bbPosition: '中上轨（66%）',
        atrPct: 0.56,
        volumeNote: '阶梯放量',
        keySignal: '顺势回踩 15m 中轨可观察接多机会',
      },
    ],
    klineSeries: makeAllTimeframeKlines(238.4, 'up', 'up', 37),
    derivatives: {
      fundingRatePct: 0.0165,
      fundingAnnualizedPct: 18.06,
      fundingState: 'neutral',
      openInterestUsd: 4860000000,
      openInterestChange24hPct: 9.42,
      longAccountPct: 52.8,
      shortAccountPct: 47.2,
      orderbookBidPct: 61.5,
      basisPct: 0.21,
      summary: 'OI 大幅增长 9.42% 且多空账户比均衡（52.8%），呈现典型机构主导的强趋势突破特征。',
    },
    newsItems: [
      {
        id: 'n-sol-1',
        title: 'Solana 链上 DEX 周交易量蝉联第一，稳定币净流入创年内新高',
        summary: '生态高频应用活跃度拉动链上费用收入，基本面与资金面共振走强。',
        sourceName: '消息面分析 · 行业资讯',
        publishedAt: '2026-11-26T16:10:00',
        impact: 'bullish',
        importance: 'high',
        category: 'symbol',
        impactNote: '链上真实需求扩张直接推升估值溢价。',
      },
    ],
    structured: {
      executiveSummary:
        'SOL-USDT-SWAP 四个周期罕见达成全面多头共振，链上生态交易量与合约持仓量同步走强；只要守住 232 突破回踩位，主升浪惯性有望延伸至 255~268 区间。',
      horizons: [
        {
          horizon: 'short',
          label: '短期走势',
          window: '24h ~ 72h',
          bias: 'strong_bullish',
          headline: '强势突破延续，回踩 232~236 承接强劲',
          coreDrivers: ['放量突破前高平台', '盘口买盘占比 61.5%'],
          keyWatch: '回踩 235 附近是否缩量企稳',
        },
        {
          horizon: 'medium',
          label: '中期波段',
          window: '1 ~ 2 周',
          bias: 'strong_bullish',
          headline: '剑指 258~268 目标带，顺势持有并用移动止盈保护利润',
          coreDrivers: ['DEX 交易量领先', 'OI 增幅 +9.4% 无过热费率'],
          keyWatch: '跟踪日线 RSI 超买钝化后的背离信号',
        },
        {
          horizon: 'macro',
          label: '宏观视角',
          window: '1 ~ 3 个月',
          bias: 'bullish',
          headline: '高 Beta 主流龙头，牛市环境弹性显著优于大盘',
          coreDrivers: ['生态资金沉淀', '高流动性主流资产地位稳固'],
          keyWatch: '大盘系统性回撤时注意高波动回撤风险',
        },
      ],
      keyLevels: {
        strongResistance: [248, 265],
        pivotPrice: 232,
        strongSupport: [224, 212],
        watchZone: [232, 237],
        invalidationPrice: 223,
      },
      bullArguments: [
        {
          title: '全周期共振突破，量价配合极佳',
          detail: '日线放量突破整理平台，15m/1h/4h/1d 方向完全一致，趋势动能强劲。',
          dimension: 'technical',
          weight: 'high',
        },
        {
          title: '链上真实需求与增量资金同步放大',
          detail: 'DEX 活跃度创新高叠加 OI 增长 9.42%，属于基本面驱动的强势上涨。',
          dimension: 'news',
          weight: 'high',
        },
      ],
      bearArguments: [
        {
          title: '日线 RSI 接近 70 超买区，短线波动率放大',
          detail: 'ATR 达 4.85%，追高后哪怕正常技术性回踩也可能带来 5% 左右浮亏。',
          dimension: 'technical',
          weight: 'medium',
        },
      ],
      scenarios: [
        {
          key: 'base',
          title: '基准情景 · 沿 4H 均线震荡推升',
          probability: 60,
          triggerCondition: '回踩 232~237 不破并重拾放量',
          pathDescription: '稳步向上测试 248，消化后冲击 258~265 区间。',
          targetRange: '255 ~ 265',
          invalidation: '4H 收盘跌破 223',
        },
        {
          key: 'bull',
          title: '加速情景 · 逼空直冲 275',
          probability: 25,
          triggerCondition: '连续放量突破 248 颈线',
          pathDescription: '情绪与趋势资金共振加速赶顶。',
          targetRange: '268 ~ 278',
          invalidation: '放量长阴吞没突破 K 线',
        },
        {
          key: 'bear',
          title: '回调情景 · 假突破回落至箱体中轴',
          probability: 15,
          triggerCondition: '跌破 232 且 BTC 走弱',
          pathDescription: '回踩 212~224 强支撑带重新蓄势。',
          targetRange: '212 ~ 224',
          invalidation: '重新站回 236 上方',
        },
      ],
      riskWarnings: [
        'SOL 波动率显著高于 BTC，需按 ATR 适当下调单笔仓位。',
        '强势品种切忌摸顶做空，逆势空单风险收益比极差。',
      ],
      actionableChecklist: [
        '顺势交易：回调至 232~237 企稳分批介入',
        '移动止盈：盈利后随 4H EMA20 上移保护位',
        '防守线：223 跌破无条件离场',
      ],
    },
    reportMd: `## 一、核心研判结论
**SOL-USDT-SWAP** 四周期共振向上，综合评级 **强烈看多（置信度 84%）**。生态资金活跃度与合约持仓增量形成良性正循环，建议顺势而为、以 \`232\` 作为核心回踩防守参考。`,
    createdAt: '2026-11-26T19:15:00',
    completedAt: '2026-11-26T19:15:29',
  },
]

let mockStore: DeepResearchReport[] = [...INITIAL_REPORTS]

function toListItem(r: DeepResearchReport): DeepResearchListItem {
  return {
    id: r.id,
    symbol: r.symbol,
    mode: r.mode,
    status: r.status,
    llmModelName: r.llmModelName,
    priceAtAnalysis: r.priceAtAnalysis,
    currentPrice: r.currentPrice,
    overallBias: r.overallBias,
    confidence: r.confidence,
    executiveSummary: r.structured.executiveSummary,
    createdAt: r.createdAt,
    completedAt: r.completedAt,
  }
}

export async function mockListDeepResearch(params?: {
  symbol?: string
  page?: number
  pageSize?: number
}): Promise<{ list: DeepResearchListItem[]; total: number }> {
  const keyword = (params?.symbol || '').trim().toUpperCase()
  const filtered = keyword
    ? mockStore.filter((r) => r.symbol.toUpperCase().includes(keyword))
    : mockStore
  return {
    list: filtered.map(toListItem),
    total: filtered.length,
  }
}

export async function mockGetDeepResearchDetail(id: string): Promise<DeepResearchReport> {
  const hit = mockStore.find((r) => r.id === id)
  if (!hit) {
    throw new Error('未找到对应的深度研报记录')
  }
  return hit
}

export async function mockDeleteDeepResearch(id: string): Promise<{ deleted: boolean }> {
  mockStore = mockStore.filter((r) => r.id !== id)
  return { deleted: true }
}

/** 模拟异步多阶段流水线：按步骤回调进度，最终生成新的定制化 Mock 研报 */
export async function mockRunDeepResearchPipeline(
  dto: CreateDeepResearchDto,
  onProgress?: (step: string, percent: number) => void
): Promise<DeepResearchReport> {
  const steps = dto.mode === 'deep' ? STEP_SEQUENCE : STEP_SEQUENCE.filter((_, idx) => idx !== 3)
  for (const s of steps) {
    onProgress?.(s.step, s.percent)
    await new Promise((resolve) => setTimeout(resolve, s.delayMs))
  }
  return mockCreateDeepResearch(dto)
}

export async function mockCreateDeepResearch(dto: CreateDeepResearchDto): Promise<DeepResearchReport> {
  const cleanSymbol = dto.symbol.trim().toUpperCase() || 'BTC-USDT-SWAP'
  const template =
    mockStore.find((r) => r.symbol.toUpperCase() === cleanSymbol) || mockStore[0]

  const seed = cleanSymbol.split('').reduce((acc, ch) => acc + ch.charCodeAt(0), 0)
  const priceGuess =
    template.symbol === cleanSymbol
      ? template.currentPrice
      : cleanSymbol.includes('BTC')
        ? 96850
        : cleanSymbol.includes('ETH')
          ? 2120
          : cleanSymbol.includes('SOL')
            ? 246.5
            : cleanSymbol.includes('BNB')
              ? 645.2
              : Number((1.2 + (seed % 85) * 0.45).toFixed(3))

  const biases: ResearchBias[] = ['bullish', 'strong_bullish', 'neutral', 'bearish']
  const bias: ResearchBias = template.symbol === cleanSymbol ? template.overallBias : biases[seed % biases.length]
  const isBull = bias === 'bullish' || bias === 'strong_bullish'
  const nowIso = new Date().toISOString()

  const r1 = Number((priceGuess * 1.028).toFixed(priceGuess >= 100 ? 2 : 4))
  const r2 = Number((priceGuess * 1.056).toFixed(priceGuess >= 100 ? 2 : 4))
  const pivot = Number((priceGuess * 0.992).toFixed(priceGuess >= 100 ? 2 : 4))
  const s1 = Number((priceGuess * 0.968).toFixed(priceGuess >= 100 ? 2 : 4))
  const s2 = Number((priceGuess * 0.938).toFixed(priceGuess >= 100 ? 2 : 4))

  const customNote = (dto.customContext || '').trim()
  const newsItems = [...template.newsItems.filter((n) => n.category !== 'user_note')]
  if (customNote) {
    newsItems.unshift({
      id: `n-user-${Date.now()}`,
      title: `用户补充关注事件`,
      summary: customNote,
      sourceName: '用户手动补充',
      publishedAt: nowIso,
      impact: isBull ? 'bullish' : 'neutral',
      importance: 'high',
      category: 'user_note',
      impactNote: '已纳入本次首席策略师综合裁决与情景推演权重。',
    })
  }

  const created: DeepResearchReport = {
    ...JSON.parse(JSON.stringify(template)),
    id: `dr-${Date.now()}`,
    symbol: cleanSymbol,
    instType: cleanSymbol.endsWith('-SWAP') ? 'SWAP' : 'SPOT',
    mode: dto.mode,
    status: 'completed',
    progressStep: '深度研判已完成',
    progressPercent: 100,
    llmModelId: dto.llmModelId ?? null,
    llmModelName: dto.llmModelName || '默认模型（Mock 演示）',
    newsAgentIds: dto.newsAgentIds || [],
    customContext: customNote || null,
    priceAtAnalysis: priceGuess,
    currentPrice: priceGuess,
    overallBias: bias,
    confidence: dto.mode === 'deep' ? 79 : 73,
    klineSeries: makeAllTimeframeKlines(priceGuess, isBull ? 'up' : 'range', isBull ? 'up' : 'down', seed),
    newsItems,
    structured: {
      ...JSON.parse(JSON.stringify(template.structured)),
      executiveSummary: `${cleanSymbol} 当前多周期结构呈现「${
        isBull ? '大周期偏多、短周期震荡蓄势' : '高位分歧加大、等待方向确认'
      }」特征${customNote ? `；结合你补充的关注点（${customNote.slice(0, 42)}），` : '，'}建议重点围绕分水岭 ${pivot} 与关键支撑 ${s1} 制定分批计划，严守 ${s2} 失效风控线。`,
      keyLevels: {
        strongResistance: [r1, r2],
        pivotPrice: pivot,
        strongSupport: [s1, s2],
        watchZone: [s1, pivot],
        invalidationPrice: s2,
      },
    },
    reportMd: `## 一、${cleanSymbol} 综合深度研判（Mock 演示）
- **分析模式**：${dto.mode === 'deep' ? '深度多空对抗（多头 + 空头 + 主审）' : '标准综合研判'}
- **使用模型**：${dto.llmModelName || '默认模型'}
- **基准价格**：\`${priceGuess}\`
${customNote ? `- **纳入的补充事件**：${customNote}\n` : ''}
## 二、核心结论与关键点位
- **强阻力区**：\`${r1}\` / \`${r2}\`
- **多空分水岭**：\`${pivot}\`
- **强支撑区**：\`${s1}\` / \`${s2}\`

> 当前为前端原型 Mock 数据演示。确认交互、图表与研报呈现满意后，即可对接真实 OKX 多周期数据、资金费率/OI、本地消息面资讯库与真实 LLM 流水线。`,
    createdAt: nowIso,
    completedAt: nowIso,
  }

  mockStore = [created, ...mockStore]
  return created
}
