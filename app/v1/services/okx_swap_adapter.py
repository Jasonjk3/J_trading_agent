#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OKX USDT 永续合约（SWAP）执行适配器。

核心安全约定：
1. 交易所凭据必须经过 ExchangeAccountService 解密，严禁向 OKX 传递密文。
2. 内部统一单位：所有持仓数量、挂单剩余数量与下单输入数量均为 Base Asset（如 BTC / ETH / SOL 币数），
   仅在 OKX API 边界依据 /public/instruments 的 ctVal / ctMult / lotSz / minSz / tickSz 完成张数与价格换算。
3. 同时兼容 OKX long_short_mode（双向持仓）与 net_mode（单向持仓，含空头 pos < 0）。
4. 写操作使用确定性 clOrdId 并在传输超时后执行查单对账，严禁盲目重发。
5. 行情与账户读取 fail-closed：API 异常直接抛出，绝不返回空字典导致上层误判空仓。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from backtest.backtest_engine import KlineData
from lib.okx.okx_api import ApiService
from lib.okx.okx_base import OkxTransportError
from models.inner_models.exchange_account_model import ExchangeAccountModel, ExchangeCode


_OKX_BAR_MAP = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "12h": "12H",
    "1d": "1D",
    "1w": "1W",
}

_COMMON_QUOTES = ("USDT", "USDC", "USD")


def _dec(value: Any, default: str = "0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def format_decimal(value: Decimal) -> str:
    """将 Decimal 格式化为不带科学计数法、无尾随零的字符串。"""
    normalized = format(value, "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return "0" if normalized in {"", "-0"} else normalized


def to_okx_swap_inst_id(symbol: str) -> str:
    """规范化策略标的为 OKX SWAP instId（如 BTCUSDT -> BTC-USDT-SWAP）。"""
    raw = str(symbol or "").upper().strip()
    if not raw:
        raise ValueError("交易对不能为空")
    if raw.endswith("-SWAP"):
        return raw
    if "-" in raw:
        parts = [p for p in raw.split("-") if p]
        if len(parts) >= 2:
            return f"{parts[0]}-{parts[1]}-SWAP"
        return f"{raw}-USDT-SWAP"
    for quote in _COMMON_QUOTES:
        if raw.endswith(quote) and len(raw) > len(quote):
            base = raw[: -len(quote)]
            return f"{base}-{quote}-SWAP"
    return f"{raw}-USDT-SWAP"


def to_canonical_symbol(inst_id: str) -> str:
    """将 OKX instId 还原为策略内标准标的（如 BTC-USDT-SWAP -> BTCUSDT）。"""
    raw = str(inst_id or "").upper().strip()
    if raw.endswith("-SWAP"):
        raw = raw[:-5]
    return raw.replace("-", "")


def deterministic_cl_ord_id(client_intent_id: str, prefix: str = "ag") -> str:
    """生成符合 OKX 长度(1-32)与字符集([A-Za-z0-9])要求的确定性 clOrdId。"""
    clean_prefix = "".join(ch for ch in prefix if ch.isalnum())[:4] or "ag"
    digest = hashlib.sha256(str(client_intent_id).encode("utf-8")).hexdigest()
    return f"{clean_prefix}{digest[: 32 - len(clean_prefix)]}"


@dataclass(frozen=True)
class SwapInstrumentSpec:
    inst_id: str
    base_ccy: str
    quote_ccy: str
    ct_val: Decimal
    ct_mult: Decimal
    lot_sz: Decimal
    min_sz: Decimal
    tick_sz: Decimal
    max_lmt_sz: Optional[Decimal] = None
    max_mkt_sz: Optional[Decimal] = None
    max_lever: Optional[Decimal] = None

    @property
    def contract_base_size(self) -> Decimal:
        """每张合约对应的 Base Asset 数量（线性 USDT-SWAP 为 ctVal * ctMult）。"""
        size = self.ct_val * self.ct_mult
        if size <= 0:
            raise ValueError(f"合约 {self.inst_id} ctVal/ctMult 无效: {self.ct_val} * {self.ct_mult}")
        return size

    def base_qty_to_contracts(self, base_qty: Decimal) -> Decimal:
        """将 Base Asset 数量向下取整为符合 lotSz 的合约张数。"""
        if base_qty <= 0:
            return Decimal("0")
        raw_contracts = base_qty / self.contract_base_size
        step = self.lot_sz if self.lot_sz > 0 else Decimal("1")
        steps = (raw_contracts / step).to_integral_value(rounding=ROUND_DOWN)
        return steps * step

    def contracts_to_base_qty(self, contracts: Decimal) -> Decimal:
        """将合约张数还原为 Base Asset 数量。"""
        return abs(contracts) * self.contract_base_size

    def quantize_price(self, price: Decimal, rounding: str = ROUND_HALF_UP) -> Decimal:
        """按 tickSz 规整委托/触发价格。"""
        if price <= 0:
            raise ValueError(f"价格必须为正数: {price}")
        tick = self.tick_sz if self.tick_sz > 0 else Decimal("0.01")
        steps = (price / tick).to_integral_value(rounding=rounding)
        quantized = steps * tick
        if quantized <= 0:
            quantized = tick
        return quantized


@dataclass
class NormalizedSwapPosition:
    symbol: str
    inst_id: str
    side: str  # "long" | "short"
    pos_side_raw: str  # "long" | "short" | "net"
    contracts: Decimal  # abs contracts
    quantity: Decimal  # positive base asset quantity
    entry_price: Decimal
    mark_price: Decimal
    unrealized_pnl: Decimal
    unrealized_pnl_ratio: Decimal
    margin_used: Decimal
    leverage: Decimal
    liquidation_price: Optional[Decimal]
    mgn_mode: str
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_snapshot_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "instId": self.inst_id,
            "side": self.side,
            "posSide": self.side,
            "posSideRaw": self.pos_side_raw,
            "contracts": format_decimal(self.contracts),
            "pos": format_decimal(self.quantity),  # 兼容旧读法，值为 Base Asset 数量
            "quantity": format_decimal(self.quantity),
            "avgPx": format_decimal(self.entry_price),
            "markPx": format_decimal(self.mark_price),
            "upl": format_decimal(self.unrealized_pnl),
            "uplRatio": format_decimal(self.unrealized_pnl_ratio),
            "margin": format_decimal(self.margin_used),
            "lever": format_decimal(self.leverage),
            "liqPx": format_decimal(self.liquidation_price) if self.liquidation_price else "",
            "mgnMode": self.mgn_mode,
        }


@dataclass
class NormalizedSwapOrder:
    order_id: str
    client_intent_id: Optional[str]
    cl_ord_id: Optional[str]
    symbol: str
    inst_id: str
    side: str  # "buy" | "sell"
    position_side: str  # "long" | "short"
    order_type: str
    limit_price: Optional[Decimal]
    contracts: Decimal
    filled_contracts: Decimal
    remaining_quantity: Decimal  # base asset
    filled_quantity: Decimal  # base asset
    created_at: Optional[str]
    status: str
    reduce_only: bool
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "client_intent_id": self.client_intent_id,
            "cl_ord_id": self.cl_ord_id,
            "symbol": self.symbol,
            "exchange_symbol": self.inst_id,
            "side": self.side,
            "position_side": self.position_side,
            "order_type": self.order_type,
            "limit_price": format_decimal(self.limit_price) if self.limit_price else None,
            "contracts": format_decimal(self.contracts),
            "remaining_quantity": format_decimal(self.remaining_quantity),
            "filled_quantity": format_decimal(self.filled_quantity),
            "created_at": self.created_at,
            "expires_at": None,
            "status": self.status,
            "reduce_only": self.reduce_only,
        }


@dataclass
class SwapOrderExecutionResult:
    status: str  # "submitted" | "filled" | "partially_filled" | "unknown_pending" | "rejected"
    symbol: str
    inst_id: str
    order_id: Optional[str]
    cl_ord_id: Optional[str]
    contracts: Decimal
    base_quantity: Decimal
    avg_price: Optional[Decimal] = None
    reconciled: bool = False
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "symbol": self.symbol,
            "instId": self.inst_id,
            "ordId": self.order_id,
            "order_id": self.order_id,
            "clOrdId": self.cl_ord_id,
            "contracts": format_decimal(self.contracts),
            "baseQuantity": format_decimal(self.base_quantity),
            "avgPx": format_decimal(self.avg_price) if self.avg_price else None,
            "reconciled": self.reconciled,
            "error": self.error,
            "raw": self.raw,
        }


@dataclass
class ProtectiveOrderResult:
    algo_id: Optional[str]
    algo_cl_ord_id: Optional[str]
    ord_type: str  # "oco" | "conditional"
    symbol: str
    inst_id: str
    position_side: str
    contracts: Decimal
    stop_loss_price: Decimal
    take_profit_price: Optional[Decimal]
    cancelled_old_algo_ids: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "algoId": self.algo_id,
            "algoClOrdId": self.algo_cl_ord_id,
            "ordType": self.ord_type,
            "symbol": self.symbol,
            "instId": self.inst_id,
            "positionSide": self.position_side,
            "contracts": format_decimal(self.contracts),
            "stopLossPrice": format_decimal(self.stop_loss_price),
            "takeProfitPrice": format_decimal(self.take_profit_price) if self.take_profit_price else None,
            "cancelledOldAlgoIds": self.cancelled_old_algo_ids,
        }


# 进程级共享合约规格缓存（按 is_sandbox 隔离，1h TTL）与账户持仓模式缓存（30m TTL）
# 避免前端/调度器每次创建短期 OkxSwapAdapter 都向 OKX 重拉 300+ 个合约配置
_SHARED_SPECS_CACHE: Dict[bool, Tuple[float, Dict[str, SwapInstrumentSpec]]] = {}
_SHARED_POS_MODE_CACHE: Dict[Tuple[str, bool], Tuple[float, str]] = {}
_SHARED_SPEC_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[bool, asyncio.Lock]]" = weakref.WeakKeyDictionary()


def _get_spec_refresh_lock(is_sandbox: bool) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _SHARED_SPEC_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _SHARED_SPEC_LOCKS[loop] = locks
    lock = locks.get(is_sandbox)
    if lock is None:
        lock = asyncio.Lock()
        locks[is_sandbox] = lock
    return lock


class OkxSwapAdapter:
    """OKX USDT 永续合约实盘/模拟盘统一执行适配器。"""

    SPEC_CACHE_TTL_SECONDS = 3600
    POS_MODE_CACHE_TTL_SECONDS = 1800

    def __init__(
        self,
        *,
        api_key: str,
        secret_key: str,
        passphrase: str,
        is_sandbox: bool = True,
        proxy: Optional[str] = None,
        api: Optional[ApiService] = None,
    ) -> None:
        self.is_sandbox = bool(is_sandbox)
        self.proxy = proxy or os.getenv("OKX_PROXY") or None
        self._use_shared_cache = api is None
        self._account_cache_key = (
            hashlib.sha256(f"{api_key}:{self.is_sandbox}".encode("utf-8")).hexdigest()[:16]
            if api_key
            else ""
        )
        self.api: ApiService = api or ApiService(
            API_KEY=api_key,
            SECRET_KEY=secret_key,
            PASSPHRASE=passphrase,
            IS_SANDBOX=self.is_sandbox,
            proxy=self.proxy,
        )
        self._instrument_specs: Dict[str, SwapInstrumentSpec] = {}
        self._specs_loaded_at: float = 0.0
        self._position_mode: Optional[str] = None  # "long_short_mode" | "net_mode"
        self._leverage_cache: Dict[Tuple[str, str, Optional[str]], str] = {}

    @classmethod
    def from_exchange_account(
        cls,
        exchange_account: ExchangeAccountModel,
        *,
        is_sandbox: bool = True,
        proxy: Optional[str] = None,
        allow_read_only: bool = False,
    ) -> "OkxSwapAdapter":
        if exchange_account.exchange != ExchangeCode.OKX:
            raise ValueError(f"暂不支持交易所: {exchange_account.exchange}")
        if not allow_read_only and exchange_account.read_only:
            raise ValueError("该账户为只读模式，无法执行交易")

        from app.v1.services.exchange_account_service import ExchangeAccountService

        encryptor = ExchangeAccountService()
        api_key = encryptor.decrypt(exchange_account.api_key or "")
        api_secret = encryptor.decrypt(exchange_account.api_secret or "")
        passphrase = encryptor.decrypt(exchange_account.passphrase or "")
        if not all([api_key, api_secret, passphrase]):
            raise ValueError("交易所账户 API 密钥配置不完整")

        return cls(
            api_key=api_key,
            secret_key=api_secret,
            passphrase=passphrase,
            is_sandbox=is_sandbox,
            proxy=proxy,
        )

    # ==================== 合约规格与账户配置 ====================

    async def refresh_instrument_specs(self, force: bool = False) -> None:
        now = time.monotonic()
        if (
            not force
            and self._instrument_specs
            and (now - self._specs_loaded_at) < self.SPEC_CACHE_TTL_SECONDS
        ):
            return

        if self._use_shared_cache and not force:
            shared = _SHARED_SPECS_CACHE.get(self.is_sandbox)
            if shared and (now - shared[0]) < self.SPEC_CACHE_TTL_SECONDS and shared[1]:
                self._instrument_specs = shared[1]
                self._specs_loaded_at = shared[0]
                return

        async def _load_specs() -> None:
            now_inner = time.monotonic()
            if self._use_shared_cache and not force:
                shared_inner = _SHARED_SPECS_CACHE.get(self.is_sandbox)
                if shared_inner and (now_inner - shared_inner[0]) < self.SPEC_CACHE_TTL_SECONDS and shared_inner[1]:
                    self._instrument_specs = shared_inner[1]
                    self._specs_loaded_at = shared_inner[0]
                    return

            rows = await self.api.get_instruments(inst_type="SWAP")
            specs: Dict[str, SwapInstrumentSpec] = {}
            for row in rows or []:
                inst_id = str(row.get("instId") or "").upper()
                if not inst_id:
                    continue
                ct_val = _dec(row.get("ctVal"), "0")
                ct_mult = _dec(row.get("ctMult"), "1")
                lot_sz = _dec(row.get("lotSz"), "1")
                min_sz = _dec(row.get("minSz"), "1")
                tick_sz = _dec(row.get("tickSz"), "0.01")
                if ct_val <= 0 or lot_sz <= 0 or tick_sz <= 0:
                    continue
                parts = inst_id.split("-")
                base_ccy = str(row.get("ctValCcy") or (parts[0] if parts else "")).upper()
                quote_ccy = str(row.get("settleCcy") or (parts[1] if len(parts) > 1 else "USDT")).upper()
                max_lmt = _dec(row.get("maxLmtSz"), "0")
                max_mkt = _dec(row.get("maxMktSz"), "0")
                max_lever = _dec(row.get("lever"), "0")
                specs[inst_id] = SwapInstrumentSpec(
                    inst_id=inst_id,
                    base_ccy=base_ccy,
                    quote_ccy=quote_ccy,
                    ct_val=ct_val,
                    ct_mult=ct_mult if ct_mult > 0 else Decimal("1"),
                    lot_sz=lot_sz,
                    min_sz=min_sz if min_sz > 0 else lot_sz,
                    tick_sz=tick_sz,
                    max_lmt_sz=max_lmt if max_lmt > 0 else None,
                    max_mkt_sz=max_mkt if max_mkt > 0 else None,
                    max_lever=max_lever if max_lever > 0 else None,
                )
            if not specs:
                raise RuntimeError("未能从 OKX 获取到有效的 SWAP 合约规格")
            loaded_ts = time.monotonic()
            self._instrument_specs = specs
            self._specs_loaded_at = loaded_ts
            if self._use_shared_cache:
                _SHARED_SPECS_CACHE[self.is_sandbox] = (loaded_ts, specs)

        if self._use_shared_cache:
            async with _get_spec_refresh_lock(self.is_sandbox):
                await _load_specs()
        else:
            await _load_specs()

    async def get_instrument_spec(self, symbol: str) -> SwapInstrumentSpec:
        inst_id = to_okx_swap_inst_id(symbol)
        if inst_id not in self._instrument_specs:
            await self.refresh_instrument_specs()
        spec = self._instrument_specs.get(inst_id)
        if spec is None:
            await self.refresh_instrument_specs(force=True)
            spec = self._instrument_specs.get(inst_id)
        if spec is None:
            raise ValueError(f"OKX 不存在或未上线该永续合约: {inst_id}")
        return spec

    async def get_position_mode(self, force: bool = False) -> str:
        """返回 OKX 账户持仓模式: long_short_mode | net_mode。"""
        if self._position_mode and not force:
            return self._position_mode
        if self._use_shared_cache and self._account_cache_key and not force:
            cached = _SHARED_POS_MODE_CACHE.get((self._account_cache_key, self.is_sandbox))
            if cached and (time.monotonic() - cached[0]) < self.POS_MODE_CACHE_TTL_SECONDS:
                self._position_mode = cached[1]
                return cached[1]
        cfg = await self.api.get_account_config()
        pos_mode = str((cfg or {}).get("posMode") or "long_short_mode").strip().lower()
        if pos_mode not in {"long_short_mode", "net_mode"}:
            pos_mode = "long_short_mode"
        self._position_mode = pos_mode
        if self._use_shared_cache and self._account_cache_key:
            _SHARED_POS_MODE_CACHE[(self._account_cache_key, self.is_sandbox)] = (time.monotonic(), pos_mode)
        logger.info(f"[OkxSwapAdapter] 检测到 OKX 持仓模式: {pos_mode} (sandbox={self.is_sandbox})")
        return pos_mode

    # ==================== 账户余额、持仓与挂单读取（Fail-Closed） ====================

    async def get_account_balance_summary(self) -> Tuple[Decimal, Decimal, List[Dict[str, Any]]]:
        """解析 OKX /account/balance，返回 (usdt_equity, available_usdt, details)。

        注意：本适配器仅交易 USDT 本位永续合约（*-USDT-SWAP），因此当返回明细中包含
        USDT 币种时，必须以 USDT 币种自身权益（detail.eq / eqUsd）作为合约账户权益，
        不能混入账户内现货 BTC/ETH/OKB 等非 USDT 资产折算的顶层 totalEq，否则会导致
        盈利进度、回撤与单笔风险预算全部失真（尤其在 OKX 模拟盘或持有现货的账号中）。
        """
        data_list = await self.api.get_account_balance()
        if not data_list:
            raise RuntimeError("OKX /account/balance 返回空数据")

        fallback_total_equity = Decimal("0")
        usdt_equity = Decimal("0")
        available_usdt = Decimal("0")
        details_all: List[Dict[str, Any]] = []
        usdt_found = False

        for account_row in data_list:
            if not isinstance(account_row, dict):
                continue
            row_total_eq = _dec(account_row.get("totalEq"), "0")
            if row_total_eq > 0:
                fallback_total_equity += row_total_eq
            details = account_row.get("details")
            if isinstance(details, list) and details:
                for detail in details:
                    if not isinstance(detail, dict):
                        continue
                    details_all.append(detail)
                    ccy = str(detail.get("ccy") or "").upper()
                    if ccy == "USDT":
                        usdt_found = True
                        # 优先取 availBal，若为空则回退 availEq / cashBal
                        avail = _dec(
                            detail.get("availBal")
                            or detail.get("availEq")
                            or detail.get("cashBal"),
                            "0",
                        )
                        available_usdt += avail
                        # 优先取 USDT 计价权益 eq（含未实现盈亏），其次 eqUsd / cashBal
                        usdt_eq = _dec(
                            detail.get("eq")
                            or detail.get("eqUsd")
                            or detail.get("cashBal"),
                            "0",
                        )
                        usdt_equity += usdt_eq
            else:
                # 兼容极简/单层 mock 结构
                if fallback_total_equity <= 0:
                    fallback_total_equity += _dec(account_row.get("eqUsd") or account_row.get("eq"), "0")
                available_usdt += _dec(account_row.get("availBal") or account_row.get("availEq"), "0")

        if usdt_found:
            total_equity = usdt_equity
        else:
            total_equity = fallback_total_equity
            if details_all and available_usdt <= 0:
                # 跨币种保证金账户若无 USDT 币种明细，用顶层 availEq 兜底
                for account_row in data_list:
                    if isinstance(account_row, dict):
                        available_usdt += _dec(account_row.get("availEq"), "0")

        return total_equity, available_usdt, details_all

    async def get_swap_positions(
        self,
        symbols: Optional[List[str]] = None,
    ) -> List[NormalizedSwapPosition]:
        """获取 SWAP 持仓并统一转换为 Base Asset 数量，兼容双向与单向持仓。"""
        symbol_by_inst: Dict[str, str] = {}
        allowed_insts: Optional[set[str]] = None
        if symbols:
            allowed_insts = set()
            for sym in symbols:
                inst = to_okx_swap_inst_id(sym)
                allowed_insts.add(inst)
                symbol_by_inst[inst] = str(sym).upper()

        raw_positions = await self.api.get_account_positions(inst_type="SWAP")
        positions: List[NormalizedSwapPosition] = []

        for row in raw_positions or []:
            if not isinstance(row, dict):
                continue
            inst_id = str(row.get("instId") or "").upper()
            if not inst_id or (allowed_insts is not None and inst_id not in allowed_insts):
                continue
            raw_pos = _dec(row.get("pos"), "0")
            if raw_pos == 0:
                continue

            pos_side_raw = str(row.get("posSide") or "net").strip().lower()
            if pos_side_raw == "long":
                side = "long"
            elif pos_side_raw == "short":
                side = "short"
            else:
                # net_mode：pos > 0 为多头，pos < 0 为空头
                side = "long" if raw_pos > 0 else "short"

            spec = await self.get_instrument_spec(inst_id)
            contracts = abs(raw_pos)
            base_qty = spec.contracts_to_base_qty(contracts)
            entry_price = _dec(row.get("avgPx"), "0")
            mark_price = _dec(row.get("markPx") or row.get("last") or row.get("avgPx"), "0")
            margin_used = _dec(row.get("margin") or row.get("imr"), "0")
            leverage = max(Decimal("1"), _dec(row.get("lever"), "1"))
            liq_raw = _dec(row.get("liqPx"), "0")

            positions.append(
                NormalizedSwapPosition(
                    symbol=symbol_by_inst.get(inst_id) or to_canonical_symbol(inst_id),
                    inst_id=inst_id,
                    side=side,
                    pos_side_raw=pos_side_raw,
                    contracts=contracts,
                    quantity=base_qty,
                    entry_price=entry_price,
                    mark_price=mark_price,
                    unrealized_pnl=_dec(row.get("upl"), "0"),
                    unrealized_pnl_ratio=_dec(row.get("uplRatio"), "0"),
                    margin_used=margin_used,
                    leverage=leverage,
                    liquidation_price=liq_raw if liq_raw > 0 else None,
                    mgn_mode=str(row.get("mgnMode") or "isolated").lower(),
                    raw=row,
                )
            )
        return positions

    async def get_pending_orders(
        self,
        symbols: Optional[List[str]] = None,
    ) -> List[NormalizedSwapOrder]:
        """获取当前 SWAP 活动挂单并换算为 Base Asset 数量。"""
        symbol_by_inst: Dict[str, str] = {}
        allowed_insts: Optional[set[str]] = None
        if symbols:
            allowed_insts = set()
            for sym in symbols:
                inst = to_okx_swap_inst_id(sym)
                allowed_insts.add(inst)
                symbol_by_inst[inst] = str(sym).upper()

        raw_orders = await self.api.get_orders_pending(inst_type="SWAP")
        orders: List[NormalizedSwapOrder] = []
        for row in raw_orders or []:
            if not isinstance(row, dict):
                continue
            inst_id = str(row.get("instId") or "").upper()
            if not inst_id or (allowed_insts is not None and inst_id not in allowed_insts):
                continue
            spec = await self.get_instrument_spec(inst_id)
            contracts = _dec(row.get("sz"), "0")
            filled_contracts = _dec(row.get("accFillSz"), "0")
            remaining_contracts = max(Decimal("0"), contracts - filled_contracts)

            side = str(row.get("side") or "").lower()
            pos_side = str(row.get("posSide") or "").lower()
            if pos_side not in {"long", "short"}:
                pos_side = "long" if side == "buy" else "short"

            px_dec = _dec(row.get("px"), "0")
            ctime_iso = self._ms_to_iso(row.get("cTime"))
            reduce_only = str(row.get("reduceOnly") or "false").lower() == "true"

            orders.append(
                NormalizedSwapOrder(
                    order_id=str(row.get("ordId") or ""),
                    client_intent_id=None,
                    cl_ord_id=row.get("clOrdId") or None,
                    symbol=symbol_by_inst.get(inst_id) or to_canonical_symbol(inst_id),
                    inst_id=inst_id,
                    side=side,
                    position_side=pos_side,
                    order_type=str(row.get("ordType") or "limit").lower(),
                    limit_price=px_dec if px_dec > 0 else None,
                    contracts=contracts,
                    filled_contracts=filled_contracts,
                    remaining_quantity=spec.contracts_to_base_qty(remaining_contracts),
                    filled_quantity=spec.contracts_to_base_qty(filled_contracts),
                    created_at=ctime_iso,
                    status=str(row.get("state") or "live").lower(),
                    reduce_only=reduce_only,
                    raw=row,
                )
            )
        return orders

    async def get_pending_algo_orders(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        """并发获取 SWAP 未触发的 oco / conditional 止盈止损策略委托。"""
        inst_id = to_okx_swap_inst_id(symbol) if symbol else None

        async def _fetch_one(ord_type: str) -> List[Dict[str, Any]]:
            try:
                rows = await self.api.get_algo_orders_pending(
                    inst_type="SWAP",
                    inst_id=inst_id,
                    ord_type=ord_type,
                )
                return list(rows or [])
            except Exception as exc:
                detail = str(exc).strip() or repr(exc)
                logger.warning(f"[OkxSwapAdapter] 查询 {ord_type} 策略单失败({inst_id}): {detail}")
                return []

        oco_rows, cond_rows = await asyncio.gather(
            _fetch_one("oco"),
            _fetch_one("conditional"),
        )
        return [*oco_rows, *cond_rows]

    async def get_orders_history(self, symbol: str, limit: int = 20) -> List[Dict[str, Any]]:
        inst_id = to_okx_swap_inst_id(symbol)
        return await self.api.get_orders_history(
            inst_type="SWAP", inst_id=inst_id, limit=limit
        )

    async def get_positions_history(
        self,
        symbol: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """获取 SWAP 历史已平仓位列表（默认返回最新 50 条，最多 100 条）。"""
        inst_id = to_okx_swap_inst_id(symbol) if symbol else None
        capped = max(1, min(100, int(limit or 50)))
        return await self.api.get_positions_history(
            inst_type="SWAP",
            inst_id=inst_id,
            limit=capped,
        )

    # ==================== 行情与已收盘 K 线 ====================

    async def get_ticker_price(self, symbol: str) -> Decimal:
        inst_id = to_okx_swap_inst_id(symbol)
        ticker = await self.api.get_ticker(inst_id)
        price = _dec((ticker or {}).get("last") or (ticker or {}).get("markPx"), "0")
        if price <= 0:
            raise RuntimeError(f"无法获取 {inst_id} 有效最新价格")
        return price

    async def get_closed_klines(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 120,
    ) -> List[KlineData]:
        """拉取已收盘 K 线（严格过滤 confirm == '0' 的未收盘当前柱），按时间升序返回。"""
        inst_id = to_okx_swap_inst_id(symbol)
        tf_norm = str(timeframe or "15m").strip().lower()
        okx_bar = _OKX_BAR_MAP.get(tf_norm, "15m")
        fetch_limit = min(300, max(10, int(limit) + 2))
        rows = await self.api.get_candlesticks(inst_id=inst_id, bar=okx_bar, limit=fetch_limit)
        bars: List[KlineData] = []
        for row in rows or []:
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            # OKX row: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
            if len(row) >= 9 and str(row[8]) == "0":
                # 跳过尚未收盘的当前 K 线，防止指标与形态漂移
                continue
            ts_ms = int(row[0])
            ts = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
            vol = _dec(row[6] if len(row) > 6 and row[6] not in (None, "") else row[5], "0")
            bars.append(
                KlineData(
                    timestamp=ts,
                    open=_dec(row[1], "0"),
                    high=_dec(row[2], "0"),
                    low=_dec(row[3], "0"),
                    close=_dec(row[4], "0"),
                    volume=vol,
                )
            )
        bars.sort(key=lambda item: item.timestamp)
        return bars[-limit:]

    # ==================== 杠杆、下单、撤单与止损单 ====================

    async def ensure_leverage(
        self,
        symbol: str,
        leverage: Decimal,
        margin_mode: str = "isolated",
        position_side: Optional[str] = None,
    ) -> bool:
        """确保目标合约杠杆与期望一致；返回本次是否实际向交易所发起了杠杆变更。"""
        inst_id = to_okx_swap_inst_id(symbol)
        mgn_mode = "cross" if str(margin_mode).lower() == "cross" else "isolated"
        pos_mode = await self.get_position_mode()
        effective_leverage = max(Decimal("1"), leverage)
        spec = self._instrument_specs.get(inst_id)
        if spec is None:
            try:
                spec = await self.get_instrument_spec(inst_id)
            except Exception:
                spec = None
        if spec and spec.max_lever and effective_leverage > spec.max_lever:
            logger.warning(
                f"[OkxSwapAdapter] {inst_id} 请求杠杆 {format_decimal(effective_leverage)}x 超过合约上限 "
                f"{format_decimal(spec.max_lever)}x，自动下调至上限"
            )
            effective_leverage = spec.max_lever
        lever_str = format_decimal(effective_leverage.to_integral_value(rounding=ROUND_DOWN))
        pos_side_param: Optional[str] = None
        if mgn_mode == "isolated" and pos_mode == "long_short_mode" and position_side in {"long", "short"}:
            pos_side_param = position_side

        cache_key = (inst_id, mgn_mode, pos_side_param)
        if self._leverage_cache.get(cache_key) == lever_str:
            return False

        await self.api.set_leverage(
            inst_id=inst_id,
            lever=lever_str,
            mgn_mode=mgn_mode,
            pos_side=pos_side_param,
        )
        self._leverage_cache[cache_key] = lever_str
        return True

    async def place_swap_order(
        self,
        *,
        action: str,
        symbol: str,
        base_quantity: Decimal,
        order_type: str = "market",
        limit_price: Optional[Decimal] = None,
        leverage: Decimal = Decimal("1"),
        margin_mode: str = "isolated",
        client_intent_id: Optional[str] = None,
        exact_contracts: Optional[Decimal] = None,
        stop_loss_price: Optional[Decimal] = None,
        take_profit_price: Optional[Decimal] = None,
    ) -> SwapOrderExecutionResult:
        """执行 OKX USDT-SWAP 下单，自动换算张数/价格步进并在超时后执行查单对账。"""
        inst_id = to_okx_swap_inst_id(symbol)
        canonical_symbol = str(symbol).upper()
        spec = await self.get_instrument_spec(inst_id)
        pos_mode = await self.get_position_mode()
        mgn_mode = "cross" if str(margin_mode).lower() == "cross" else "isolated"
        ord_type = str(order_type or "market").lower()
        if ord_type not in {"market", "limit", "post_only"}:
            raise ValueError(f"不支持的订单类型: {ord_type}")
        is_limit_order = ord_type in {"limit", "post_only"}

        effect, _, target_pos_side = action.lower().partition("_")
        if effect not in {"open", "add", "reduce", "close"} or target_pos_side not in {"long", "short"}:
            raise ValueError(f"不支持的合约动作: {action}")

        is_exit = effect in {"reduce", "close"}
        if action.lower() in {"open_long", "add_long", "reduce_short", "close_short"}:
            side = "buy"
        else:
            side = "sell"

        if exact_contracts is not None and exact_contracts > 0:
            contracts = exact_contracts
        else:
            contracts = spec.base_qty_to_contracts(base_quantity)

        if contracts < spec.min_sz:
            raise ValueError(
                f"{inst_id} 换算合约张数 {format_decimal(contracts)} 小于 OKX 最小下单量 "
                f"{format_decimal(spec.min_sz)}（base_qty={format_decimal(base_quantity)}, "
                f"ctVal={format_decimal(spec.contract_base_size)}）"
            )

        max_sz = spec.max_lmt_sz if is_limit_order else spec.max_mkt_sz
        if max_sz is not None and contracts > max_sz:
            raise ValueError(
                f"{inst_id} 合约张数 {format_decimal(contracts)} 超过单笔上限 {format_decimal(max_sz)}"
            )

        px_str: Optional[str] = None
        if is_limit_order:
            if limit_price is None or limit_price <= 0:
                raise ValueError("限价单必须提供有效 limit_price")
            rounding = ROUND_DOWN if side == "buy" else ROUND_UP
            px_str = format_decimal(spec.quantize_price(limit_price, rounding=rounding))

        if not is_exit:
            await self.ensure_leverage(
                symbol=inst_id,
                leverage=leverage,
                margin_mode=mgn_mode,
                position_side=target_pos_side,
            )

        # OKX v5 持仓模式差异：
        # - long_short_mode 必须传 posSide="long"|"short"，禁止传 reduceOnly（会报 51000）
        # - net_mode 传 posSide="net"（或不传），减平仓传 reduceOnly=True
        pos_side_arg: Optional[str] = target_pos_side if pos_mode == "long_short_mode" else "net"
        reduce_only_arg: Optional[bool] = True if (pos_mode == "net_mode" and is_exit) else None
        cl_ord_id = deterministic_cl_ord_id(client_intent_id) if client_intent_id else None
        sz_str = format_decimal(contracts)
        effective_base_qty = spec.contracts_to_base_qty(contracts)

        attach_algo_ords: Optional[List[Dict[str, Any]]] = None
        if not is_exit and (
            (stop_loss_price is not None and stop_loss_price > 0)
            or (take_profit_price is not None and take_profit_price > 0)
        ):
            algo_entry: Dict[str, Any] = {}
            if stop_loss_price is not None and stop_loss_price > 0:
                sl_q = spec.quantize_price(
                    stop_loss_price,
                    rounding=ROUND_DOWN if target_pos_side == "long" else ROUND_UP,
                )
                algo_entry["slTriggerPx"] = format_decimal(sl_q)
                algo_entry["slTriggerPxType"] = "mark"
                algo_entry["slOrdPx"] = "-1"
            if take_profit_price is not None and take_profit_price > 0:
                tp_q = spec.quantize_price(
                    take_profit_price,
                    rounding=ROUND_UP if target_pos_side == "long" else ROUND_DOWN,
                )
                algo_entry["tpTriggerPx"] = format_decimal(tp_q)
                algo_entry["tpTriggerPxType"] = "mark"
                algo_entry["tpOrdPx"] = "-1"
            if algo_entry:
                attach_algo_ords = [algo_entry]

        place_kwargs: Dict[str, Any] = {
            "inst_id": inst_id,
            "td_mode": mgn_mode,
            "side": side,
            "ord_type": ord_type,
            "sz": sz_str,
            "px": px_str,
            "cl_ord_id": cl_ord_id,
            "pos_side": pos_side_arg,
            "reduce_only": reduce_only_arg,
        }
        if attach_algo_ords:
            place_kwargs["attach_algo_ords"] = attach_algo_ords

        try:
            raw = await self.api.place_order(**place_kwargs)
        except OkxTransportError as transport_exc:
            logger.warning(
                f"[OkxSwapAdapter] 下单传输异常，开始按 clOrdId={cl_ord_id} 查单对账: {transport_exc}"
            )
            if cl_ord_id:
                reconciled = await self._reconcile_order_by_cl_ord_id(
                    inst_id=inst_id,
                    symbol=canonical_symbol,
                    cl_ord_id=cl_ord_id,
                    contracts=contracts,
                    base_quantity=effective_base_qty,
                )
                if reconciled is not None:
                    return reconciled
            return SwapOrderExecutionResult(
                status="unknown_pending",
                symbol=canonical_symbol,
                inst_id=inst_id,
                order_id=None,
                cl_ord_id=cl_ord_id,
                contracts=contracts,
                base_quantity=effective_base_qty,
                reconciled=False,
                error=str(transport_exc),
            )

        s_code = str((raw or {}).get("sCode") or "0")
        if s_code != "0":
            s_msg = str((raw or {}).get("sMsg") or "OKX 拒单")
            raise RuntimeError(f"OKX 下单被拒绝 [{s_code}]: {s_msg}")

        order_id = str((raw or {}).get("ordId") or "") or None
        avg_price: Optional[Decimal] = None
        final_status = "submitted"
        if ord_type == "market" and order_id:
            # 尽力查询市价单真实成交均价与状态
            try:
                detail = await self.api.get_order(inst_id=inst_id, ord_id=order_id)
                state = str((detail or {}).get("state") or "").lower()
                if state in {"filled", "partially_filled"}:
                    final_status = state
                avg_px_val = _dec((detail or {}).get("avgPx"), "0")
                if avg_px_val > 0:
                    avg_price = avg_px_val
            except Exception as exc:
                logger.debug(f"[OkxSwapAdapter] 市价单后置查询详情失败({order_id}): {exc}")

        return SwapOrderExecutionResult(
            status=final_status,
            symbol=canonical_symbol,
            inst_id=inst_id,
            order_id=order_id,
            cl_ord_id=cl_ord_id or (raw or {}).get("clOrdId"),
            contracts=contracts,
            base_quantity=effective_base_qty,
            avg_price=avg_price,
            reconciled=False,
            raw=raw or {},
        )

    async def _reconcile_order_by_cl_ord_id(
        self,
        *,
        inst_id: str,
        symbol: str,
        cl_ord_id: str,
        contracts: Decimal,
        base_quantity: Decimal,
    ) -> Optional[SwapOrderExecutionResult]:
        try:
            detail = await self.api.get_order(inst_id=inst_id, cl_ord_id=cl_ord_id)
        except Exception as exc:
            logger.error(f"[OkxSwapAdapter] 对账查询 clOrdId={cl_ord_id} 失败: {exc}")
            return None
        if not detail or not detail.get("ordId"):
            return None
        state = str(detail.get("state") or "live").lower()
        status_map = {
            "filled": "filled",
            "partially_filled": "partially_filled",
            "live": "submitted",
            "canceled": "rejected",
            "mmp_canceled": "rejected",
        }
        avg_px = _dec(detail.get("avgPx"), "0")
        return SwapOrderExecutionResult(
            status=status_map.get(state, "submitted"),
            symbol=symbol,
            inst_id=inst_id,
            order_id=str(detail.get("ordId")),
            cl_ord_id=cl_ord_id,
            contracts=contracts,
            base_quantity=base_quantity,
            avg_price=avg_px if avg_px > 0 else None,
            reconciled=True,
            raw=detail,
        )

    async def replace_protective_algo_orders(
        self,
        *,
        symbol: str,
        position_side: str,
        contracts: Decimal,
        margin_mode: str = "isolated",
        stop_loss_price: Decimal,
        take_profit_price: Optional[Decimal] = None,
        old_algo_ids: Optional[List[str]] = None,
        client_key: Optional[str] = None,
    ) -> ProtectiveOrderResult:
        """先下挂新的保护性 OCO/Conditional 止损单，再撤销旧单，避免窗口期裸仓。"""
        if stop_loss_price <= 0:
            raise ValueError("保护性止损价必须大于 0")
        if contracts <= 0:
            raise ValueError("保护性止损委托张数必须大于 0")

        inst_id = to_okx_swap_inst_id(symbol)
        canonical_symbol = str(symbol).upper()
        spec = await self.get_instrument_spec(inst_id)
        pos_mode = await self.get_position_mode()
        mgn_mode = "cross" if str(margin_mode).lower() == "cross" else "isolated"

        close_side = "sell" if position_side == "long" else "buy"
        pos_side_arg: Optional[str] = position_side if pos_mode == "long_short_mode" else "net"
        reduce_only_arg: Optional[bool] = True if pos_mode == "net_mode" else None

        sl_px = spec.quantize_price(
            stop_loss_price,
            rounding=ROUND_DOWN if position_side == "long" else ROUND_UP,
        )
        tp_px: Optional[Decimal] = None
        if take_profit_price is not None and take_profit_price > 0:
            tp_px = spec.quantize_price(
                take_profit_price,
                rounding=ROUND_UP if position_side == "long" else ROUND_DOWN,
            )

        ord_type = "oco" if tp_px is not None else "conditional"
        algo_cl_ord_id = deterministic_cl_ord_id(client_key, prefix="sl") if client_key else None

        raw = await self.api.place_algo_order(
            inst_id=inst_id,
            td_mode=mgn_mode,
            side=close_side,
            ord_type=ord_type,
            sz=format_decimal(contracts),
            pos_side=pos_side_arg,
            reduce_only=reduce_only_arg,
            sl_trigger_px=format_decimal(sl_px),
            sl_trigger_px_type="mark",
            sl_ord_px="-1",
            tp_trigger_px=format_decimal(tp_px) if tp_px is not None else None,
            tp_trigger_px_type="mark" if tp_px is not None else None,
            tp_ord_px="-1" if tp_px is not None else None,
            algo_cl_ord_id=algo_cl_ord_id,
            cxl_on_close_pos=True,
        )
        s_code = str((raw or {}).get("sCode") or "0")
        if s_code != "0":
            raise RuntimeError(
                f"OKX 挂保护性止损单失败 [{s_code}]: {(raw or {}).get('sMsg') or '未知错误'}"
            )
        new_algo_id = str((raw or {}).get("algoId") or "") or None

        cancelled_old: List[str] = []
        to_cancel = [
            {"instId": inst_id, "algoId": str(aid)}
            for aid in (old_algo_ids or [])
            if aid and str(aid) != new_algo_id
        ]
        if to_cancel:
            try:
                await self.api.cancel_algo_orders(to_cancel)
                cancelled_old = [item["algoId"] for item in to_cancel]
            except Exception as exc:
                logger.warning(f"[OkxSwapAdapter] 撤销旧止损策略单失败({to_cancel}): {exc}")

        return ProtectiveOrderResult(
            algo_id=new_algo_id,
            algo_cl_ord_id=algo_cl_ord_id,
            ord_type=ord_type,
            symbol=canonical_symbol,
            inst_id=inst_id,
            position_side=position_side,
            contracts=contracts,
            stop_loss_price=sl_px,
            take_profit_price=tp_px,
            cancelled_old_algo_ids=cancelled_old,
            raw=raw or {},
        )

    async def replace_split_protective_algo_orders(
        self,
        *,
        symbol: str,
        position_side: str,
        contracts: Decimal,
        margin_mode: str = "isolated",
        stop_loss_price: Decimal,
        tp1_price: Optional[Decimal],
        tp2_price: Optional[Decimal],
        tp1_close_ratio: float = 0.5,
        old_algo_ids: Optional[List[str]] = None,
        client_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """在交易所原生拆分挂出两笔 OCO 保护单（Tranche 1: TP1+SL，Tranche 2: TP2+SL），
        全部交由 OKX 毫秒级撮合引擎执行；若仓位张数不足拆成两笔 >= min_sz 或目标价无效，自动退化为单笔 OCO。
        两笔全部成功后再撤销旧策略单，任何一笔失败则自动回滚刚挂出的半边策略单并抛出异常。"""
        if stop_loss_price <= 0:
            raise ValueError("保护性止损价必须大于 0")
        if contracts <= 0:
            raise ValueError("保护性止损委托张数必须大于 0")

        inst_id = to_okx_swap_inst_id(symbol)
        canonical_symbol = str(symbol).upper()
        spec = await self.get_instrument_spec(inst_id)

        ratio = Decimal(str(max(0.1, min(0.9, float(tp1_close_ratio or 0.5)))))
        step = spec.lot_sz if spec.lot_sz > 0 else Decimal("1")
        tp1_steps = ((contracts * ratio) / step).to_integral_value(rounding=ROUND_DOWN)
        tp1_contracts = tp1_steps * step
        tp2_contracts = contracts - tp1_contracts

        has_valid_targets = (
            tp1_price is not None
            and tp2_price is not None
            and tp1_price > 0
            and tp2_price > 0
            and (
                (position_side == "long" and stop_loss_price < tp1_price < tp2_price)
                or (position_side == "short" and tp2_price < tp1_price < stop_loss_price)
            )
        )
        can_split = (
            has_valid_targets
            and tp1_contracts >= spec.min_sz
            and tp2_contracts >= spec.min_sz
        )

        if not can_split:
            fallback_tp = tp2_price if (tp2_price and tp2_price > 0) else tp1_price
            single = await self.replace_protective_algo_orders(
                symbol=symbol,
                position_side=position_side,
                contracts=contracts,
                margin_mode=margin_mode,
                stop_loss_price=stop_loss_price,
                take_profit_price=fallback_tp if (fallback_tp and fallback_tp > 0) else None,
                old_algo_ids=old_algo_ids,
                client_key=client_key,
            )
            return {
                "split": False,
                "primary": single,
                "tp1_order": None,
                "tp2_order": None,
                "algo_ids": [single.algo_id] if single.algo_id else [],
                "tp1_contracts": Decimal("0"),
                "tp2_contracts": contracts,
                "stop_loss_price": single.stop_loss_price,
                "tp1_price": None,
                "tp2_price": single.take_profit_price,
            }

        pos_mode = await self.get_position_mode()
        mgn_mode = "cross" if str(margin_mode).lower() == "cross" else "isolated"
        close_side = "sell" if position_side == "long" else "buy"
        pos_side_arg: Optional[str] = position_side if pos_mode == "long_short_mode" else "net"
        reduce_only_arg: Optional[bool] = True if pos_mode == "net_mode" else None

        sl_px = spec.quantize_price(
            stop_loss_price,
            rounding=ROUND_DOWN if position_side == "long" else ROUND_UP,
        )
        tp_round = ROUND_UP if position_side == "long" else ROUND_DOWN
        tp1_px = spec.quantize_price(tp1_price, rounding=tp_round)
        tp2_px = spec.quantize_price(tp2_price, rounding=tp_round)

        if tp1_px == tp2_px:
            single = await self.replace_protective_algo_orders(
                symbol=symbol,
                position_side=position_side,
                contracts=contracts,
                margin_mode=margin_mode,
                stop_loss_price=stop_loss_price,
                take_profit_price=tp2_px,
                old_algo_ids=old_algo_ids,
                client_key=client_key,
            )
            return {
                "split": False,
                "primary": single,
                "tp1_order": None,
                "tp2_order": None,
                "algo_ids": [single.algo_id] if single.algo_id else [],
                "tp1_contracts": Decimal("0"),
                "tp2_contracts": contracts,
                "stop_loss_price": single.stop_loss_price,
                "tp1_price": None,
                "tp2_price": single.take_profit_price,
            }

        tp1_cl_id = deterministic_cl_ord_id(f"{client_key}:tp1", prefix="sl") if client_key else None
        tp2_cl_id = deterministic_cl_ord_id(f"{client_key}:tp2", prefix="sl") if client_key else None

        raw_tp1 = await self.api.place_algo_order(
            inst_id=inst_id,
            td_mode=mgn_mode,
            side=close_side,
            ord_type="oco",
            sz=format_decimal(tp1_contracts),
            pos_side=pos_side_arg,
            reduce_only=reduce_only_arg,
            sl_trigger_px=format_decimal(sl_px),
            sl_trigger_px_type="mark",
            sl_ord_px="-1",
            tp_trigger_px=format_decimal(tp1_px),
            tp_trigger_px_type="mark",
            tp_ord_px="-1",
            algo_cl_ord_id=tp1_cl_id,
            cxl_on_close_pos=True,
        )
        s_code1 = str((raw_tp1 or {}).get("sCode") or "0")
        if s_code1 != "0":
            raise RuntimeError(
                f"OKX 挂分批 TP1+SL 策略单失败 [{s_code1}]: {(raw_tp1 or {}).get('sMsg') or '未知错误'}"
            )
        tp1_algo_id = str((raw_tp1 or {}).get("algoId") or "") or None

        try:
            raw_tp2 = await self.api.place_algo_order(
                inst_id=inst_id,
                td_mode=mgn_mode,
                side=close_side,
                ord_type="oco",
                sz=format_decimal(tp2_contracts),
                pos_side=pos_side_arg,
                reduce_only=reduce_only_arg,
                sl_trigger_px=format_decimal(sl_px),
                sl_trigger_px_type="mark",
                sl_ord_px="-1",
                tp_trigger_px=format_decimal(tp2_px),
                tp_trigger_px_type="mark",
                tp_ord_px="-1",
                algo_cl_ord_id=tp2_cl_id,
                cxl_on_close_pos=True,
            )
            s_code2 = str((raw_tp2 or {}).get("sCode") or "0")
            if s_code2 != "0":
                raise RuntimeError(
                    f"OKX 挂分批 TP2+SL 策略单失败 [{s_code2}]: {(raw_tp2 or {}).get('sMsg') or '未知错误'}"
                )
        except Exception:
            if tp1_algo_id:
                try:
                    await self.api.cancel_algo_orders([{"instId": inst_id, "algoId": tp1_algo_id}])
                except Exception as rollback_err:
                    logger.warning(f"[OkxSwapAdapter] 回滚 TP1 策略单 {tp1_algo_id} 失败: {rollback_err}")
            raise

        tp2_algo_id = str((raw_tp2 or {}).get("algoId") or "") or None
        new_ids = [aid for aid in (tp1_algo_id, tp2_algo_id) if aid]

        cancelled_old: List[str] = []
        to_cancel = [
            {"instId": inst_id, "algoId": str(aid)}
            for aid in (old_algo_ids or [])
            if aid and str(aid) not in new_ids
        ]
        if to_cancel:
            try:
                await self.api.cancel_algo_orders(to_cancel)
                cancelled_old = [item["algoId"] for item in to_cancel]
            except Exception as exc:
                logger.warning(f"[OkxSwapAdapter] 撤销旧止损策略单失败({to_cancel}): {exc}")

        tp1_order = ProtectiveOrderResult(
            algo_id=tp1_algo_id,
            algo_cl_ord_id=tp1_cl_id,
            ord_type="oco",
            symbol=canonical_symbol,
            inst_id=inst_id,
            position_side=position_side,
            contracts=tp1_contracts,
            stop_loss_price=sl_px,
            take_profit_price=tp1_px,
            cancelled_old_algo_ids=cancelled_old,
            raw=raw_tp1 or {},
        )
        tp2_order = ProtectiveOrderResult(
            algo_id=tp2_algo_id,
            algo_cl_ord_id=tp2_cl_id,
            ord_type="oco",
            symbol=canonical_symbol,
            inst_id=inst_id,
            position_side=position_side,
            contracts=tp2_contracts,
            stop_loss_price=sl_px,
            take_profit_price=tp2_px,
            cancelled_old_algo_ids=cancelled_old,
            raw=raw_tp2 or {},
        )
        return {
            "split": True,
            "primary": tp2_order,
            "tp1_order": tp1_order,
            "tp2_order": tp2_order,
            "algo_ids": new_ids,
            "tp1_contracts": tp1_contracts,
            "tp2_contracts": tp2_contracts,
            "stop_loss_price": sl_px,
            "tp1_price": tp1_px,
            "tp2_price": tp2_px,
        }

    async def cancel_order(self, symbol: str, order_id: str) -> Dict[str, Any]:
        inst_id = to_okx_swap_inst_id(symbol)
        result = await self.api.cancel_order(inst_id=inst_id, ord_id=str(order_id))
        s_code = str((result or {}).get("sCode") or "0")
        if s_code != "0":
            raise RuntimeError(
                f"撤销挂单 {order_id} 失败 [{s_code}]: {(result or {}).get('sMsg') or '未知错误'}"
            )
        return result or {}

    async def cancel_all_orders(self, symbol: str) -> List[Dict[str, Any]]:
        inst_id = to_okx_swap_inst_id(symbol)
        pending = await self.api.get_orders_pending(inst_type="SWAP", inst_id=inst_id)
        results: List[Dict[str, Any]] = []
        errors: List[str] = []
        for order in pending or []:
            ord_id = str(order.get("ordId") or "")
            if not ord_id:
                continue
            try:
                results.append(await self.cancel_order(inst_id, ord_id))
            except Exception as exc:
                errors.append(f"{ord_id}: {exc}")
        if errors:
            raise RuntimeError(f"部分挂单撤销失败: {'; '.join(errors)}")
        return results

    async def cancel_all_algo_orders(
        self,
        symbol: str,
        position_side: Optional[str] = None,
    ) -> List[str]:
        inst_id = to_okx_swap_inst_id(symbol)
        pending_algos = await self.get_pending_algo_orders(inst_id)
        items: List[Dict[str, str]] = []
        for algo in pending_algos:
            algo_id = str(algo.get("algoId") or "")
            if not algo_id:
                continue
            if position_side:
                algo_pos_side = str(algo.get("posSide") or "").lower()
                if algo_pos_side in {"long", "short"} and algo_pos_side != position_side:
                    continue
            items.append({"instId": inst_id, "algoId": algo_id})
        if not items:
            return []
        await self.api.cancel_algo_orders(items)
        return [item["algoId"] for item in items]

    async def close_all_positions(
        self,
        symbol: str,
        *,
        margin_mode: str = "isolated",
    ) -> Tuple[List[SwapOrderExecutionResult], List[str]]:
        """撤销目标合约策略单并市价全平该标的全部方向持仓，返回 (成功结果列表, 错误列表)。"""
        inst_id = to_okx_swap_inst_id(symbol)
        errors: List[str] = []
        try:
            await self.cancel_all_algo_orders(inst_id)
        except Exception as exc:
            errors.append(f"撤销策略单失败({inst_id}): {exc}")

        positions = await self.get_swap_positions([symbol])
        results: List[SwapOrderExecutionResult] = []
        for pos in positions:
            if pos.contracts <= 0:
                continue
            action = "close_long" if pos.side == "long" else "close_short"
            try:
                res = await self.place_swap_order(
                    action=action,
                    symbol=symbol,
                    base_quantity=pos.quantity,
                    order_type="market",
                    margin_mode=pos.mgn_mode or margin_mode,
                    exact_contracts=pos.contracts,
                )
                results.append(res)
            except Exception as exc:
                errors.append(f"平仓 {symbol}({pos.side}) 失败: {exc}")
        return results, errors

    @staticmethod
    def _ms_to_iso(value: Any) -> Optional[str]:
        if value in (None, ""):
            return None
        try:
            ms = int(str(value))
            return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()
        except (TypeError, ValueError):
            return str(value)
