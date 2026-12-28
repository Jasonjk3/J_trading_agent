/**
 * 常用技术指标计算工具（纯前端确定性计算，兼容 ECharts 空值 '-'）
 * 支持：SMA、EMA、BOLL(20, 2)、MACD(12, 26, 9)、RSI(6/14)、KDJ(9, 3, 3)
 */

export type IndicatorValue = number | '-'

export interface BollResult {
  upper: IndicatorValue[]
  mid: IndicatorValue[]
  lower: IndicatorValue[]
}

export interface MacdResult {
  dif: IndicatorValue[]
  dea: IndicatorValue[]
  hist: IndicatorValue[]
}

export interface KdjResult {
  k: IndicatorValue[]
  d: IndicatorValue[]
  j: IndicatorValue[]
}

function roundVal(n: number, digits = 6): number {
  if (!Number.isFinite(n)) return 0
  const f = 10 ** digits
  return Math.round(n * f) / f
}

export function calcSMA(values: number[], period: number): IndicatorValue[] {
  if (period <= 0) return values.map(() => '-')
  const out: IndicatorValue[] = []
  let sum = 0
  for (let i = 0; i < values.length; i += 1) {
    sum += values[i]
    if (i >= period) {
      sum -= values[i - period]
    }
    if (i < period - 1) {
      out.push('-')
    } else {
      out.push(roundVal(sum / period))
    }
  }
  return out
}

export function calcEMA(values: number[], period: number): IndicatorValue[] {
  if (period <= 0 || values.length === 0) return []
  const k = 2 / (period + 1)
  const out: IndicatorValue[] = []
  let prev = values[0]
  for (let i = 0; i < values.length; i += 1) {
    const v = values[i]
    if (i === 0) {
      prev = v
    } else {
      prev = v * k + prev * (1 - k)
    }
    out.push(i < Math.min(period - 1, values.length - 1) && period >= 50 ? '-' : roundVal(prev))
  }
  return out
}

/** 内部原始 EMA（不隐藏前导值，供 MACD 等衍生指标计算） */
function calcRawEMA(values: number[], period: number): number[] {
  if (values.length === 0) return []
  const k = 2 / (period + 1)
  const out: number[] = [values[0]]
  for (let i = 1; i < values.length; i += 1) {
    out.push(values[i] * k + out[i - 1] * (1 - k))
  }
  return out
}

export function calcBOLL(values: number[], period = 20, mult = 2): BollResult {
  const upper: IndicatorValue[] = []
  const mid: IndicatorValue[] = []
  const lower: IndicatorValue[] = []
  for (let i = 0; i < values.length; i += 1) {
    if (i < period - 1) {
      upper.push('-')
      mid.push('-')
      lower.push('-')
      continue
    }
    let sum = 0
    for (let j = i - period + 1; j <= i; j += 1) {
      sum += values[j]
    }
    const avg = sum / period
    let variance = 0
    for (let j = i - period + 1; j <= i; j += 1) {
      const diff = values[j] - avg
      variance += diff * diff
    }
    const std = Math.sqrt(variance / period)
    mid.push(roundVal(avg))
    upper.push(roundVal(avg + mult * std))
    lower.push(roundVal(avg - mult * std))
  }
  return { upper, mid, lower }
}

export function calcMACD(
  closes: number[],
  fastPeriod = 12,
  slowPeriod = 26,
  signalPeriod = 9,
): MacdResult {
  if (closes.length === 0) return { dif: [], dea: [], hist: [] }
  const emaFast = calcRawEMA(closes, fastPeriod)
  const emaSlow = calcRawEMA(closes, slowPeriod)
  const difRaw = closes.map((_, i) => emaFast[i] - emaSlow[i])
  const deaRaw = calcRawEMA(difRaw, signalPeriod)
  return {
    dif: difRaw.map((v) => roundVal(v, 5)),
    dea: deaRaw.map((v) => roundVal(v, 5)),
    hist: difRaw.map((v, i) => roundVal((v - deaRaw[i]) * 2, 5)),
  }
}

export function calcRSI(closes: number[], period = 14): IndicatorValue[] {
  const out: IndicatorValue[] = []
  if (closes.length === 0) return out
  let avgGain = 0
  let avgLoss = 0
  for (let i = 0; i < closes.length; i += 1) {
    if (i === 0) {
      out.push('-')
      continue
    }
    const delta = closes[i] - closes[i - 1]
    const gain = delta > 0 ? delta : 0
    const loss = delta < 0 ? -delta : 0
    if (i < period) {
      avgGain += gain
      avgLoss += loss
      out.push('-')
    } else if (i === period) {
      avgGain = (avgGain + gain) / period
      avgLoss = (avgLoss + loss) / period
      const rs = avgLoss === 0 ? 100 : avgGain / avgLoss
      const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + rs)
      out.push(roundVal(rsi, 2))
    } else {
      avgGain = (avgGain * (period - 1) + gain) / period
      avgLoss = (avgLoss * (period - 1) + loss) / period
      const rs = avgLoss === 0 ? 100 : avgGain / avgLoss
      const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + rs)
      out.push(roundVal(rsi, 2))
    }
  }
  return out
}

export function calcKDJ(
  highs: number[],
  lows: number[],
  closes: number[],
  period = 9,
  m1 = 3,
  m2 = 3,
): KdjResult {
  const kOut: IndicatorValue[] = []
  const dOut: IndicatorValue[] = []
  const jOut: IndicatorValue[] = []
  let kPrev = 50
  let dPrev = 50
  for (let i = 0; i < closes.length; i += 1) {
    const start = Math.max(0, i - period + 1)
    let hh = -Infinity
    let ll = Infinity
    for (let j = start; j <= i; j += 1) {
      if (highs[j] > hh) hh = highs[j]
      if (lows[j] < ll) ll = lows[j]
    }
    const rsv = hh === ll ? 50 : ((closes[i] - ll) / (hh - ll)) * 100
    const k = ((m1 - 1) * kPrev + rsv) / m1
    const d = ((m2 - 1) * dPrev + k) / m2
    const j = 3 * k - 2 * d
    kPrev = k
    dPrev = d
    if (i < period - 1) {
      kOut.push('-')
      dOut.push('-')
      jOut.push('-')
    } else {
      kOut.push(roundVal(k, 2))
      dOut.push(roundVal(d, 2))
      jOut.push(roundVal(j, 2))
    }
  }
  return { k: kOut, d: dOut, j: jOut }
}

export function formatDynamicPrice(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '' || value === '-') return '-'
  const n = typeof value === 'number' ? value : parseFloat(String(value))
  if (!Number.isFinite(n)) return '-'
  const abs = Math.abs(n)
  const decimals = abs >= 1000 ? 2 : abs >= 10 ? 2 : abs >= 1 ? 4 : abs >= 0.01 ? 5 : 6
  return n.toLocaleString('en-US', {
    minimumFractionDigits: Math.min(2, decimals),
    maximumFractionDigits: decimals,
  })
}
