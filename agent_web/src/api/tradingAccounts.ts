import { request } from './request'
import type { ExchangeCode, WalletBalanceItem } from './analytics'

export interface TradingAccountSummary {
  totalEqUsd: string
  totalAvailableUsd: string
  totalFrozenUsd: string
  totalUnrealizedPnl: string
  recentNetProfit: string
  recentTotalFee: string
  recentTradeCount: number
  winRate: string | null
  positionCount: number
  accountCount: number
  complete: boolean
  warnings: string[]
  as_of?: string
  environment?: 'sandbox' | 'live'
}

export interface TradingAccountCard {
  accountId: string
  exchange: ExchangeCode
  remark: string
  apiKeyMasked?: string
  readOnly: boolean
  isSandbox?: boolean
  environment?: 'sandbox' | 'live'
  enabled: boolean
  bindStatus: string
  totalEqUsd: string
  availableUsd: string
  frozenUsd: string
  unrealizedPnl: string
  positionCount: number
  recentNetProfit: string
  recentTotalFee: string
  recentTradeCount: number
  winRate: string | null
  balances: WalletBalanceItem[]
  updatedAt?: string | null
  error?: string | null
}

export interface TradingAccountProfitTrendPoint {
  date: string
  profit: string
  cumulative: string
  tradeCount: number
}

export interface TradingAccountOverviewRes {
  summary: TradingAccountSummary
  accounts: TradingAccountCard[]
  balances: WalletBalanceItem[]
  profitTrend: {
    period: 'day' | 'week'
    points: TradingAccountProfitTrendPoint[]
  }
  days: number
  from: string
  to: string
  selectedAccountId?: string | null
}

export interface TradingAccountOverviewParams {
  days?: 7 | 30 | 90
  period?: 'day' | 'week'
  accountId?: string
}

export const tradingAccountsApi = {
  getOverview(params?: TradingAccountOverviewParams): Promise<TradingAccountOverviewRes> {
    return request.get('/v1/trading-accounts/overview', { params }) as Promise<TradingAccountOverviewRes>
  },
}
