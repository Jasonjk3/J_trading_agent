#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易账号管理聚合服务
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import get_exchange_accounts
from app.v1.services.analytics_queries import money, net_pnl
from app.v1.services.analytics_service import AnalyticsService
from app.v1.services.position_service import PositionService
from app.v1.services.query_contracts import resolve_account_is_sandbox, trading_sandbox_mode, utc_now
from models.inner_models.exchange_account_model import (
    BindStatus,
    ExchangeAccountModel,
)


def _safe_decimal(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        dec = Decimal(str(val))
        return dec if dec.is_finite() else Decimal("0")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _fmt_money(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.01")))


def _fmt_decimal(val: Decimal) -> str:
    normalized = format(val.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return "0" if normalized in ("", "-0") else normalized


class TradingAccountService:
    """交易账号管理概览服务（聚合余额、近期收益与持仓摘要）"""

    def __init__(
        self,
        analytics_service: Optional[AnalyticsService] = None,
        position_service: Optional[PositionService] = None,
    ):
        self._analytics_service = analytics_service or AnalyticsService()
        self._position_service = position_service or PositionService()

    async def get_overview(
        self,
        session: AsyncSession,
        user_id: str,
        days: int = 30,
        period: str = "day",
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取交易账号总览、各账号余额与近期收益趋势"""
        if days not in (7, 30, 90):
            raise ValueError("days 仅支持 7、30 或 90")
        if period not in ("day", "week"):
            raise ValueError("period 仅支持 day 或 week")

        now = datetime.now()
        to_date = now.strftime("%Y-%m-%d")
        from_date = (now - timedelta(days=days)).strftime("%Y-%m-%d")

        accounts = await get_exchange_accounts(
            session=session,
            user_id=user_id,
            enabled=True,
            bind_status=BindStatus.SUCCESS,
        )

        if not accounts:
            return {
                "summary": {
                    "totalEqUsd": "0.00",
                    "totalAvailableUsd": "0.00",
                    "totalFrozenUsd": "0.00",
                    "totalUnrealizedPnl": "0.00",
                    "recentNetProfit": "0.00",
                    "recentTotalFee": "0.00",
                    "recentTradeCount": 0,
                    "winRate": None,
                    "positionCount": 0,
                    "accountCount": 0,
                    "complete": True,
                    "warnings": ["尚未绑定已启用且校验成功的交易账号，请前往系统管理 → 交易所配置进行添加"],
                    "as_of": utc_now(),
                    "environment": "sandbox" if trading_sandbox_mode() else "live",
                },
                "accounts": [],
                "balances": [],
                "profitTrend": {
                    "period": period,
                    "points": [],
                },
                "days": days,
                "from": from_date,
                "to": to_date,
                "selectedAccountId": account_id,
            }

        account_results = await asyncio.gather(
            *(self._fetch_single_account(acc, from_date, to_date) for acc in accounts)
        )

        account_cards: List[Dict[str, Any]] = []
        history_by_account: Dict[str, List[Dict[str, Any]]] = {}
        balances_by_account: Dict[str, List[Dict[str, Any]]] = {}

        for card, hist_rows, bal_items in account_results:
            account_cards.append(card)
            history_by_account[card["accountId"]] = hist_rows
            balances_by_account[card["accountId"]] = bal_items

        if account_id:
            target_cards = [c for c in account_cards if c["accountId"] == account_id]
            if not target_cards:
                raise ValueError("指定的交易账号不存在或未启用")
        else:
            target_cards = account_cards

        target_ids = {c["accountId"] for c in target_cards}

        total_eq = Decimal("0")
        total_avail = Decimal("0")
        total_frozen = Decimal("0")
        total_upl = Decimal("0")
        total_pos_count = 0
        failed_accounts: List[str] = []

        for card in target_cards:
            if card.get("error"):
                failed_accounts.append(card["accountId"])
            total_eq += _safe_decimal(card.get("totalEqUsd"))
            total_avail += _safe_decimal(card.get("availableUsd"))
            total_frozen += _safe_decimal(card.get("frozenUsd"))
            total_upl += _safe_decimal(card.get("unrealizedPnl"))
            total_pos_count += int(card.get("positionCount") or 0)

        target_history: List[Dict[str, Any]] = []
        for aid in target_ids:
            target_history.extend(history_by_account.get(aid, []))

        recent_net = Decimal("0")
        recent_fee = Decimal("0")
        win_count = 0
        for row in target_history:
            row_net = net_pnl(row)
            recent_net += row_net
            recent_fee += -money(row.get("fee"))
            if row_net > 0:
                win_count += 1

        trade_count = len(target_history)
        win_rate = (
            f"{(Decimal(win_count) / Decimal(trade_count) * Decimal('100')).quantize(Decimal('0.1'))}"
            if trade_count > 0
            else None
        )

        # 合并选中范围内的币种余额明细
        merged_balances = self._merge_balances(
            [item for aid in target_ids for item in balances_by_account.get(aid, [])]
        )

        # 构建近期收益趋势
        trend_points = self._build_profit_trend(target_history, period=period)

        warnings: List[str] = []
        if failed_accounts:
            warnings.append("部分交易账号数据拉取失败，汇总可能不完整")
        if target_cards:
            warnings.append("近期收益基于交易所返回的历史平仓记录统计，不含出入金变动")

        return {
            "summary": {
                "totalEqUsd": _fmt_money(total_eq),
                "totalAvailableUsd": _fmt_money(total_avail),
                "totalFrozenUsd": _fmt_money(total_frozen),
                "totalUnrealizedPnl": _fmt_money(total_upl),
                "recentNetProfit": _fmt_money(recent_net),
                "recentTotalFee": _fmt_money(recent_fee),
                "recentTradeCount": trade_count,
                "winRate": win_rate,
                "positionCount": total_pos_count,
                "accountCount": len(account_cards),
                "complete": len(failed_accounts) == 0,
                "warnings": warnings,
                "as_of": utc_now(),
                "environment": "sandbox" if trading_sandbox_mode() else "live",
            },
            "accounts": account_cards,
            "balances": merged_balances,
            "profitTrend": {
                "period": period,
                "points": trend_points,
            },
            "days": days,
            "from": from_date,
            "to": to_date,
            "selectedAccountId": account_id,
        }

    async def _fetch_single_account(
        self,
        account: ExchangeAccountModel,
        from_date: str,
        to_date: str,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        """并发拉取单个账号的余额、当前持仓与近期历史持仓"""
        bal_res, pos_res, hist_res = await asyncio.gather(
            self._analytics_service._fetch_account_balance(account),
            self._position_service._fetch_positions_from_exchange(account),
            self._analytics_service._fetch_positions_history(
                account, from_date=from_date, to_date=to_date
            ),
            return_exceptions=True,
        )

        errors: List[str] = []

        total_eq = Decimal("0")
        available_usd = Decimal("0")
        frozen_usd = Decimal("0")
        balances: List[Dict[str, Any]] = []
        updated_at: Optional[str] = None

        if isinstance(bal_res, Exception):
            logger.warning("获取账号余额失败 (account={}): {}", account.id, bal_res)
            errors.append("余额查询失败")
        elif isinstance(bal_res, dict):
            total_eq = _safe_decimal(bal_res.get("totalEqUsd"))
            updated_at = bal_res.get("updatedAt")
            raw_balances = bal_res.get("balances") or []
            for item in raw_balances:
                eq_usd = _safe_decimal(item.get("eqUsd"))
                total_qty = _safe_decimal(item.get("total"))
                avail_qty = _safe_decimal(item.get("available"))
                frozen_qty = _safe_decimal(item.get("frozen"))
                if total_qty > 0 and eq_usd > 0:
                    available_usd += eq_usd * (avail_qty / total_qty)
                    frozen_usd += eq_usd * (frozen_qty / total_qty)
                elif item.get("currency") in ("USDT", "USDC", "USD"):
                    available_usd += avail_qty
                    frozen_usd += frozen_qty
                balances.append(item)

        unrealized_pnl = Decimal("0")
        position_count = 0
        if isinstance(pos_res, Exception):
            logger.warning("获取账号持仓失败 (account={}): {}", account.id, pos_res)
            errors.append("持仓查询失败")
        elif isinstance(pos_res, list):
            position_count = len(pos_res)
            for pos in pos_res:
                unrealized_pnl += _safe_decimal(pos.get("unrealizedPnl"))

        history_rows: List[Dict[str, Any]] = []
        recent_net_profit = Decimal("0")
        recent_fee = Decimal("0")
        win_count = 0
        if isinstance(hist_res, Exception):
            logger.warning("获取账号历史收益失败 (account={}): {}", account.id, hist_res)
            errors.append("近期收益查询失败")
        elif isinstance(hist_res, list):
            history_rows = hist_res
            for row in history_rows:
                row_net = net_pnl(row)
                recent_net_profit += row_net
                recent_fee += -money(row.get("fee"))
                if row_net > 0:
                    win_count += 1

        trade_count = len(history_rows)
        win_rate = (
            f"{(Decimal(win_count) / Decimal(trade_count) * Decimal('100')).quantize(Decimal('0.1'))}"
            if trade_count > 0
            else None
        )

        is_sb = resolve_account_is_sandbox(account)
        card = {
            "accountId": str(account.id),
            "exchange": account.exchange.value,
            "remark": account.remark or f"{account.exchange.value.upper()} 账户",
            "apiKeyMasked": account.get_api_key_masked(),
            "readOnly": bool(account.read_only),
            "isSandbox": is_sb,
            "environment": "sandbox" if is_sb else "live",
            "enabled": bool(account.enabled),
            "bindStatus": account.bind_status.value if account.bind_status else "success",
            "totalEqUsd": _fmt_money(total_eq),
            "availableUsd": _fmt_money(available_usd),
            "frozenUsd": _fmt_money(frozen_usd),
            "unrealizedPnl": _fmt_money(unrealized_pnl),
            "positionCount": position_count,
            "recentNetProfit": _fmt_money(recent_net_profit),
            "recentTotalFee": _fmt_money(recent_fee),
            "recentTradeCount": trade_count,
            "winRate": win_rate,
            "balances": balances,
            "updatedAt": updated_at,
            "error": "；".join(errors) if errors else None,
        }
        return card, history_rows, balances

    @staticmethod
    def _merge_balances(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        grouped: Dict[str, Dict[str, Decimal]] = defaultdict(
            lambda: {
                "available": Decimal("0"),
                "frozen": Decimal("0"),
                "total": Decimal("0"),
                "eqUsd": Decimal("0"),
            }
        )
        for item in items:
            ccy = str(item.get("currency") or "").upper()
            if not ccy:
                continue
            bucket = grouped[ccy]
            bucket["available"] += _safe_decimal(item.get("available"))
            bucket["frozen"] += _safe_decimal(item.get("frozen"))
            bucket["total"] += _safe_decimal(item.get("total"))
            bucket["eqUsd"] += _safe_decimal(item.get("eqUsd"))

        merged = [
            {
                "currency": ccy,
                "available": _fmt_decimal(vals["available"]),
                "frozen": _fmt_decimal(vals["frozen"]),
                "total": _fmt_decimal(vals["total"]),
                "eqUsd": _fmt_money(vals["eqUsd"]),
            }
            for ccy, vals in grouped.items()
        ]
        merged.sort(key=lambda x: _safe_decimal(x["eqUsd"]), reverse=True)
        return merged

    @staticmethod
    def _build_profit_trend(
        rows: List[Dict[str, Any]],
        period: str = "day",
    ) -> List[Dict[str, Any]]:
        buckets: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        counts: Dict[str, int] = defaultdict(int)
        for row in rows:
            close_time = row.get("closeTime")
            if not close_time:
                continue
            try:
                dt = datetime.fromisoformat(close_time).date()
            except ValueError:
                continue
            if period == "week":
                dt -= timedelta(days=dt.weekday())
            key = str(dt)
            buckets[key] += net_pnl(row)
            counts[key] += 1

        points: List[Dict[str, Any]] = []
        cumulative = Decimal("0")
        for day in sorted(buckets.keys()):
            daily_profit = buckets[day]
            cumulative += daily_profit
            points.append(
                {
                    "date": day,
                    "profit": _fmt_money(daily_profit),
                    "cumulative": _fmt_money(cumulative),
                    "tradeCount": counts[day],
                }
            )
        return points
