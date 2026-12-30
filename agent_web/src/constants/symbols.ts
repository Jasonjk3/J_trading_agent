/**
 * 交易标的常量：加密货币 + OKX 美股 USDT 永续合约。
 *
 * 策略内统一使用 canonical 形式（如 BTCUSDT / AAPLUSDT），
 * 后端执行层会自动映射为 OKX 永续 instId（BTC-USDT-SWAP / AAPL-USDT-SWAP）。
 * 美股在 OKX 无现货，行情/K线/回测均走 -USDT-SWAP。
 */

export const CRYPTO_SYMBOLS = [
  'BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT',
  'ADAUSDT', 'DOGEUSDT', 'AVAXUSDT', 'DOTUSDT', 'LINKUSDT',
  'MATICUSDT', 'LTCUSDT', 'ATOMUSDT', 'UNIUSDT', 'APTUSDT',
]

export interface UsStockPerp {
  base: string
  name: string
  category: 'stock' | 'etf' | 'index'
}

/** 热门美股永续（与后端 lib/okx/stock_perps.py POPULAR_US_STOCK_PERPS 保持一致） */
export const US_STOCK_PERPS: UsStockPerp[] = [
  { base: 'AAPL', name: '苹果', category: 'stock' },
  { base: 'MSFT', name: '微软', category: 'stock' },
  { base: 'NVDA', name: '英伟达', category: 'stock' },
  { base: 'GOOGL', name: '谷歌', category: 'stock' },
  { base: 'AMZN', name: '亚马逊', category: 'stock' },
  { base: 'META', name: 'Meta', category: 'stock' },
  { base: 'TSLA', name: '特斯拉', category: 'stock' },
  { base: 'AVGO', name: '博通', category: 'stock' },
  { base: 'NFLX', name: '奈飞', category: 'stock' },
  { base: 'ORCL', name: '甲骨文', category: 'stock' },
  { base: 'AMD', name: 'AMD', category: 'stock' },
  { base: 'TSM', name: '台积电', category: 'stock' },
  { base: 'MU', name: '美光科技', category: 'stock' },
  { base: 'INTC', name: '英特尔', category: 'stock' },
  { base: 'ARM', name: 'ARM', category: 'stock' },
  { base: 'SMCI', name: '超微电脑', category: 'stock' },
  { base: 'COIN', name: 'Coinbase', category: 'stock' },
  { base: 'MSTR', name: 'Strategy', category: 'stock' },
  { base: 'HOOD', name: 'Robinhood', category: 'stock' },
  { base: 'CRCL', name: 'Circle', category: 'stock' },
  { base: 'MARA', name: 'MARA', category: 'stock' },
  { base: 'PLTR', name: 'Palantir', category: 'stock' },
  { base: 'JPM', name: '摩根大通', category: 'stock' },
  { base: 'LLY', name: '礼来', category: 'stock' },
  { base: 'PDD', name: '拼多多', category: 'stock' },
  { base: 'SPY', name: '标普500 ETF', category: 'etf' },
  { base: 'QQQ', name: '纳指100 ETF', category: 'etf' },
  { base: 'IWM', name: '罗素2000 ETF', category: 'etf' },
  { base: 'US500', name: '标普500指数', category: 'index' },
  { base: 'US100', name: '纳斯达克100指数', category: 'index' },
]

export interface CommodityPerp {
  base: string
  name: string
  category: 'commodity'
}

/** 热门大宗商品永续（与后端 lib/okx/stock_perps.py POPULAR_COMMODITY_PERPS 保持一致） */
export const COMMODITY_PERPS: CommodityPerp[] = [
  { base: 'XAU', name: '黄金', category: 'commodity' },
  { base: 'XAG', name: '白银', category: 'commodity' },
  { base: 'CL', name: 'WTI原油', category: 'commodity' },
  { base: 'BZ', name: '布伦特原油', category: 'commodity' },
  { base: 'NG', name: '天然气', category: 'commodity' },
  { base: 'XPT', name: '铂金', category: 'commodity' },
  { base: 'XPD', name: '钯金', category: 'commodity' },
  { base: 'XCU', name: '铜', category: 'commodity' },
]

export interface SymbolOption {
  value: string
  label: string
}

export interface SymbolOptionGroup {
  label: string
  options: SymbolOption[]
}

/** 策略授权交易对下拉（canonical 形式），按资产类别分组 */
export const STRATEGY_SYMBOL_GROUPS: SymbolOptionGroup[] = [
  {
    label: '加密货币 USDT 永续',
    options: CRYPTO_SYMBOLS.map((s) => ({ value: s, label: s })),
  },
  {
    label: '大宗商品 USDT 永续',
    options: COMMODITY_PERPS.map((s) => ({ value: `${s.base}USDT`, label: `${s.base}USDT · ${s.name}` })),
  },
  {
    label: '美股 USDT 永续',
    options: US_STOCK_PERPS.map((s) => ({ value: `${s.base}USDT`, label: `${s.base}USDT · ${s.name}` })),
  },
]

/** OKX instId 形式（如 AAPL-USDT-SWAP / XAU-USDT-SWAP） */
export const US_STOCK_SWAP_INST_IDS = US_STOCK_PERPS.map((s) => `${s.base}-USDT-SWAP`)
export const COMMODITY_SWAP_INST_IDS = COMMODITY_PERPS.map((s) => `${s.base}-USDT-SWAP`)

const US_STOCK_BASE_SET = new Set(US_STOCK_PERPS.map((s) => s.base))
const COMMODITY_BASE_SET = new Set(COMMODITY_PERPS.map((s) => s.base))

/** 粗略判断标的是否为热门美股永续（用于展示标签，后端以完整注册表为准） */
export function isUsStockSymbol(symbol?: string | null): boolean {
  if (!symbol) return false
  const raw = symbol.toUpperCase().replace(/-SWAP$/, '').replace(/[-/_]/g, '')
  const base = raw.endsWith('USDT') ? raw.slice(0, -4) : raw
  return US_STOCK_BASE_SET.has(base)
}

/** 粗略判断标的是否为热门大宗商品永续（用于展示标签，后端以完整注册表为准） */
export function isCommoditySymbol(symbol?: string | null): boolean {
  if (!symbol) return false
  const raw = symbol.toUpperCase().replace(/-SWAP$/, '').replace(/[-/_]/g, '')
  const base = raw.endsWith('USDT') ? raw.slice(0, -4) : raw
  return COMMODITY_BASE_SET.has(base)
}
