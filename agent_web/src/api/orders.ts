import { request } from './request'

/** 交易所代码 */
export type ExchangeCode = 'binance' | 'okx' | 'bybit'

/** 订单方向 */
export type OrderSide = 'buy' | 'sell'

/** 订单类型 */
export type OrderType = 'market' | 'limit' | 'oco' | 'conditional' | string

/** 订单状态 */
export type OrderStatus = 'open' | 'live' | 'pending' | 'filled' | 'partial' | 'partially_filled' | 'cancelled' | 'canceled' | 'failed' | string

/** 订单列表项（与后端对齐） */
export interface OrderListItem {
  id: string
  orderId?: string
  instId?: string
  accountId?: string
  accountRemark?: string
  exchange: ExchangeCode
  symbol: string
  side: OrderSide
  posSide?: string
  action?: string | null
  type: OrderType
  orderType?: OrderType
  quantity: string
  size?: string
  price?: string | null
  avgFilledPrice?: string | null
  filledQuantity?: string
  filledSize?: string
  stopLossPrice?: string | number | null
  takeProfitPrice?: string | number | null
  leverage?: string | number | null
  reduceOnly?: boolean
  pnl?: string | number | null
  executionRole?: string | null
  isAlgoOrder?: boolean
  amount?: string
  fee?: string | null
  status: OrderStatus
  state?: string
  createdAt: string
  updatedAt?: string
}

/** 成交明细项（可单独接口或合并在订单详情） */
export interface TradeListItem {
  id: string
  orderId: string
  accountId?: string
  accountRemark?: string
  exchange: ExchangeCode
  symbol: string
  side: OrderSide
  quantity: string
  price: string
  amount: string
  fee: string
  createdAt: string
}

/** 订单列表查询参数 */
export interface OrderListParams {
  startTime?: string
  endTime?: string
  exchange?: ExchangeCode
  accountId?: string
  symbol?: string
  side?: OrderSide
  status?: OrderStatus
  page?: number
  pageSize?: number
}

/** 订单列表响应 */
export interface OrderListRes {
  list: OrderListItem[]
  total: number
  statusCounts?: {
    all: number
    open: number
    filled: number
    cancelled: number
  }
}

/** 成交列表查询参数 */
export interface TradeListParams {
  startTime?: string
  endTime?: string
  exchange?: ExchangeCode
  accountId?: string
  symbol?: string
  side?: OrderSide
  page?: number
  pageSize?: number
}

/** 成交列表响应 */
export interface TradeListRes {
  list: TradeListItem[]
  total: number
}

export const ordersApi = {
  getList(params?: OrderListParams): Promise<OrderListRes> {
    return request.get('/v1/orders', { params }) as Promise<OrderListRes>
  },

  /** 成交明细列表（静态阶段可用 Mock） */
  getTrades(params?: TradeListParams): Promise<TradeListRes> {
    return request.get('/v1/trades', { params }) as Promise<TradeListRes>
  },
}
