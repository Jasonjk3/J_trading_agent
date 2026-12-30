#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
手工实盘交易服务
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import get_exchange_account_by_id_and_user
from app.v1.services.exchange_account_service import ExchangeAccountService
from models.inner_models.exchange_account_model import BindStatus, ExchangeAccountModel, ExchangeCode
from lib.okx.okx_api import ApiService
from lib.okx.stock_perps import (
    OKX_COMMODITY_INST_CATEGORY,
    OKX_STOCK_INST_CATEGORY,
    POPULAR_COMMODITY_PERPS,
    POPULAR_US_STOCK_PERPS,
    get_commodity_perp_meta,
    get_stock_perp_meta,
    register_commodity_perp_bases,
    register_stock_perp_bases,
)
from lib.okx.utils import NonRetryableRequestError
from app.v1.schemas.manual_trading_schema import (
    PlaceManualOrderRequest,
    PlacePositionTpSlRequest,
)
from app.v1.services.query_contracts import resolve_account_is_sandbox


class ManualTradingService:
    """手工实盘交易服务"""

    def __init__(self):
        self._exchange_account_service = ExchangeAccountService()

    async def search_instruments(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        inst_type: str,
        keyword: Optional[str] = None,
    ) -> List[Dict]:
        account = await self._get_account(session, user_id, account_id)
        client = self._build_okx_client(account)
        instruments = await client.get_instruments(inst_type=inst_type)

        keyword_raw = (keyword or "").strip()
        keyword_upper = keyword_raw.upper()
        popular_crypto_order = {
            "BTC-USDT-SWAP": 0, "ETH-USDT-SWAP": 1, "SOL-USDT-SWAP": 2,
            "BNB-USDT-SWAP": 3, "XRP-USDT-SWAP": 4, "DOGE-USDT-SWAP": 5,
            "BTC-USDT": 0, "ETH-USDT": 1, "SOL-USDT": 2, "BNB-USDT": 3,
        }
        popular_commodity_order = {
            f"{item['base']}-USDT-SWAP": 6 + idx
            for idx, item in enumerate(POPULAR_COMMODITY_PERPS)
        }
        popular_stock_order = {
            f"{item['base']}-USDT-SWAP": 20 + idx
            for idx, item in enumerate(POPULAR_US_STOCK_PERPS)
        }

        discovered_stock_bases: List[str] = []
        discovered_commodity_bases: List[str] = []
        result = []
        for item in instruments:
            inst_id = item.get("instId", "")
            parts = inst_id.split("-")
            base_ccy = item.get("baseCcy") or item.get("ctValCcy") or (parts[0] if parts else "")
            quote_ccy = item.get("quoteCcy") or item.get("settleCcy") or (parts[1] if len(parts) > 1 else "")
            inst_cat = str(item.get("instCategory") or "")
            is_us_stock = (
                inst_cat == OKX_STOCK_INST_CATEGORY
                and inst_id.endswith("-USDT-SWAP")
            )
            is_commodity = (
                inst_cat == OKX_COMMODITY_INST_CATEGORY
                and inst_id.endswith("-USDT-SWAP")
            )
            asset_class = "crypto"
            display_name = None
            if is_us_stock and base_ccy:
                asset_class = "us_stock"
                discovered_stock_bases.append(base_ccy)
                display_name = get_stock_perp_meta(base_ccy).get("name")
            elif is_commodity and base_ccy:
                asset_class = "commodity"
                discovered_commodity_bases.append(base_ccy)
                display_name = get_commodity_perp_meta(base_ccy).get("name")

            if keyword_upper:
                matched = (
                    keyword_upper in inst_id.upper()
                    or keyword_upper in base_ccy.upper()
                    or keyword_upper in quote_ccy.upper()
                    or (display_name and keyword_upper in display_name.upper())
                    or (is_us_stock and keyword_raw in {"美股", "股票", "STOCK", "US", "us", "stock"})
                    or (is_commodity and keyword_raw in {"大宗", "商品", "贵金属", "大宗商品", "黄金", "COMMODITY", "commodity"})
                )
                if not matched:
                    continue

            result.append(
                {
                    "instId": inst_id,
                    "instType": item.get("instType", inst_type),
                    "baseCcy": base_ccy or None,
                    "quoteCcy": quote_ccy or None,
                    "settleCcy": item.get("settleCcy") or None,
                    "tickSz": item.get("tickSz") or None,
                    "lotSz": item.get("lotSz") or None,
                    "minSz": item.get("minSz") or None,
                    "state": item.get("state") or None,
                    "assetClass": asset_class,
                    "name": display_name,
                    "maxLeverage": item.get("lever") or None,
                }
            )

        if discovered_stock_bases:
            register_stock_perp_bases(discovered_stock_bases)
        if discovered_commodity_bases:
            register_commodity_perp_bases(discovered_commodity_bases)

        def _sort_key(row: Dict) -> Tuple[int, int, str]:
            inst_id = row["instId"]
            priority = popular_crypto_order.get(
                inst_id,
                popular_commodity_order.get(
                    inst_id,
                    popular_stock_order.get(inst_id, 1000),
                ),
            )
            return (0 if row["state"] == "live" else 1, priority, inst_id)

        result.sort(key=_sort_key)
        return result[:80]

    async def get_snapshot(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        inst_id: str,
    ) -> Dict:
        account = await self._get_account(session, user_id, account_id)
        client = self._build_okx_client(account)

        ticker = await client.get_ticker(inst_id)
        books = await client.get_order_books(inst_id, 5)

        open_24h = self._to_decimal(ticker.get("open24h"))
        last = self._to_decimal(ticker.get("last"))
        change_24h = Decimal("0")
        if open_24h > 0:
            change_24h = (last - open_24h) / open_24h * Decimal("100")

        return {
            "ticker": {
                "instId": ticker.get("instId", inst_id),
                "last": ticker.get("last", "0"),
                "askPx": ticker.get("askPx", "0"),
                "bidPx": ticker.get("bidPx", "0"),
                "high24h": ticker.get("high24h", "0"),
                "low24h": ticker.get("low24h", "0"),
                "change24h": str(change_24h.quantize(Decimal("0.01"))),
                "vol24h": ticker.get("vol24h") or None,
                "ts": ticker.get("ts") or None,
            },
            "bids": self._normalize_order_book_side(books.get("bids")),
            "asks": self._normalize_order_book_side(books.get("asks")),
        }

    async def get_account_overview(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        inst_type: Optional[str] = None,
        inst_id: Optional[str] = None,
    ) -> Dict:
        account = await self._get_account(session, user_id, account_id)
        client = self._build_okx_client(account)

        raw_balances = await client.get_account_balance()
        raw_positions = await client.get_account_positions(inst_type=inst_type, inst_id=inst_id)

        return {
            "balances": self._normalize_balances(raw_balances),
            "positions": self._normalize_positions(raw_positions),
        }

    async def get_pending_orders(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        inst_type: Optional[str] = None,
        inst_id: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict]:
        account = await self._get_account(session, user_id, account_id)
        client = self._build_okx_client(account)
        orders = await client.get_orders_pending(inst_type=inst_type, inst_id=inst_id, limit=min(limit, 50))

        result = []
        for item in orders:
            result.append(
                {
                    "ordId": item.get("ordId", ""),
                    "instId": item.get("instId", ""),
                    "side": item.get("side", ""),
                    "ordType": item.get("ordType", ""),
                    "px": item.get("px") or None,
                    "sz": item.get("sz", "0"),
                    "accFillSz": item.get("accFillSz", "0"),
                    "state": item.get("state", "live"),
                    "posSide": item.get("posSide") or None,
                    "cTime": item.get("cTime") or None,
                }
            )

        return result

    async def place_order(
        self,
        session: AsyncSession,
        user_id: str,
        request: PlaceManualOrderRequest,
    ) -> Dict:
        account = await self._get_account(session, user_id, request.accountId, require_writable=True)
        client = self._build_okx_client(account)

        side, pos_side, reduce_only = self._resolve_trade_action(request.tradeAction, request.instType)
        td_mode = request.tdMode or ("cash" if request.instType == "SPOT" else "cross")

        if request.ordType == "limit" and not request.px:
            raise ValueError("限价单必须提供价格")

        if request.instType == "SWAP" and request.leverage:
            try:
                await client.set_leverage(
                    inst_id=request.instId,
                    lever=request.leverage,
                    mgn_mode=td_mode,
                    pos_side=pos_side,
                )
            except NonRetryableRequestError as e:
                raise ValueError(str(e))

        tgt_ccy = request.tgtCcy
        if request.instType == "SPOT" and request.ordType == "market" and not tgt_ccy:
            tgt_ccy = "base_ccy"

        try:
            result = await client.place_order(
                inst_id=request.instId,
                td_mode=td_mode,
                side=side,
                ord_type=request.ordType,
                sz=request.sz,
                px=request.px,
                pos_side=pos_side,
                reduce_only=reduce_only,
                tgt_ccy=tgt_ccy,
            )
        except NonRetryableRequestError as e:
            raise ValueError(str(e))
        return {
            "ordId": result.get("ordId"),
            "clOrdId": result.get("clOrdId"),
            "sCode": result.get("sCode"),
            "sMsg": result.get("sMsg"),
        }

    async def cancel_order(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        inst_id: str,
        ord_id: str,
    ) -> Dict:
        account = await self._get_account(session, user_id, account_id, require_writable=True)
        client = self._build_okx_client(account)
        try:
            result = await client.cancel_order(inst_id=inst_id, ord_id=ord_id)
        except NonRetryableRequestError as e:
            raise ValueError(str(e))
        return {
            "ordId": result.get("ordId"),
            "clOrdId": result.get("clOrdId"),
            "sCode": result.get("sCode"),
            "sMsg": result.get("sMsg"),
        }

    async def place_position_tpsl(
        self,
        session: AsyncSession,
        user_id: str,
        request: PlacePositionTpSlRequest,
    ) -> Dict:
        """为当前实盘持仓一键设置 OKX 策略止盈止损（conditional / oco）。"""
        if request.tpTriggerPx is None and request.slTriggerPx is None:
            raise ValueError("止盈触发价与止损触发价至少填写一项")
        if request.ordType == "oco" and (request.tpTriggerPx is None or request.slTriggerPx is None):
            raise ValueError("双向 OCO 策略单必须同时提供止盈触发价和止损触发价")

        account = await self._get_account(session, user_id, request.accountId, require_writable=True)
        client = self._build_okx_client(account)

        td_mode = request.tdMode
        pos_side: Optional[str] = request.side
        try:
            raw_positions = await client.get_account_positions(inst_id=request.symbol)
            for item in raw_positions or []:
                if not isinstance(item, dict):
                    continue
                if self._to_decimal(item.get("pos")) == 0:
                    continue
                raw_pos_side = str(item.get("posSide") or "net")
                if raw_pos_side == "net":
                    pos_side = "net"
                    td_mode = td_mode or str(item.get("mgnMode") or "cross")
                    break
                if raw_pos_side == request.side:
                    pos_side = raw_pos_side
                    td_mode = td_mode or str(item.get("mgnMode") or "cross")
                    break
        except Exception:
            pass

        td_mode = td_mode or "cross"
        close_side = "sell" if request.side == "long" else "buy"
        sz_str = format(Decimal(str(request.sz)).normalize(), "f")
        tp_px_str = format(Decimal(str(request.tpTriggerPx)).normalize(), "f") if request.tpTriggerPx is not None else None
        sl_px_str = format(Decimal(str(request.slTriggerPx)).normalize(), "f") if request.slTriggerPx is not None else None

        try:
            result = await client.place_algo_order(
                inst_id=request.symbol,
                td_mode=td_mode,
                side=close_side,
                ord_type=request.ordType,
                sz=sz_str,
                pos_side=None if pos_side == "net" else pos_side,
                reduce_only=True,
                tp_trigger_px=tp_px_str,
                tp_trigger_px_type="mark" if tp_px_str else None,
                tp_ord_px="-1" if tp_px_str else None,
                sl_trigger_px=sl_px_str,
                sl_trigger_px_type="mark" if sl_px_str else None,
                sl_ord_px="-1" if sl_px_str else None,
            )
        except NonRetryableRequestError as e:
            raise ValueError(str(e))

        s_code = str(result.get("sCode") or "0")
        if s_code not in ("0", ""):
            raise ValueError(str(result.get("sMsg") or f"OKX 策略下单被拒绝 (sCode={s_code})"))

        algo_id = str(result.get("algoId") or "")
        order_obj = {
            "algoId": algo_id,
            "ordType": request.ordType,
            "tpTriggerPx": request.tpTriggerPx,
            "slTriggerPx": request.slTriggerPx,
            "sz": request.sz,
            "coveragePct": request.coveragePct,
            "createdAt": datetime.now().isoformat(),
        }
        mode_cn = "双向止盈止损(OCO)" if request.ordType == "oco" else "条件止盈止损"
        return {
            "algoId": algo_id,
            "order": order_obj,
            "message": f"已下发 OKX {mode_cn}策略单（{algo_id or 'OK'}）",
        }

    async def _get_account(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        require_writable: bool = False,
    ) -> ExchangeAccountModel:
        account = await get_exchange_account_by_id_and_user(session, account_id, user_id)
        if not account:
            raise ValueError("交易所账户不存在")
        if account.exchange != ExchangeCode.OKX:
            raise ValueError("当前仅支持 OKX 账户")
        if not account.enabled:
            raise ValueError("交易所账户已停用")
        if account.bind_status != BindStatus.SUCCESS:
            raise ValueError("请先校验并启用交易所账户")
        if require_writable and account.read_only:
            raise ValueError("当前账户为只读模式，无法执行交易")
        return account

    def _build_okx_client(self, account: ExchangeAccountModel) -> ApiService:
        api_key = self._exchange_account_service.decrypt(account.api_key)
        api_secret = self._exchange_account_service.decrypt(account.api_secret)
        passphrase = self._exchange_account_service.decrypt(account.passphrase) if account.passphrase else None
        if not passphrase:
            raise ValueError("OKX 账户缺少 Passphrase")
        return ApiService(
            API_KEY=api_key,
            SECRET_KEY=api_secret,
            PASSPHRASE=passphrase,
            IS_SANDBOX=resolve_account_is_sandbox(account),
        )

    def _resolve_trade_action(self, trade_action: str, inst_type: str) -> Tuple[str, Optional[str], Optional[bool]]:
        if inst_type == "SPOT":
            if trade_action not in {"buy", "sell"}:
                raise ValueError("现货仅支持买入或卖出")
            return trade_action, None, None

        mapping = {
            "open_long": ("buy", "long", False),
            "open_short": ("sell", "short", False),
            "close_long": ("sell", "long", True),
            "close_short": ("buy", "short", True),
        }
        result = mapping.get(trade_action)
        if not result:
            raise ValueError("合约仅支持开多、开空、平多、平空")
        return result

    def _normalize_order_book_side(self, rows: Optional[List[List[str]]]) -> List[Dict]:
        result = []
        for item in rows or []:
            if not item:
                continue
            result.append(
                {
                    "price": str(item[0]),
                    "size": str(item[1]) if len(item) > 1 else "0",
                }
            )
        return result

    def _normalize_balances(self, raw_balances: List[Dict]) -> List[Dict]:
        details: List[Dict] = []
        for item in raw_balances or []:
            details.extend(item.get("details") or [])

        result = []
        for item in details:
            if self._to_decimal(item.get("eq")) <= 0 and self._to_decimal(item.get("availBal")) <= 0:
                continue
            result.append(
                {
                    "ccy": item.get("ccy", ""),
                    "availBal": item.get("availBal", "0"),
                    "frozenBal": item.get("frozenBal", "0"),
                    "eq": item.get("eq", "0"),
                    "eqUsd": item.get("eqUsd", "0"),
                }
            )

        result.sort(key=lambda row: self._to_decimal(row.get("eqUsd")), reverse=True)
        return result[:8]

    def _normalize_positions(self, raw_positions: List[Dict]) -> List[Dict]:
        result = []
        for item in raw_positions or []:
            pos = item.get("pos", "0")
            if self._to_decimal(pos) == 0:
                continue
            result.append(
                {
                    "instId": item.get("instId", ""),
                    "instType": item.get("instType") or None,
                    "posSide": item.get("posSide", "net"),
                    "pos": pos,
                    "availPos": item.get("availPos") or None,
                    "avgPx": item.get("avgPx") or None,
                    "markPx": item.get("markPx") or None,
                    "upl": item.get("upl") or None,
                    "lever": item.get("lever") or None,
                    "mgnMode": item.get("mgnMode") or None,
                }
            )
        return result[:10]

    def _to_decimal(self, value: Optional[str]) -> Decimal:
        if value in (None, ""):
            return Decimal("0")
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return Decimal("0")
