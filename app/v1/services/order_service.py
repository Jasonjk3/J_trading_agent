#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
订单与成交记录查询服务
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import get_exchange_accounts
from app.v1.schemas.order_schema import OrderStatus, OrderType
from app.v1.services.exchange_account_service import ExchangeAccountService
from app.v1.services.query_contracts import query_coverage, resolve_account_is_sandbox, trading_sandbox_mode
from models.inner_models.exchange_account_model import (
    BindStatus,
    ExchangeAccountModel,
    ExchangeCode,
)

DEFAULT_INST_TYPES = ("SWAP", "SPOT", "FUTURES", "MARGIN")


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    try:
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _format_decimal(val: Decimal) -> str:
    normalized = format(val.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return "0" if normalized in ("", "-0") else normalized


def _parse_iso_datetime(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            return datetime.fromisoformat(text[:-1] + "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _ms_to_iso(ts_raw: Any) -> Optional[str]:
    if ts_raw is None or str(ts_raw).strip() == "":
        return None
    try:
        ms = int(float(str(ts_raw).strip()))
        if ms > 10_000_000_000:
            dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        else:
            dt = datetime.fromtimestamp(ms, tz=timezone.utc)
        return dt.isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _symbol_matches(symbol: str, query: Optional[str]) -> bool:
    if not query:
        return True
    normalized_query = query.strip().upper().replace("-", "")
    if not normalized_query:
        return True
    return normalized_query in symbol.upper().replace("-", "")


def _in_time_range(
    iso_time: Optional[str],
    start_dt: Optional[datetime],
    end_dt: Optional[datetime],
) -> bool:
    if start_dt is None and end_dt is None:
        return True
    item_dt = _parse_iso_datetime(iso_time)
    if item_dt is None:
        return False
    if start_dt is not None and item_dt < start_dt:
        return False
    if end_dt is not None and item_dt > end_dt:
        return False
    return True


def _map_okx_order_type(ord_type: Optional[str]) -> str:
    raw = (ord_type or "").strip().lower()
    if raw == "market":
        return OrderType.MARKET.value
    return OrderType.LIMIT.value


def _map_okx_order_status(state: Optional[str]) -> str:
    raw = (state or "").strip().lower()
    mapping = {
        "live": OrderStatus.PENDING.value,
        "partially_filled": OrderStatus.PARTIAL.value,
        "filled": OrderStatus.FILLED.value,
        "canceled": OrderStatus.CANCELLED.value,
        "cancelled": OrderStatus.CANCELLED.value,
        "mmp_canceled": OrderStatus.CANCELLED.value,
    }
    return mapping.get(raw, OrderStatus.FAILED.value)


class OrderService:
    """订单与成交记录查询服务"""

    def __init__(self):
        self._exchange_account_service = ExchangeAccountService()

    async def get_orders(
        self,
        session: AsyncSession,
        user_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        exchange: Optional[str] = None,
        account_id: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 10,
    ) -> Tuple[List[Dict[str, Any]], int, Dict[str, Any]]:
        """获取当前用户的订单列表"""
        exchange_enum = self._parse_exchange(exchange)
        start_dt = _parse_iso_datetime(start_time)
        end_dt = _parse_iso_datetime(end_time)

        accounts = await get_exchange_accounts(
            session=session,
            user_id=user_id,
            exchange=exchange_enum,
            enabled=True,
            bind_status=BindStatus.SUCCESS,
        )
        if account_id:
            accounts = [acc for acc in accounts if str(acc.id) == account_id]

        if not accounts:
            return [], 0, {**query_coverage(0, []), "warnings": ["未找到已启用且已验证的账户"]}

        failed: List[str] = []
        deduped: Dict[str, Dict[str, Any]] = {}

        for account in accounts:
            try:
                orders = await self._fetch_orders_from_exchange(account)
                account_remark = account.remark or account.exchange.value.upper()
                for item in orders:
                    item.setdefault("accountId", str(account.id))
                    item.setdefault("accountRemark", account_remark)
                    item_id = item["id"]
                    existing = deduped.get(item_id)
                    if existing is None or (item.get("updatedAt") or "") >= (existing.get("updatedAt") or ""):
                        deduped[item_id] = item
            except Exception as exc:
                failed.append(str(account.id))
                logger.error("交易所订单查询失败 (account={}): {}", account.id, exc)

        filtered: List[Dict[str, Any]] = []
        for item in deduped.values():
            if not _symbol_matches(item.get("symbol", ""), symbol):
                continue
            if side and item.get("side") != side:
                continue
            if status and item.get("status") != status:
                continue
            if not _in_time_range(item.get("createdAt"), start_dt, end_dt):
                continue
            filtered.append(item)

        filtered.sort(key=lambda x: x.get("createdAt") or "", reverse=True)
        total = len(filtered)
        start_idx = (page - 1) * page_size
        paginated = filtered[start_idx : start_idx + page_size]

        summary = query_coverage(len(accounts), failed)
        return paginated, total, summary

    async def get_trades(
        self,
        session: AsyncSession,
        user_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        exchange: Optional[str] = None,
        account_id: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        page: int = 1,
        page_size: int = 10,
    ) -> Tuple[List[Dict[str, Any]], int, Dict[str, Any]]:
        """获取当前用户的成交明细列表"""
        exchange_enum = self._parse_exchange(exchange)
        start_dt = _parse_iso_datetime(start_time)
        end_dt = _parse_iso_datetime(end_time)

        accounts = await get_exchange_accounts(
            session=session,
            user_id=user_id,
            exchange=exchange_enum,
            enabled=True,
            bind_status=BindStatus.SUCCESS,
        )
        if account_id:
            accounts = [acc for acc in accounts if str(acc.id) == account_id]

        if not accounts:
            return [], 0, {**query_coverage(0, []), "warnings": ["未找到已启用且已验证的账户"]}

        failed: List[str] = []
        deduped: Dict[str, Dict[str, Any]] = {}

        for account in accounts:
            try:
                trades = await self._fetch_trades_from_exchange(account)
                account_remark = account.remark or account.exchange.value.upper()
                for item in trades:
                    item.setdefault("accountId", str(account.id))
                    item.setdefault("accountRemark", account_remark)
                    deduped[item["id"]] = item
            except Exception as exc:
                failed.append(str(account.id))
                logger.error("交易所成交查询失败 (account={}): {}", account.id, exc)

        filtered: List[Dict[str, Any]] = []
        for item in deduped.values():
            if not _symbol_matches(item.get("symbol", ""), symbol):
                continue
            if side and item.get("side") != side:
                continue
            if not _in_time_range(item.get("createdAt"), start_dt, end_dt):
                continue
            filtered.append(item)

        filtered.sort(key=lambda x: x.get("createdAt") or "", reverse=True)
        total = len(filtered)
        start_idx = (page - 1) * page_size
        paginated = filtered[start_idx : start_idx + page_size]

        summary = query_coverage(len(accounts), failed)
        return paginated, total, summary

    def _parse_exchange(self, exchange: Optional[str]) -> Optional[ExchangeCode]:
        if not exchange:
            return None
        try:
            return ExchangeCode(exchange)
        except ValueError:
            raise ValueError(f"不支持的交易所: {exchange}") from None

    def _build_okx_client(self, account: ExchangeAccountModel):
        api_key = self._exchange_account_service.decrypt(account.api_key)
        api_secret = self._exchange_account_service.decrypt(account.api_secret)
        passphrase = self._exchange_account_service.decrypt(account.passphrase) if account.passphrase else None
        if not passphrase:
            raise ValueError("OKX账户缺少Passphrase")

        from lib.okx.okx_api import ApiService

        return ApiService(
            API_KEY=api_key,
            SECRET_KEY=api_secret,
            PASSPHRASE=passphrase,
            IS_SANDBOX=resolve_account_is_sandbox(account),
        )

    async def _fetch_orders_from_exchange(
        self,
        account: ExchangeAccountModel,
    ) -> List[Dict[str, Any]]:
        if account.exchange == ExchangeCode.OKX:
            return await self._fetch_okx_orders(account)
        raise ValueError(f"不支持的交易所: {account.exchange}")

    async def _fetch_trades_from_exchange(
        self,
        account: ExchangeAccountModel,
    ) -> List[Dict[str, Any]]:
        if account.exchange == ExchangeCode.OKX:
            return await self._fetch_okx_trades(account)
        raise ValueError(f"不支持的交易所: {account.exchange}")

    async def _fetch_okx_orders(self, account: ExchangeAccountModel) -> List[Dict[str, Any]]:
        client = self._build_okx_client(account)

        tasks = [client.get_orders_pending(limit=100)]
        for inst_type in DEFAULT_INST_TYPES:
            tasks.append(client.get_orders_history(inst_type=inst_type, limit=100))
            tasks.append(client.get_orders_history_archive(inst_type=inst_type, limit=100))

        results = await asyncio.gather(*tasks, return_exceptions=True)

        raw_orders: List[Dict[str, Any]] = []
        succeeded = 0
        last_error: Optional[Exception] = None

        for res in results:
            if isinstance(res, Exception):
                last_error = res
                logger.warning("拉取 OKX 订单子查询失败 (account={}): {}", account.id, res)
                continue
            succeeded += 1
            if isinstance(res, list):
                raw_orders.extend(res)

        if succeeded == 0 and last_error is not None:
            raise last_error

        normalized: List[Dict[str, Any]] = []
        for raw in raw_orders:
            item = self._normalize_okx_order(account, raw)
            if item is not None:
                normalized.append(item)
        return normalized

    async def _fetch_okx_trades(self, account: ExchangeAccountModel) -> List[Dict[str, Any]]:
        client = self._build_okx_client(account)

        tasks = [client.get_fills(limit=100)]
        for inst_type in DEFAULT_INST_TYPES:
            tasks.append(client.get_fills_history(inst_type=inst_type, limit=100))

        results = await asyncio.gather(*tasks, return_exceptions=True)

        raw_fills: List[Dict[str, Any]] = []
        succeeded = 0
        last_error: Optional[Exception] = None

        for res in results:
            if isinstance(res, Exception):
                last_error = res
                logger.warning("拉取 OKX 成交子查询失败 (account={}): {}", account.id, res)
                continue
            succeeded += 1
            if isinstance(res, list):
                raw_fills.extend(res)

        if succeeded == 0 and last_error is not None:
            raise last_error

        normalized: List[Dict[str, Any]] = []
        for raw in raw_fills:
            item = self._normalize_okx_trade(account, raw)
            if item is not None:
                normalized.append(item)
        return normalized

    def _normalize_okx_order(
        self,
        account: ExchangeAccountModel,
        raw: Any,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        ord_id = str(raw.get("ordId") or "").strip()
        inst_id = str(raw.get("instId") or "").strip()
        if not ord_id or not inst_id:
            return None

        side = str(raw.get("side") or "buy").strip().lower()
        if side not in ("buy", "sell"):
            side = "buy"

        qty_dec = _to_decimal(raw.get("sz"))
        filled_dec = _to_decimal(raw.get("accFillSz"))
        avg_px_dec = _to_decimal(raw.get("avgPx"))
        px_dec = _to_decimal(raw.get("px"))
        display_px = avg_px_dec if avg_px_dec > 0 else px_dec

        amount_dec = Decimal("0")
        if filled_dec > 0 and display_px > 0:
            amount_dec = filled_dec * display_px
        elif qty_dec > 0 and display_px > 0:
            amount_dec = qty_dec * display_px

        fee_dec = abs(_to_decimal(raw.get("fee")))
        created_at = _ms_to_iso(raw.get("cTime")) or datetime.now(timezone.utc).isoformat()
        updated_at = _ms_to_iso(raw.get("uTime"))

        return {
            "id": f"{account.id}_{ord_id}",
            "exchange": ExchangeCode.OKX.value,
            "symbol": inst_id,
            "side": side,
            "type": _map_okx_order_type(raw.get("ordType")),
            "quantity": _format_decimal(qty_dec),
            "price": _format_decimal(display_px) if display_px > 0 else None,
            "filledQuantity": _format_decimal(filled_dec),
            "amount": _format_decimal(amount_dec) if amount_dec > 0 else None,
            "fee": _format_decimal(fee_dec) if fee_dec > 0 else "0",
            "status": _map_okx_order_status(raw.get("state")),
            "createdAt": created_at,
            "updatedAt": updated_at,
        }

    def _normalize_okx_trade(
        self,
        account: ExchangeAccountModel,
        raw: Any,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        inst_id = str(raw.get("instId") or "").strip()
        if not inst_id:
            return None

        ord_id = str(raw.get("ordId") or "").strip()
        ts_raw = raw.get("ts") or raw.get("fillTime")
        trade_id = str(raw.get("tradeId") or raw.get("billId") or "").strip()
        if not trade_id:
            trade_id = f"{ord_id or inst_id}_{ts_raw or ''}"

        side = str(raw.get("side") or "buy").strip().lower()
        if side not in ("buy", "sell"):
            side = "buy"

        qty_dec = _to_decimal(raw.get("fillSz"))
        px_dec = _to_decimal(raw.get("fillPx"))
        amount_dec = qty_dec * px_dec if qty_dec > 0 and px_dec > 0 else Decimal("0")
        fee_dec = abs(_to_decimal(raw.get("fee")))
        created_at = _ms_to_iso(ts_raw) or datetime.now(timezone.utc).isoformat()

        return {
            "id": f"{account.id}_{trade_id}",
            "orderId": ord_id,
            "exchange": ExchangeCode.OKX.value,
            "symbol": inst_id,
            "side": side,
            "quantity": _format_decimal(qty_dec),
            "price": _format_decimal(px_dec),
            "amount": _format_decimal(amount_dec),
            "fee": _format_decimal(fee_dec),
            "createdAt": created_at,
        }
