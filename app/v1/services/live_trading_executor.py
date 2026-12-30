#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
实盘交易执行器（OKX USDT 永续合约 SWAP）

负责：
1. 通过 OkxSwapAdapter 读取真实账户权益、持仓（Base Asset 单位）、活动挂单、已收盘多周期 K 线；
2. 持久化实盘运行时状态（peak_equity、持仓止损计划、挂单元数据、超时待对账意图）；
3. 将 TradingDecisionAgent 的决策经 RiskKernel 终审后转换为真实合约订单，自动挂载交易所侧保护性止损/止盈单；
4. 止损单挂载失败时触发应急市价平仓并暂停 Agent，杜绝无保护裸仓。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import get_exchange_account_by_id
from app.v1.crud.trading_agent_crud import (
    create_agent_operation,
    create_agent_profit_record,
    update_trading_agent_status,
)
from app.v1.services.okx_swap_adapter import (
    OkxSwapAdapter,
    SwapOrderExecutionResult,
    format_decimal,
    to_canonical_symbol,
    to_okx_swap_inst_id,
)
from models.inner_models.exchange_account_model import ExchangeAccountModel
from models.inner_models.trader_state_model import (
    TraderExecutionEventModel,
    TraderLiveRuntimeModel,
)
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    OperationResult,
    OperationType,
    TradingAgentModel,
    TradingAgentStatus,
)
from trader.risk_kernel import HardRiskPolicy, RiskKernel


_INTERVAL_SECONDS = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "12h": 43200,
    "1d": 86400,
    "1w": 604800,
}

# 多周期 K 线拉取深度：1h/4h/1d 拉满 220 根（单次 OKX 请求上限 300），确保可精确计算 EMA200 与中长期摆动位；1w 拉 104 根（2年周线）
_KLINE_FETCH_LIMIT_BY_TF = {
    "1h": 220,
    "2h": 220,
    "4h": 220,
    "6h": 220,
    "12h": 220,
    "1d": 220,
    "1w": 104,
}


def _dec(value: Any, default: str = "0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso_utc(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _position_key(symbol: str, side: str) -> str:
    return f"{to_canonical_symbol(symbol)}:{str(side).lower()}"


@dataclass
class LiveAccountSnapshot:
    """实盘账户快照（所有标的均为标准格式如 BTCUSDT，所有数量均为 Base Asset 单位）"""
    timestamp: datetime
    prices: Dict[str, Decimal]
    equity: Decimal
    available_balance: Decimal
    positions: List[Dict[str, Any]]
    pending_orders: List[Dict[str, Any]] = field(default_factory=list)
    peak_equity: Decimal = Decimal("0")
    peak_realized_equity: Optional[Decimal] = None
    klines: Dict[str, List[Any]] = field(default_factory=dict)
    multi_tf_klines: Dict[str, Dict[str, List[Any]]] = field(default_factory=dict)
    algo_orders: List[Dict[str, Any]] = field(default_factory=list)
    derivatives_context: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def get_position(self, symbol: str, side: Optional[str] = None) -> Optional[Dict[str, Any]]:
        target = to_canonical_symbol(symbol)
        for pos in self.positions:
            pos_sym = to_canonical_symbol(pos.get("symbol") or pos.get("instId") or "")
            if pos_sym != target:
                continue
            if side and str(pos.get("side") or pos.get("posSide") or "").lower() != side.lower():
                continue
            return pos
        return None


def calc_unrealized_summary(positions: List[Dict[str, Any]]) -> Tuple[Decimal, Decimal]:
    """汇总持仓未实现盈亏及加权收益率(%)"""
    total_upl = Decimal("0")
    total_margin = Decimal("0")
    weighted_ratio_sum = Decimal("0")

    for pos in positions:
        qty = abs(_dec(pos.get("quantity", pos.get("pos", 0))))
        if qty <= 0:
            continue
        upl = _dec(pos.get("upl", 0))
        margin = _dec(pos.get("margin", 0))
        upl_ratio = _dec(pos.get("uplRatio", 0))
        total_upl += upl
        total_margin += margin
        weighted_ratio_sum += margin * upl_ratio

    if total_margin > 0:
        rate = (weighted_ratio_sum / total_margin) * Decimal("100")
    else:
        rate = Decimal("0")

    return total_upl, rate.quantize(Decimal("0.01"))


@dataclass
class LiveAccount:
    """实盘账户状态（兼容 TradingDecisionAgent 与 RiskKernel 接口）"""
    balance: Decimal
    equity: Decimal
    positions: List[Dict[str, Any]]
    leverage: Decimal = Decimal("1")
    peak_equity: Optional[Decimal] = None
    peak_realized_equity: Optional[Decimal] = None
    trades: Optional[List[Any]] = None

    def __post_init__(self):
        if self.trades is None:
            self.trades = []
        if self.peak_equity is None or self.peak_equity < self.equity:
            self.peak_equity = self.equity

    def get_all_positions(self) -> List["LivePosition"]:
        """返回所有非零持仓（兼容双向持仓与单向空头）。"""
        result: List[LivePosition] = []
        for p in self.positions:
            qty = abs(_dec(p.get("quantity", p.get("pos", 0))))
            if qty > 0:
                result.append(LivePosition(p))
        return result

    def get_position(self, symbol: str, side: Optional[str] = None) -> Optional["LivePosition"]:
        """按标准标的或 OKX instId 查找持仓。"""
        target = to_canonical_symbol(symbol)
        for pos in self.positions:
            pos_sym = to_canonical_symbol(pos.get("symbol") or pos.get("instId") or "")
            if pos_sym != target:
                continue
            qty = abs(_dec(pos.get("quantity", pos.get("pos", 0))))
            if qty <= 0:
                continue
            pos_side = str(pos.get("side") or pos.get("posSide") or "").lower()
            if side and pos_side != side.lower():
                continue
            return LivePosition(pos)
        return None


class LivePosition:
    """实盘持仓（统一 Base Asset 数量 + 携带 trade_plan 供 RiskKernel 计算组合风险）"""

    def __init__(self, raw: Dict[str, Any]):
        self.raw = raw
        self.symbol = to_canonical_symbol(raw.get("symbol") or raw.get("instId") or "")
        self.inst_id = str(raw.get("instId") or "")
        raw_qty = _dec(raw.get("quantity", raw.get("pos", 0)))
        raw_side = str(raw.get("side") or raw.get("posSide") or "").lower()
        if raw_side in {"long", "short"}:
            self.side = raw_side
        else:
            self.side = "short" if raw_qty < 0 else "long"
        self.quantity = abs(raw_qty)
        self.contracts = abs(_dec(raw.get("contracts", 0)))
        self.entry_price = _dec(raw.get("avgPx", 0))
        self.entry_time = None
        self.unrealized_pnl = _dec(raw.get("upl", 0))
        self.margin_used = _dec(raw.get("margin", 0))
        self.leverage = max(Decimal("1"), _dec(raw.get("lever", 1)))
        plan = raw.get("trade_plan")
        self.trade_plan: Optional[Dict[str, Any]] = dict(plan) if isinstance(plan, dict) else None

    def get_pnl_percent(self, current_price: Decimal) -> Decimal:
        if self.entry_price <= 0:
            return Decimal("0")
        if self.side == "long":
            return (current_price - self.entry_price) / self.entry_price * Decimal("100")
        return (self.entry_price - current_price) / self.entry_price * Decimal("100")


class LiveMarketSnapshot:
    """实盘行情快照（兼容 TradingDecisionAgent / TraderToolGateway 接口）"""

    def __init__(
        self,
        timestamp: datetime,
        prices: Dict[str, Decimal],
        klines: Optional[Dict[str, List[Any]]] = None,
        multi_tf_klines: Optional[Dict[str, Dict[str, List[Any]]]] = None,
        derivatives_context: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.timestamp = timestamp
        self.prices = prices
        self.klines = klines or {}
        self.multi_tf_klines = multi_tf_klines or {}
        self.derivatives_context = derivatives_context or {}


class LiveTradingExecutor:
    """OKX USDT 永续合约实盘交易执行器"""

    ACTION_TO_OPERATION_TYPE = {
        "open_long": OperationType.OPEN_LONG,
        "open_short": OperationType.OPEN_SHORT,
        "add_long": OperationType.ADJUST,
        "add_short": OperationType.ADJUST,
        "reduce_long": OperationType.ADJUST,
        "reduce_short": OperationType.ADJUST,
        "close_long": OperationType.CLOSE_LONG,
        "close_short": OperationType.CLOSE_SHORT,
    }

    def __init__(
        self,
        agent: TradingAgentModel,
        exchange_account: ExchangeAccountModel,
        is_sandbox: bool = True,
        *,
        adapter: Optional[OkxSwapAdapter] = None,
        allow_read_only: bool = False,
    ):
        self.agent = agent
        self.exchange_account = exchange_account
        self.is_sandbox = bool(is_sandbox)
        self.allow_read_only = allow_read_only

        self.adapter: OkxSwapAdapter = adapter or OkxSwapAdapter.from_exchange_account(
            exchange_account,
            is_sandbox=self.is_sandbox,
            allow_read_only=allow_read_only,
        )

        # 运行时内存镜像（与 TraderLiveRuntimeModel 同步）
        self._peak_equity: Optional[Decimal] = None
        self._peak_realized_equity: Optional[Decimal] = None
        self._initial_equity: Optional[Decimal] = None
        self._last_equity: Optional[Decimal] = None
        self._positions_meta: Dict[str, Dict[str, Any]] = {}
        self._orders_meta: Dict[str, Dict[str, Any]] = {}
        self._unknown_intents: Dict[str, Dict[str, Any]] = {}
        self._submitted_intent_ids: set[str] = set()

        logger.info(
            f"[LiveTradingExecutor] 初始化完成: agent={self.agent.id}, "
            f"exchange={self.exchange_account.exchange}, sandbox={self.is_sandbox}"
        )

    @property
    def margin_mode(self) -> str:
        cfg = self.agent.strategy_config or {}
        mode = str(cfg.get("marginMode") or "isolated").strip().lower()
        return "cross" if mode == "cross" else "isolated"

    def _execution_timeframe(self) -> str:
        cfg = self.agent.strategy_config or {}
        tf = str(
            cfg.get("technicalAnalysisTimeframe")
            or cfg.get("analysisTimeframe")
            or cfg.get("interval")
            or "15m"
        ).strip().lower()
        return tf if tf in _INTERVAL_SECONDS else "15m"

    def _context_timeframes(self, primary_tf: str) -> List[str]:
        cfg = self.agent.strategy_config or {}
        configured = cfg.get("technicalAnalysisContextTimeframes")
        if isinstance(configured, list) and configured:
            candidates = [str(item).strip().lower() for item in configured if item]
        else:
            candidates = (
                ["1h", "4h", "1d", "1w"]
                if primary_tf in {"1m", "3m", "5m", "15m", "30m"}
                else ["4h", "1d", "1w"]
            )
        result: List[str] = [primary_tf]
        for tf in candidates:
            if tf in _INTERVAL_SECONDS and tf not in result:
                result.append(tf)
        # 始终补齐 1d / 1w 大级别结构（供 CIO 长期战略计划锚定日线/周线证伪线与目标区）
        for macro_tf in ("1d", "1w"):
            if macro_tf not in result:
                result.append(macro_tf)
        return result[:5]

    # ==================== 持久化运行时状态 ====================

    async def load_runtime_state(self, session: Optional[AsyncSession]) -> None:
        if session is None:
            return
        result = await session.execute(
            select(TraderLiveRuntimeModel).where(TraderLiveRuntimeModel.agent_id == self.agent.id)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return
        self._peak_equity = _dec(row.peak_equity) if row.peak_equity is not None else None
        self._initial_equity = _dec(row.initial_equity) if row.initial_equity is not None else None
        self._last_equity = _dec(row.last_equity) if row.last_equity is not None else None
        if isinstance(row.positions_meta_json, dict):
            self._positions_meta = dict(row.positions_meta_json)
        if isinstance(row.orders_meta_json, dict):
            self._orders_meta = dict(row.orders_meta_json)
        if isinstance(row.unknown_intents_json, dict):
            self._unknown_intents = dict(row.unknown_intents_json)

    async def save_runtime_state(self, session: Optional[AsyncSession]) -> None:
        if session is None:
            return
        result = await session.execute(
            select(TraderLiveRuntimeModel).where(TraderLiveRuntimeModel.agent_id == self.agent.id)
        )
        row = result.scalar_one_or_none()
        now_naive = _utc_now().replace(tzinfo=None)
        new_pos_meta = dict(self._positions_meta)
        new_ord_meta = dict(self._orders_meta)
        new_unknown = dict(self._unknown_intents)

        if row is None:
            row = TraderLiveRuntimeModel(
                agent_id=self.agent.id,
                peak_equity=self._peak_equity,
                initial_equity=self._initial_equity,
                last_equity=self._last_equity,
                positions_meta_json=new_pos_meta,
                orders_meta_json=new_ord_meta,
                unknown_intents_json=new_unknown,
                created_at=now_naive,
                updated_at=now_naive,
            )
            session.add(row)
            await session.flush()
            return

        def _same_dec(a: Any, b: Any) -> bool:
            if a is None and b is None:
                return True
            if a is None or b is None:
                return False
            return _dec(a) == _dec(b)

        # 无实际变更时跳过 UPDATE，避免高频只读轮询无谓持有 InnoDB 行锁
        if (
            _same_dec(row.peak_equity, self._peak_equity)
            and _same_dec(row.initial_equity, self._initial_equity)
            and _same_dec(row.last_equity, self._last_equity)
            and (row.positions_meta_json or {}) == new_pos_meta
            and (row.orders_meta_json or {}) == new_ord_meta
            and (row.unknown_intents_json or {}) == new_unknown
        ):
            return

        row.peak_equity = self._peak_equity
        row.initial_equity = self._initial_equity
        row.last_equity = self._last_equity
        row.positions_meta_json = new_pos_meta
        row.orders_meta_json = new_ord_meta
        row.unknown_intents_json = new_unknown
        row.updated_at = now_naive
        await session.flush()

    # ==================== 账户快照、K线拉取与挂单维护 ====================

    async def get_account_snapshot(
        self,
        symbols: List[str],
        *,
        session: Optional[AsyncSession] = None,
        fetch_klines: bool = True,
        maintain_orders: bool = False,
        persist_runtime: Optional[bool] = None,
    ) -> LiveAccountSnapshot:
        """
        获取完整实盘账户快照（fail-closed：余额/持仓接口异常直接抛出）。
        """
        await self.load_runtime_state(session)
        now = _utc_now()
        canonical_symbols = [to_canonical_symbol(s) for s in (symbols or []) if s]

        # 1. 账户余额与权益（API 异常直接上抛，不静默返回 0）
        equity, available, _ = await self.adapter.get_account_balance_summary()

        # 更新 peak_equity，驱动 RiskKernel max_drawdown_pct
        if self._peak_equity is None:
            initial_cap = _dec((self.agent.strategy_config or {}).get("initialCapital"), "0")
            self._peak_equity = max(equity, initial_cap) if equity > 0 else initial_cap
        elif equity > self._peak_equity:
            self._peak_equity = equity

        # 2. 对账之前网络超时未确认的订单
        if maintain_orders and self._unknown_intents:
            await self._reconcile_unknown_intents(session)

        # 3 & 4. 并发拉取多标的 Ticker、多周期 K 线以及持仓/挂单/条件止损单（限流保护避免打满代理/限频）
        prices: Dict[str, Decimal] = {}
        klines: Dict[str, List[Any]] = {}
        multi_tf_klines: Dict[str, Dict[str, List[Any]]] = {}
        primary_tf = self._execution_timeframe()
        context_tfs = self._context_timeframes(primary_tf)
        market_sem = asyncio.Semaphore(6)

        async def _fetch_ticker_safe(sym: str) -> Tuple[str, Optional[Decimal]]:
            async with market_sem:
                try:
                    return sym, await self.adapter.get_ticker_price(sym)
                except Exception as exc:
                    logger.warning(f"[LiveTradingExecutor] 获取 {sym} 价格失败: {exc}")
                    return sym, None

        async def _fetch_kline_safe(sym: str, tf: str) -> Tuple[str, str, List[Any]]:
            async with market_sem:
                try:
                    bar_limit = _KLINE_FETCH_LIMIT_BY_TF.get(tf, 120)
                    bars = await self.adapter.get_closed_klines(sym, timeframe=tf, limit=bar_limit)
                    return sym, tf, list(bars or [])
                except Exception as exc:
                    logger.warning(f"[LiveTradingExecutor] 获取 {sym} {tf} K线失败: {exc}")
                    return sym, tf, []

        async def _fetch_derivatives_safe() -> Dict[str, Dict[str, Any]]:
            if not fetch_klines or not canonical_symbols:
                return {}
            try:
                from trader.playbook.derivatives_fetcher import fetch_okx_derivatives_context

                return await fetch_okx_derivatives_context(canonical_symbols)
            except Exception as exc:
                logger.debug(f"[LiveTradingExecutor] 获取衍生品流动性上下文失败(已降级忽略): {exc}")
                return {}

        ticker_tasks = [_fetch_ticker_safe(sym) for sym in canonical_symbols]
        kline_tasks = (
            [_fetch_kline_safe(sym, tf) for sym in canonical_symbols for tf in context_tfs]
            if fetch_klines
            else []
        )

        (
            norm_positions,
            norm_orders,
            algo_orders,
            ticker_results,
            kline_results,
            derivatives_context,
        ) = await asyncio.gather(
            self.adapter.get_swap_positions(canonical_symbols or None),
            self.adapter.get_pending_orders(canonical_symbols or None),
            self.adapter.get_pending_algo_orders(),
            asyncio.gather(*ticker_tasks) if ticker_tasks else asyncio.sleep(0, result=[]),
            asyncio.gather(*kline_tasks) if kline_tasks else asyncio.sleep(0, result=[]),
            _fetch_derivatives_safe(),
        )

        for sym, px in ticker_results:
            if px is not None:
                prices[sym] = px

        for sym, tf, bars in kline_results:
            if bars:
                multi_tf_klines.setdefault(sym, {})[tf] = bars

        for sym, sym_mtf in multi_tf_klines.items():
            if sym_mtf:
                klines[sym] = sym_mtf.get(primary_tf) or next(iter(sym_mtf.values()))

        # 若某标的 ticker 偶发失败，用持仓 markPx/avgPx 或收盘价兜底
        for pos in norm_positions:
            if pos.symbol not in prices:
                fallback = pos.mark_price if pos.mark_price > 0 else pos.entry_price
                if fallback > 0:
                    prices[pos.symbol] = fallback

        # 5. 同步 positions_meta & orders_meta（检测限价入场已成交并自动补挂止损）
        active_pos_keys = {_position_key(p.symbol, p.side) for p in norm_positions}
        active_order_ids = {o.order_id for o in norm_orders}
        algo_by_pos_key = self._index_algo_orders(algo_orders)

        if maintain_orders:
            await self._promote_filled_limit_orders(
                session=session,
                norm_positions=norm_positions,
                active_order_ids=active_order_ids,
                algo_by_pos_key=algo_by_pos_key,
            )
            await self._reconcile_native_split_tp_breakeven(
                session=session,
                norm_positions=norm_positions,
                algo_by_pos_key=algo_by_pos_key,
            )
            # 清理已平仓的 positions_meta
            for key in list(self._positions_meta.keys()):
                if key not in active_pos_keys:
                    self._positions_meta.pop(key, None)

        # 组装持仓字典（注入 trade_plan 与交易所保护单信息）
        positions_dicts: List[Dict[str, Any]] = []
        for pos in norm_positions:
            pdict = pos.to_snapshot_dict()
            key = _position_key(pos.symbol, pos.side)
            meta = dict(self._positions_meta.get(key) or {})
            exchange_algos = algo_by_pos_key.get(key) or []
            if exchange_algos:
                first_algo = exchange_algos[0]
                sl_px = _dec(first_algo.get("slTriggerPx"), "0")
                tp_px = _dec(first_algo.get("tpTriggerPx"), "0")
                if sl_px > 0 and not meta.get("stop_loss_price"):
                    meta["stop_loss_price"] = float(sl_px)
                if tp_px > 0 and not meta.get("take_profit_price"):
                    meta["take_profit_price"] = float(tp_px)
                if not meta.get("algo_id"):
                    meta["algo_id"] = str(first_algo.get("algoId") or "")
                ex_algo_ids = [str(a.get("algoId") or "") for a in exchange_algos if a.get("algoId")]
                if ex_algo_ids and not meta.get("algo_ids"):
                    meta["algo_ids"] = ex_algo_ids
            if meta:
                pdict["trade_plan"] = meta
                pdict["stopLossPrice"] = meta.get("stop_loss_price")
                pdict["takeProfitPrice"] = meta.get("take_profit_price")
                pdict["algoId"] = meta.get("algo_id")
                pdict["algoIds"] = list(meta.get("algo_ids") or ([meta["algo_id"]] if meta.get("algo_id") else []))
                pdict["nativeSplitTp"] = bool(meta.get("native_split_tp"))
                pdict["nativeTp1Filled"] = bool(meta.get("tp1_natively_filled"))
                pdict["breakevenMoved"] = bool(meta.get("breakeven_moved"))
            positions_dicts.append(pdict)

        # 组装并维护活动挂单（补齐 age_bars / distance_pct / expires_at，并自动撤超时/孤儿挂单）
        hydrated_meta = await self._hydrate_missing_orders_meta(
            session=session,
            norm_orders=norm_orders,
            cache_into_runtime=maintain_orders,
        )
        interval_sec = _INTERVAL_SECONDS.get(primary_tf, 900)
        enriched_orders: List[Dict[str, Any]] = []
        for order in norm_orders:
            odict = order.to_dict()
            meta = self._orders_meta.get(order.order_id) or {}
            if not meta and order.cl_ord_id:
                for m in self._orders_meta.values():
                    if m.get("cl_ord_id") == order.cl_ord_id:
                        meta = m
                        break
            if not meta and order.order_id in hydrated_meta:
                meta = hydrated_meta[order.order_id]

            # 自动撤单检查（超时或孤儿 pullback_add）
            if maintain_orders:
                cancel_reason = self._check_auto_cancel_order(
                    odict=odict,
                    meta=meta,
                    now=now,
                    active_pos_keys=active_pos_keys,
                    active_order_ids=active_order_ids,
                )
                if cancel_reason:
                    try:
                        await self.adapter.cancel_order(order.symbol, order.order_id)
                        self._orders_meta.pop(order.order_id, None)
                        if session is not None:
                            await self._record_execution_event(
                                session,
                                event_type="auto_cancelled",
                                exchange_order_id=order.order_id,
                                client_intent_id=meta.get("client_intent_id"),
                                payload={"agent_id": self.agent.id, "order": odict, "reason": cancel_reason},
                            )
                        logger.info(
                            f"[LiveTradingExecutor] 自动撤销活动挂单 {order.order_id} ({order.symbol}): {cancel_reason}"
                        )
                        continue
                    except Exception as exc:
                        logger.warning(f"[LiveTradingExecutor] 自动撤单失败 {order.order_id}: {exc}")

            if meta:
                odict["client_intent_id"] = meta.get("client_intent_id") or odict.get("client_intent_id")
                odict["action"] = meta.get("action")
                odict["execution_role"] = meta.get("execution_role") or "standalone"
                odict["parent_intent_id"] = meta.get("parent_intent_id")
                odict["expires_at"] = meta.get("expires_at")
                odict["stop_loss_price"] = meta.get("stop_loss_price")
                odict["take_profit_price"] = meta.get("take_profit_price")
                odict["leverage"] = meta.get("leverage")
                odict["thesis"] = meta.get("thesis")
                odict["invalidation"] = meta.get("invalidation")
                odict["plan_id"] = meta.get("plan_id")
                odict["playbook_id"] = meta.get("playbook_id")
                odict["playbook_version"] = meta.get("playbook_version")
                odict["source"] = meta.get("source")
            else:
                odict["action"] = self._infer_order_action(order)

            created_dt = _parse_iso_utc(meta.get("created_at") or odict.get("created_at"))
            if created_dt is not None:
                elapsed = max(0.0, (now - created_dt).total_seconds())
                odict["age_bars"] = int(elapsed // interval_sec)
            else:
                odict["age_bars"] = 0

            cur_px = prices.get(order.symbol)
            if cur_px and cur_px > 0 and order.limit_price and order.limit_price > 0:
                odict["distance_pct"] = round(
                    float((order.limit_price - cur_px) / cur_px * Decimal("100")), 4
                )
            enriched_orders.append(odict)

        total_upl_snap, _ = calc_unrealized_summary(positions_dicts)
        realized_eq_snap = equity - total_upl_snap
        if self._peak_realized_equity is None:
            init_cap_r = _dec((self.agent.strategy_config or {}).get("initialCapital"), "0")
            base_r = self._peak_equity if (not positions_dicts and self._peak_equity is not None) else Decimal("0")
            self._peak_realized_equity = max(realized_eq_snap, base_r, init_cap_r)
        elif realized_eq_snap > self._peak_realized_equity:
            self._peak_realized_equity = realized_eq_snap

        should_persist = bool(maintain_orders) if persist_runtime is None else bool(persist_runtime)
        if session is not None and should_persist:
            await self.save_runtime_state(session)

        return LiveAccountSnapshot(
            timestamp=now,
            prices=prices,
            equity=equity,
            available_balance=available,
            peak_equity=self._peak_equity or equity,
            peak_realized_equity=self._peak_realized_equity,
            positions=positions_dicts,
            pending_orders=enriched_orders,
            klines=klines,
            multi_tf_klines=multi_tf_klines,
            algo_orders=algo_orders,
            derivatives_context=derivatives_context if isinstance(derivatives_context, dict) else {},
        )

    def build_live_account(self, snapshot: LiveAccountSnapshot) -> LiveAccount:
        """构建兼容 TradingDecisionAgent 与 RiskKernel 的账户对象"""
        return LiveAccount(
            balance=snapshot.available_balance,
            equity=snapshot.equity,
            peak_equity=snapshot.peak_equity or snapshot.equity,
            peak_realized_equity=snapshot.peak_realized_equity,
            positions=snapshot.positions,
            leverage=_dec((self.agent.strategy_config or {}).get("leverage", 1), "1"),
        )

    def build_market_snapshot(self, account_snapshot: LiveAccountSnapshot) -> LiveMarketSnapshot:
        """构建兼容 TradingDecisionAgent 与 TraderToolGateway 的行情快照"""
        return LiveMarketSnapshot(
            timestamp=account_snapshot.timestamp,
            prices=account_snapshot.prices,
            klines=account_snapshot.klines,
            multi_tf_klines=account_snapshot.multi_tf_klines,
            derivatives_context=account_snapshot.derivatives_context,
        )

    # ==================== 决策执行与保护性止损挂载 ====================

    async def execute_decision(
        self,
        session: AsyncSession,
        decision: Dict[str, Any],
        account_snapshot: LiveAccountSnapshot,
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """执行交易决策（支持先撤旧单、批量意图、幂等查重与保护性止损挂载）。"""
        await self.load_runtime_state(session)

        cancellations = decision.get("cancel_order_intents") or []
        cancellation_results = []
        cancelled_order_ids = set()
        for cancel in cancellations:
            if not isinstance(cancel, dict) or not cancel.get("order_id") or not cancel.get("symbol"):
                continue
            ord_id = str(cancel["order_id"])
            sym = to_canonical_symbol(str(cancel["symbol"]))
            result = await self.adapter.cancel_order(sym, ord_id)
            cancellation_results.append(result)
            cancelled_order_ids.add(ord_id)
            self._orders_meta.pop(ord_id, None)
            await self._record_execution_event(
                session,
                event_type="cancelled",
                proposal_id=decision.get("proposal_id"),
                exchange_order_id=ord_id,
                payload={"request": cancel, "result": result},
            )
        if cancelled_order_ids:
            account_snapshot.pending_orders = [
                item for item in (account_snapshot.pending_orders or [])
                if str(item.get("order_id") or "") not in cancelled_order_ids
            ]
            await self.save_runtime_state(session)

        order_batch = decision.get("order_batch")
        if isinstance(order_batch, list):
            results = []
            errors = []
            for item in order_batch:
                if not isinstance(item, dict):
                    continue
                child = dict(item)
                child.pop("order_batch", None)
                child.pop("cancel_order_intents", None)
                child.setdefault("proposal_id", decision.get("proposal_id"))
                child.setdefault("decision_mode", decision.get("decision_mode"))
                success, error, result = await self.execute_decision(
                    session, child, account_snapshot
                )
                results.append({
                    "clientIntentId": child.get("client_intent_id"),
                    "success": success,
                    "error": error,
                    "order": result,
                })
                if error:
                    errors.append(error)
            return not errors, "; ".join(errors) or None, {
                "proposalId": decision.get("proposal_id"),
                "cancellations": cancellation_results,
                "orders": results,
            }

        action = str(decision.get("action", "hold")).lower()
        if action == "hold":
            logger.info("[LiveTradingExecutor] 决策为 hold，不执行交易")
            return True, None, {"cancellations": cancellation_results} if cancellation_results else None

        if action == "cancel_order":
            raw_sym = decision.get("symbol")
            ord_id = str(decision.get("order_id") or decision.get("orderId") or "").strip()
            if not raw_sym or not ord_id:
                return False, "cancel_order 决策缺少 symbol 或 order_id", None
            sym = to_canonical_symbol(str(raw_sym))
            cancel_reason = str(decision.get("reason") or f"撤销挂单 {ord_id}")
            try:
                cancel_res = await self.adapter.cancel_order(sym, ord_id)
                self._orders_meta.pop(ord_id, None)
                account_snapshot.pending_orders = [
                    item
                    for item in (account_snapshot.pending_orders or [])
                    if str(item.get("order_id") or item.get("orderId") or "") != ord_id
                ]
                await self.save_runtime_state(session)
                await create_agent_operation(
                    session=session,
                    agent_id=self.agent.id,
                    operation_type=OperationType.CANCEL_ORDER,
                    symbol=sym,
                    reason=cancel_reason,
                    result=OperationResult.SUCCESS,
                    order_id=ord_id,
                )
                await self._record_execution_event(
                    session,
                    event_type="cancelled",
                    proposal_id=decision.get("proposal_id"),
                    exchange_order_id=ord_id,
                    payload={"decision": decision, "result": cancel_res},
                )
                return True, None, {"order_id": ord_id, "orderId": ord_id, "cancelled": True, "raw": cancel_res}
            except Exception as cancel_exc:
                err_msg = f"撤销挂单 {ord_id} 失败: {cancel_exc}"
                logger.warning(f"[LiveTradingExecutor] {err_msg}")
                return False, err_msg, None

        if action == "update_protection":
            raw_sym_u = str(decision.get("symbol") or "").strip()
            sym_u = to_canonical_symbol(raw_sym_u)
            pos_side_u = str(decision.get("direction") or "").strip().lower()
            new_sl_dec = _dec(decision.get("stop_loss_price"), "0")
            new_tp_dec = _dec(decision.get("take_profit_price"), "0")
            if not sym_u or pos_side_u not in {"long", "short"} or new_sl_dec <= 0:
                return False, "update_protection 参数无效", None
            try:
                await self._sync_reduced_position_protection(
                    sym_u,
                    pos_side_u,
                    override_stop_loss=new_sl_dec,
                    override_take_profit=new_tp_dec if new_tp_dec > 0 else None,
                    raise_on_error=True,
                )
                await self.save_runtime_state(session)
                await create_agent_operation(
                    session=session,
                    agent_id=self.agent.id,
                    operation_type=OperationType.OTHER,
                    symbol=sym_u,
                    reason=str(decision.get("reason") or f"动态追踪上移/下移保护止损至 {new_sl_dec}"),
                    result=OperationResult.SUCCESS,
                )
                return True, None, {"updated": True, "stop_loss_price": float(new_sl_dec)}
            except Exception as upd_exc:
                err_msg = f"更新保护止损失败({sym_u} {pos_side_u}): {upd_exc}"
                logger.warning(f"[LiveTradingExecutor] {err_msg}")
                return False, err_msg, None

        if action == "system_error":
            reason = str(decision.get("reason") or "交易决策系统错误")
            error_type = str(decision.get("error_type") or "unknown_system_error")
            signals = list(decision.get("signals") or [])
            await create_agent_operation(
                session=session,
                agent_id=self.agent.id,
                operation_type=OperationType.OTHER,
                symbol=decision.get("symbol"),
                reason=reason,
                result=OperationResult.FAILED,
                chain_of_thought=[
                    {
                        "type": "system_error",
                        "errorType": error_type,
                        "signals": signals,
                    }
                ],
                error_message=reason,
            )
            logger.error(
                f"[LiveTradingExecutor] 决策系统错误，不执行交易: error_type={error_type}, reason={reason[:200]}"
            )
            return False, reason, None

        raw_symbol = decision.get("symbol")
        if not raw_symbol:
            logger.warning("[LiveTradingExecutor] 跳过执行：决策缺少 symbol 字段")
            return False, "决策缺少 symbol 字段", None
        symbol = to_canonical_symbol(str(raw_symbol))
        okx_symbol = to_okx_swap_inst_id(symbol)

        quantity = decision.get("quantity")
        reason = str(decision.get("reason") or "")
        confidence = decision.get("confidence", 0)
        signals = decision.get("signals", [])
        client_intent_id = str(decision.get("client_intent_id") or "")

        if client_intent_id and (
            client_intent_id in self._submitted_intent_ids
            or client_intent_id in self._unknown_intents
            or await self._intent_already_submitted(session, client_intent_id)
        ):
            return True, None, {"duplicate": True, "clientIntentId": client_intent_id}

        order_type = str(decision.get("order_type") or "market").lower()
        is_limit_order = order_type in {"limit", "post_only"}
        effect, _, position_side = action.partition("_")
        is_entry = effect in {"open", "add"}

        # 若该标的仍有超时未确认订单，禁止新增风险入场
        if is_entry and any(
            to_canonical_symbol(item.get("symbol") or "") == symbol
            for item in self._unknown_intents.values()
        ):
            msg = f"{symbol} 存在待对账的超时订单，暂停新增入场直至对账完成"
            logger.warning(f"[LiveTradingExecutor] {msg}")
            return False, msg, None

        if is_limit_order and is_entry:
            is_playbook_resting = str(decision.get("execution_role") or "").lower() in {
                "playbook_resting_limit",
                "playbook_post_confirm_limit",
            }
            same_direction_orders = []
            for pending in account_snapshot.pending_orders or []:
                # 只减仓/止盈平仓挂单不算入场挂单，不应阻塞新开仓限价单
                if pending.get("reduce_only") or pending.get("reduceOnly"):
                    continue
                pending_sym = to_canonical_symbol(
                    str(pending.get("symbol") or pending.get("exchange_symbol") or "")
                )
                if pending_sym != symbol:
                    continue
                pending_pos_side = str(pending.get("position_side") or "").lower()
                if pending_pos_side not in {"long", "short"}:
                    pending_pos_side = "long" if str(pending.get("side") or "").lower() == "buy" else "short"
                if pending_pos_side != position_side:
                    continue
                oid = str(pending.get("order_id") or "")
                # CIO 预挂限价单仅对本 Agent 托管挂单防重，避免账户内用户的手动远端对冲单导致死循环报错冷却
                if is_playbook_resting:
                    is_agent_owned = bool(
                        (oid and oid in self._orders_meta)
                        or pending.get("plan_id")
                        or pending.get("playbook_id")
                        or pending.get("client_intent_id")
                        or str(pending.get("execution_role") or "").lower() == "playbook_resting_limit"
                        or str(pending.get("source") or "").lower().startswith("playbook_")
                    )
                    if not is_agent_owned:
                        continue
                same_direction_orders.append(oid)
            if same_direction_orders:
                msg = (
                    f"{symbol} {position_side} 已有活动挂单 "
                    f"{same_direction_orders}；必须先明确 replace/cancel，禁止重复提交"
                )
                logger.warning(f"[LiveTradingExecutor] {msg}")
                return False, msg, None

        current_price = account_snapshot.prices.get(symbol) or account_snapshot.prices.get(okx_symbol)
        if not current_price or current_price <= 0:
            msg = f"无法获取 {symbol} 的当前价格"
            logger.warning(f"[LiveTradingExecutor] {msg}")
            return False, msg, None

        # 终审：硬风险内核（此时 account.peak_equity 与 position.trade_plan 均已就位）
        risk_kernel = RiskKernel.from_strategy_config(self.agent.strategy_config or {})
        decision_for_risk = dict(decision)
        decision_for_risk["symbol"] = symbol
        risk_evaluation = risk_kernel.evaluate(
            decision_for_risk,
            self.build_live_account(account_snapshot),
            {**account_snapshot.prices, symbol: current_price},
        )
        decision["risk_evaluation"] = risk_evaluation.to_dict()
        if not risk_evaluation.approved or not risk_evaluation.approved_decision:
            reject_reason = (
                risk_evaluation.violations[0].message
                if risk_evaluation.violations else "硬风险内核拒绝该订单"
            )
            logger.warning(f"[LiveTradingExecutor] RiskKernel 拒绝执行: {reject_reason}")
            return False, reject_reason, None

        quantity = risk_evaluation.approved_decision.get("quantity", quantity)
        decision["quantity"] = quantity
        approved_leverage = _dec(
            risk_evaluation.approved_decision.get("leverage")
            or decision.get("requested_leverage")
            or (self.agent.strategy_config or {}).get("leverage")
            or 1,
            "1",
        )
        decision["leverage"] = float(approved_leverage)

        operation_type = self.ACTION_TO_OPERATION_TYPE.get(action)
        if not operation_type:
            return False, f"不支持的操作类型: {action}", None

        chain_of_thought = [
            {"step": "decision", "action": action, "confidence": confidence},
            {"step": "signals", "data": signals},
            {"step": "reason", "text": reason},
        ]
        order_side = "buy" if action in ("open_long", "add_long", "reduce_short", "close_short") else "sell"

        try:
            exec_res = await self._execute_swap_order(
                action=action,
                symbol=symbol,
                quantity=quantity,
                current_price=current_price,
                order_type=order_type,
                limit_price=decision.get("limit_price"),
                leverage=approved_leverage,
                strict_quantity=str(decision.get("decision_mode") or "") == "trader",
                client_intent_id=client_intent_id or None,
                account_snapshot=account_snapshot,
                stop_loss_price=decision.get("stop_loss_price") if (is_entry and is_limit_order) else None,
                take_profit_price=decision.get("take_profit_price") if (is_entry and is_limit_order) else None,
            )

            if exec_res.status == "unknown_pending":
                key = client_intent_id or exec_res.cl_ord_id or str(uuid4())
                self._unknown_intents[key] = {
                    "client_intent_id": client_intent_id or None,
                    "cl_ord_id": exec_res.cl_ord_id,
                    "symbol": symbol,
                    "inst_id": okx_symbol,
                    "action": action,
                    "submitted_at": _utc_now().isoformat(),
                    "error": exec_res.error,
                }
                await self.save_runtime_state(session)
                await self._record_execution_event(
                    session,
                    event_type="unknown_pending",
                    proposal_id=decision.get("proposal_id"),
                    client_intent_id=client_intent_id or None,
                    payload={"decision": decision, "result": exec_res.to_dict()},
                )
                msg = f"订单状态未知（网络超时已禁止重试，待查单对账）: {exec_res.error}"
                logger.warning(f"[LiveTradingExecutor] {msg}")
                return False, msg, exec_res.to_dict()

            if client_intent_id:
                self._submitted_intent_ids.add(client_intent_id)

            order_id = exec_res.order_id
            effective_price = exec_res.avg_price or (
                _dec(decision.get("limit_price")) if is_limit_order else current_price
            )

            # 订单元数据与保护性止损管理
            protective_result = None
            if is_entry and is_limit_order and order_id:
                trade_plan = decision.get("trade_plan") if isinstance(decision.get("trade_plan"), dict) else {}
                plan_id = decision.get("plan_id") or trade_plan.get("plan_id")
                playbook_id = decision.get("playbook_id") or trade_plan.get("playbook_id")
                playbook_version = decision.get("playbook_version") or trade_plan.get("playbook_version")
                order_role = decision.get("execution_role") or "standalone"
                order_source = decision.get("source")
                self._orders_meta[order_id] = {
                    "order_id": order_id,
                    "client_intent_id": client_intent_id or None,
                    "cl_ord_id": exec_res.cl_ord_id,
                    "symbol": symbol,
                    "action": action,
                    "position_side": position_side,
                    "execution_role": order_role,
                    "parent_intent_id": decision.get("parent_intent_id"),
                    "limit_price": str(decision.get("limit_price")),
                    "stop_loss_price": decision.get("stop_loss_price"),
                    "take_profit_price": decision.get("take_profit_price"),
                    "leverage": float(approved_leverage),
                    "created_at": _utc_now().isoformat(),
                    "expires_at": decision.get("expires_at"),
                    "thesis": decision.get("thesis") or trade_plan.get("thesis"),
                    "invalidation": decision.get("invalidation") or trade_plan.get("invalidation"),
                    "plan_id": plan_id,
                    "playbook_id": playbook_id,
                    "playbook_version": playbook_version,
                    "source": order_source,
                }
                account_snapshot.pending_orders.append({
                    "order_id": order_id,
                    "client_intent_id": client_intent_id or None,
                    "symbol": symbol,
                    "exchange_symbol": okx_symbol,
                    "side": order_side,
                    "position_side": position_side,
                    "order_type": "limit",
                    "limit_price": str(decision.get("limit_price")),
                    "remaining_quantity": format_decimal(exec_res.base_quantity),
                    "action": action,
                    "execution_role": order_role,
                    "plan_id": plan_id,
                    "playbook_id": playbook_id,
                    "playbook_version": playbook_version,
                    "source": order_source,
                    "expires_at": decision.get("expires_at"),
                    "status": "live",
                })
            elif is_entry and order_type == "market":
                protective_result, emergency_error = await self._attach_protective_stop_or_emergency_close(
                    session=session,
                    symbol=symbol,
                    position_side=position_side,
                    executed_contracts=exec_res.contracts,
                    decision=decision,
                )
                if emergency_error:
                    await self.save_runtime_state(session)
                    return False, emergency_error, {
                        "order": exec_res.to_dict(),
                        "emergencyClose": True,
                    }
            elif effect == "close":
                await self._cleanup_position_protection(symbol, position_side)
            elif effect == "reduce":
                override_sl = (
                    _dec(decision.get("breakeven_sl_price"), "0")
                    if decision.get("move_sl_to_breakeven") and decision.get("breakeven_sl_price")
                    else None
                )
                override_tp = (
                    _dec(decision.get("tp2_price"), "0")
                    if decision.get("tp2_price")
                    else None
                )
                await self._sync_reduced_position_protection(
                    symbol,
                    position_side,
                    override_stop_loss=override_sl if (override_sl and override_sl > 0) else None,
                    override_take_profit=override_tp if (override_tp and override_tp > 0) else None,
                )

            await self.save_runtime_state(session)

            await create_agent_operation(
                session=session,
                agent_id=self.agent.id,
                operation_type=operation_type,
                symbol=symbol,
                side=order_side,
                quantity=format_decimal(exec_res.base_quantity),
                price=format_decimal(effective_price),
                reason=reason,
                result=OperationResult.SUCCESS,
                chain_of_thought=chain_of_thought,
                order_id=order_id,
            )
            await self._record_execution_event(
                session,
                event_type="submitted",
                proposal_id=decision.get("proposal_id"),
                client_intent_id=client_intent_id or None,
                exchange_order_id=order_id,
                payload={
                    "agent_id": self.agent.id,
                    "decision": decision,
                    "exchangeResult": exec_res.to_dict(),
                    "protectiveOrder": protective_result.to_dict() if protective_result else None,
                },
            )

            logger.info(
                f"[LiveTradingExecutor] 合约订单执行成功: action={action}, symbol={symbol}, "
                f"base_qty={format_decimal(exec_res.base_quantity)}, contracts={format_decimal(exec_res.contracts)}, "
                f"order_id={order_id}, sl_algo={protective_result.algo_id if protective_result else None}"
            )
            result_payload = exec_res.to_dict()
            if protective_result:
                result_payload["protectiveOrder"] = protective_result.to_dict()
            pos_meta_after = self._positions_meta.get(_position_key(symbol, position_side)) or {}
            if pos_meta_after.get("position_avg_px"):
                result_payload["positionAvgPx"] = pos_meta_after["position_avg_px"]
            if pos_meta_after.get("position_total_qty"):
                result_payload["positionTotalQty"] = pos_meta_after["position_total_qty"]
            return True, None, result_payload

        except Exception as exc:
            error_msg = str(exc)
            logger.error(f"[LiveTradingExecutor] 订单执行失败: {error_msg}")

            await create_agent_operation(
                session=session,
                agent_id=self.agent.id,
                operation_type=operation_type,
                symbol=symbol,
                side=order_side,
                quantity=str(quantity) if quantity else None,
                price=format_decimal(current_price),
                reason=reason,
                result=OperationResult.FAILED,
                chain_of_thought=chain_of_thought,
                error_message=error_msg,
            )
            await self._record_execution_event(
                session,
                event_type="rejected",
                proposal_id=decision.get("proposal_id"),
                client_intent_id=client_intent_id or None,
                payload={"decision": decision, "error": error_msg},
            )
            return False, error_msg, None

    async def _execute_swap_order(
        self,
        *,
        action: str,
        symbol: str,
        quantity: Optional[Any],
        current_price: Decimal,
        order_type: str,
        limit_price: Optional[Any],
        leverage: Decimal,
        strict_quantity: bool,
        client_intent_id: Optional[str],
        account_snapshot: LiveAccountSnapshot,
        stop_loss_price: Optional[Any] = None,
        take_profit_price: Optional[Any] = None,
    ) -> SwapOrderExecutionResult:
        effect, _, position_side = action.lower().partition("_")
        is_entry = effect in {"open", "add"}
        is_limit_order = order_type in {"limit", "post_only"}
        limit_px_dec = _dec(limit_price, "0") if limit_price is not None else None
        if is_limit_order and (limit_px_dec is None or limit_px_dec <= 0):
            raise ValueError("限价单必须提供有效 limit_price")

        ref_price = limit_px_dec if (is_limit_order and limit_px_dec) else current_price
        strategy_config = self.agent.strategy_config or {}
        policy = HardRiskPolicy.from_strategy_config(strategy_config)

        exact_contracts: Optional[Decimal] = None
        if effect == "close":
            # 全平时直接读取当前实际持仓张数，杜绝残余粉尘仓位且不受 min/max 金额拦截
            pos_dict = account_snapshot.get_position(symbol, side=position_side)
            if pos_dict and _dec(pos_dict.get("contracts"), "0") > 0:
                exact_contracts = _dec(pos_dict.get("contracts"))
            base_qty = _dec(quantity, "0")
            if base_qty <= 0 and pos_dict:
                base_qty = _dec(pos_dict.get("quantity", pos_dict.get("pos", 0)))
        elif effect == "reduce":
            base_qty = _dec(quantity, "0")
            if base_qty <= 0:
                pos_dict = account_snapshot.get_position(symbol, side=position_side)
                if pos_dict:
                    ratio = _dec(strategy_config.get("reducePositionRatio", 50), "50") / Decimal("100")
                    base_qty = _dec(pos_dict.get("quantity", pos_dict.get("pos", 0))) * ratio
            if base_qty <= 0:
                raise ValueError("减仓数量必须为正数")
        else:
            # 仅对 open / add 校验名义上下限，严禁误拦 reduce / close
            min_notional = policy.min_order_notional if strict_quantity else _dec(
                strategy_config.get("minOrderAmount", 10), "10"
            )
            if strict_quantity:
                max_notional = policy.max_order_notional
            else:
                raw_max_order = strategy_config.get("maxOrderAmount")
                max_notional = (
                    _dec(raw_max_order, "0") * max(Decimal("1"), leverage)
                    if raw_max_order is not None and _dec(raw_max_order, "0") > 0
                    else None
                )
            base_qty = _dec(quantity, "0")
            if base_qty > 0:
                notional = base_qty * ref_price
            else:
                notional = min_notional
                base_qty = notional / ref_price
            if strict_quantity:
                # 留极小浮点容差（1e-6）避免 float 往返边界误报
                below_min = notional < min_notional * Decimal("0.999999")
                above_max = max_notional is not None and notional > max_notional * Decimal("1.000001")
                if below_min or above_max:
                    upper_str = format_decimal(max_notional) if max_notional is not None else "∞"
                    raise ValueError(
                        f"RiskKernel 批准数量与执行限额不一致: {format_decimal(notional)} not in "
                        f"[{format_decimal(min_notional)}, {upper_str}]"
                    )
            else:
                clamped = max(min_notional, min(max_notional, notional) if max_notional is not None else notional)
                base_qty = clamped / ref_price

        approved_leverage = max(Decimal("1"), min(leverage, policy.max_leverage))
        # 若本次入场前实际调整了杠杆，且账户存在在途挂单，降杠杆会瞬间放大旧挂单冻结保证金；
        # 此时立刻刷新真实可用余额并按安全余量自动缩量（或明确拒绝），避免盲撞 OKX [51008]。
        if is_entry and hasattr(self.adapter, "ensure_leverage"):
            leverage_changed = bool(
                await self.adapter.ensure_leverage(
                    symbol=symbol,
                    leverage=approved_leverage,
                    margin_mode=self.margin_mode,
                    position_side=position_side,
                )
            )
            if (
                leverage_changed
                and account_snapshot.pending_orders
                and hasattr(self.adapter, "get_account_balance_summary")
            ):
                try:
                    fresh_equity, fresh_avail, _ = await self.adapter.get_account_balance_summary()
                except Exception as bal_exc:
                    logger.warning(
                        f"[LiveTradingExecutor] {symbol} 杠杆变更后刷新可用余额失败，继续按原数量提交: {bal_exc}"
                    )
                else:
                    old_avail = account_snapshot.available_balance
                    account_snapshot.available_balance = fresh_avail
                    if fresh_equity > 0:
                        account_snapshot.equity = fresh_equity
                    required_margin = (base_qty * ref_price) / approved_leverage
                    safe_avail_margin = max(Decimal("0"), fresh_avail) * Decimal("0.95")
                    if required_margin > safe_avail_margin:
                        affordable_notional = safe_avail_margin * approved_leverage
                        if affordable_notional < min_notional:
                            raise ValueError(
                                f"调整杠杆至 {format_decimal(approved_leverage)}x 后可用余额由 "
                                f"{format_decimal(old_avail)} 降至 {format_decimal(fresh_avail)} USDT"
                                f"（可能被账户内其他未撤挂单占用保证金），低于最小下单额 "
                                f"{format_decimal(min_notional)} USDT"
                            )
                        old_qty = base_qty
                        base_qty = affordable_notional / ref_price
                        logger.warning(
                            f"[LiveTradingExecutor] {symbol} 调整杠杆至 {format_decimal(approved_leverage)}x 后"
                            f"可用余额由 {format_decimal(old_avail)} 降至 {format_decimal(fresh_avail)} USDT，"
                            f"自动缩量以避免 [51008]: {format_decimal(old_qty)} -> {format_decimal(base_qty)}"
                        )

        sl_dec = _dec(stop_loss_price, "0") if (is_entry and is_limit_order and stop_loss_price) else None
        tp_dec = _dec(take_profit_price, "0") if (is_entry and is_limit_order and take_profit_price) else None
        place_kwargs: Dict[str, Any] = {
            "action": action,
            "symbol": symbol,
            "base_quantity": base_qty,
            "order_type": order_type,
            "limit_price": limit_px_dec,
            "leverage": approved_leverage,
            "margin_mode": self.margin_mode,
            "client_intent_id": client_intent_id,
            "exact_contracts": exact_contracts,
        }
        if sl_dec is not None and sl_dec > 0:
            place_kwargs["stop_loss_price"] = sl_dec
        if tp_dec is not None and tp_dec > 0:
            place_kwargs["take_profit_price"] = tp_dec
        return await self.adapter.place_swap_order(**place_kwargs)

    async def _place_order(
        self,
        action: str,
        symbol: str,
        quantity: Optional[float],
        current_price: float,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        leverage: float = 1.0,
        strict_quantity: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """兼容旧单测及调用方的薄包装，委托至 _execute_swap_order。"""
        empty_snapshot = LiveAccountSnapshot(
            timestamp=_utc_now(),
            prices={to_canonical_symbol(symbol): _dec(current_price)},
            equity=Decimal("0"),
            available_balance=Decimal("0"),
            positions=[],
        )
        res = await self._execute_swap_order(
            action=action,
            symbol=to_canonical_symbol(symbol),
            quantity=quantity,
            current_price=_dec(current_price),
            order_type=order_type,
            limit_price=limit_price,
            leverage=_dec(leverage, "1"),
            strict_quantity=strict_quantity,
            client_intent_id=None,
            account_snapshot=empty_snapshot,
        )
        return res.to_dict()

    async def _attach_protective_stop_or_emergency_close(
        self,
        *,
        session: AsyncSession,
        symbol: str,
        position_side: str,
        executed_contracts: Decimal,
        decision: Dict[str, Any],
    ) -> Tuple[Optional[Any], Optional[str]]:
        plan = decision.get("trade_plan") if isinstance(decision.get("trade_plan"), dict) else {}
        stop_loss = _dec(decision.get("stop_loss_price") or plan.get("stop_loss_price"), "0")
        take_profit_raw = decision.get("take_profit_price") or plan.get("take_profit_price")
        take_profit = _dec(take_profit_raw, "0") if take_profit_raw else None
        tp1_raw = plan.get("tp1_price")
        tp2_raw = plan.get("tp2_price")
        tp3_raw = plan.get("tp3_price")
        tp1_price = _dec(tp1_raw, "0") if tp1_raw else None
        tp2_price = _dec(tp2_raw, "0") if tp2_raw else None
        tp3_price = _dec(tp3_raw, "0") if tp3_raw else None
        tp1_close_ratio = float(plan.get("tp1_close_ratio") or 0.5)
        move_sl_to_be = bool(plan.get("move_sl_to_breakeven_on_tp1", True))
        if stop_loss <= 0:
            return None, None

        # 查询最新持仓总张数与成交均价（兼容 add 加仓后的总仓位）
        total_contracts = executed_contracts
        pos_entry_price = Decimal("0")
        pos_base_qty = Decimal("0")
        try:
            positions = await self.adapter.get_swap_positions([symbol])
            for pos in positions:
                if pos.side == position_side and pos.contracts > 0:
                    total_contracts = pos.contracts
                    pos_entry_price = pos.entry_price
                    pos_base_qty = getattr(pos, "base_quantity", None) or getattr(pos, "quantity", Decimal("0")) or Decimal("0")
                    break
        except Exception as exc:
            logger.warning(f"[LiveTradingExecutor] 挂止损前刷新 {symbol} 持仓失败，改用本次成交张数: {exc}")

        key = _position_key(symbol, position_side)
        old_meta = self._positions_meta.get(key) or {}
        old_algo_ids: List[str] = []
        for aid in list(old_meta.get("algo_ids") or []) + ([old_meta["algo_id"]] if old_meta.get("algo_id") else []):
            if aid and str(aid) not in old_algo_ids:
                old_algo_ids.append(str(aid))

        client_key = f"{self.agent.id}:{symbol}:{position_side}:{decision.get('client_intent_id') or uuid4().hex[:8]}"
        # 三梯队止盈（tp3_price 存在）时由交易所原生托管全仓 SL + 最终 TP3，TP1/TP2 分批减仓由 PlaybookWatcher 精准触发并同步刷新剩余止损
        can_try_split = (
            tp1_price is not None
            and tp2_price is not None
            and tp1_price > 0
            and tp2_price > 0
            and not (tp3_price is not None and tp3_price > 0)
            and hasattr(self.adapter, "replace_split_protective_algo_orders")
        )

        try:
            split_info: Optional[Dict[str, Any]] = None
            if can_try_split:
                split_info = await self.adapter.replace_split_protective_algo_orders(
                    symbol=symbol,
                    position_side=position_side,
                    contracts=total_contracts,
                    margin_mode=self.margin_mode,
                    stop_loss_price=stop_loss,
                    tp1_price=tp1_price,
                    tp2_price=tp2_price,
                    tp1_close_ratio=tp1_close_ratio,
                    old_algo_ids=old_algo_ids,
                    client_key=client_key,
                )
                protective = split_info["primary"]
            else:
                protective = await self.adapter.replace_protective_algo_orders(
                    symbol=symbol,
                    position_side=position_side,
                    contracts=total_contracts,
                    margin_mode=self.margin_mode,
                    stop_loss_price=stop_loss,
                    take_profit_price=take_profit if (take_profit and take_profit > 0) else None,
                    old_algo_ids=old_algo_ids,
                    client_key=client_key,
                )

            is_native_split = bool(split_info and split_info.get("split"))
            breakeven_sl_val: Optional[float] = None
            if move_sl_to_be and pos_entry_price > 0:
                buf = Decimal("1.0012") if position_side == "long" else Decimal("0.9988")
                breakeven_sl_val = round(float(pos_entry_price * buf), 6)

            # 防止浮盈滚仓已锁利润止损被后续 TP1 保本逻辑反向放松
            already_better_than_be = False
            if breakeven_sl_val is not None and protective.stop_loss_price:
                prot_sl_f = float(protective.stop_loss_price)
                already_better_than_be = (
                    (position_side == "long" and prot_sl_f >= breakeven_sl_val)
                    or (position_side == "short" and prot_sl_f <= breakeven_sl_val)
                )

            meta_record: Dict[str, Any] = {
                "symbol": symbol,
                "side": position_side,
                "stop_loss_price": float(protective.stop_loss_price),
                "take_profit_price": float(protective.take_profit_price) if protective.take_profit_price else None,
                "algo_id": protective.algo_id,
                "algo_ids": (
                    list(split_info.get("algo_ids") or [])
                    if split_info is not None
                    else ([protective.algo_id] if protective.algo_id else [])
                ),
                "algo_cl_ord_id": protective.algo_cl_ord_id,
                "native_split_tp": is_native_split,
                "tp1_price": float(split_info["tp1_price"]) if (is_native_split and split_info.get("tp1_price")) else (float(tp1_price) if tp1_price else None),
                "tp2_price": float(split_info["tp2_price"]) if (is_native_split and split_info.get("tp2_price")) else (float(tp2_price) if tp2_price else None),
                "tp3_price": float(tp3_price) if (tp3_price and tp3_price > 0) else None,
                "tp1_close_ratio": tp1_close_ratio,
                "move_sl_to_breakeven_on_tp1": move_sl_to_be,
                "breakeven_sl_price": breakeven_sl_val,
                "breakeven_moved": already_better_than_be,
                "tp1_natively_filled": False,
                "initial_contracts": float(total_contracts),
                "expected_remaining_contracts": float(split_info["tp2_contracts"]) if is_native_split else float(total_contracts),
                "position_avg_px": float(pos_entry_price) if pos_entry_price > 0 else None,
                "position_total_qty": float(pos_base_qty) if pos_base_qty > 0 else None,
                "thesis": decision.get("thesis") or plan.get("thesis"),
                "invalidation": decision.get("invalidation") or plan.get("invalidation"),
                "execution_role": decision.get("execution_role") or plan.get("execution_role") or "standalone",
                "client_intent_id": decision.get("client_intent_id"),
                "plan_id": decision.get("plan_id") or plan.get("plan_id"),
                "playbook_id": decision.get("playbook_id") or plan.get("playbook_id"),
                "playbook_version": decision.get("playbook_version") or plan.get("playbook_version"),
                "updated_at": _utc_now().isoformat(),
            }
            if is_native_split and split_info:
                if split_info.get("tp1_order") is not None:
                    meta_record["tp1_algo_id"] = split_info["tp1_order"].algo_id
                if split_info.get("tp2_order") is not None:
                    meta_record["tp2_algo_id"] = split_info["tp2_order"].algo_id
                logger.info(
                    f"[LiveTradingExecutor] {symbol}({position_side}) 已挂出交易所原生分批 OCO 保护单: "
                    f"TP1={meta_record['tp1_price']} ({split_info['tp1_contracts']}张), "
                    f"TP2={meta_record['tp2_price']} ({split_info['tp2_contracts']}张), "
                    f"SL={meta_record['stop_loss_price']}"
                )
            self._positions_meta[key] = meta_record
            return protective, None
        except Exception as sl_exc:
            logger.critical(
                f"[LiveTradingExecutor] {symbol}({position_side}) 保护性止损挂单失败，触发应急市价平仓并暂停 Agent: {sl_exc}"
            )
            close_results, close_errors = await self.adapter.close_all_positions(
                symbol, margin_mode=self.margin_mode
            )
            self._positions_meta.pop(key, None)
            await update_trading_agent_status(
                session=session,
                agent_id=self.agent.id,
                status=TradingAgentStatus.STOPPED,
            )
            err_detail = (
                f"保护性止损挂单失败({sl_exc})，已触发应急平仓并自动暂停 Agent"
                + (f"；应急平仓告警: {'; '.join(close_errors)}" if close_errors else "")
            )
            await create_agent_operation(
                session=session,
                agent_id=self.agent.id,
                operation_type=OperationType.CLOSE_LONG if position_side == "long" else OperationType.CLOSE_SHORT,
                symbol=symbol,
                side="sell" if position_side == "long" else "buy",
                reason=err_detail,
                result=OperationResult.FAILED if close_errors else OperationResult.SUCCESS,
                error_message=err_detail,
            )
            await self._record_execution_event(
                session,
                event_type="emergency_close",
                proposal_id=decision.get("proposal_id"),
                client_intent_id=decision.get("client_intent_id"),
                payload={
                    "slError": str(sl_exc),
                    "closeResults": [item.to_dict() for item in close_results],
                    "closeErrors": close_errors,
                },
            )
            return None, err_detail

    async def _cleanup_position_protection(self, symbol: str, position_side: str) -> None:
        key = _position_key(symbol, position_side)
        self._positions_meta.pop(key, None)
        try:
            await self.adapter.cancel_all_algo_orders(symbol, position_side=position_side)
        except Exception as exc:
            logger.warning(f"[LiveTradingExecutor] 平仓后清理 {symbol}({position_side}) 策略单失败: {exc}")

    async def _sync_reduced_position_protection(
        self,
        symbol: str,
        position_side: str,
        *,
        override_stop_loss: Optional[Decimal] = None,
        override_take_profit: Optional[Decimal] = None,
        raise_on_error: bool = False,
    ) -> None:
        key = _position_key(symbol, position_side)
        meta = dict(self._positions_meta.get(key) or {})
        effective_sl = (
            override_stop_loss
            if (override_stop_loss is not None and override_stop_loss > 0)
            else (_dec(meta.get("stop_loss_price"), "0") if meta.get("stop_loss_price") else Decimal("0"))
        )
        if effective_sl <= 0:
            return
        effective_tp = (
            override_take_profit
            if (override_take_profit is not None and override_take_profit > 0)
            else (_dec(meta.get("take_profit_price"), "0") if meta.get("take_profit_price") else None)
        )
        try:
            positions = await self.adapter.get_swap_positions([symbol])
            remaining = next((p for p in positions if p.side == position_side and p.contracts > 0), None)
            if remaining is None:
                await self._cleanup_position_protection(symbol, position_side)
                return
            old_ids: List[str] = []
            for aid in list(meta.get("algo_ids") or []) + ([meta["algo_id"]] if meta.get("algo_id") else []):
                if aid and str(aid) not in old_ids:
                    old_ids.append(str(aid))
            protective = await self.adapter.replace_protective_algo_orders(
                symbol=symbol,
                position_side=position_side,
                contracts=remaining.contracts,
                margin_mode=remaining.mgn_mode or self.margin_mode,
                stop_loss_price=effective_sl,
                take_profit_price=effective_tp if (effective_tp and effective_tp > 0) else None,
                old_algo_ids=old_ids,
            )
            meta["symbol"] = symbol
            meta["side"] = position_side
            meta["stop_loss_price"] = float(protective.stop_loss_price)
            if protective.take_profit_price:
                meta["take_profit_price"] = float(protective.take_profit_price)
            if override_stop_loss is not None and override_stop_loss > 0:
                meta["breakeven_moved"] = True
            meta["algo_id"] = protective.algo_id
            meta["algo_ids"] = [protective.algo_id] if protective.algo_id else []
            meta["native_split_tp"] = False
            meta["updated_at"] = _utc_now().isoformat()
            self._positions_meta[key] = meta
        except Exception as exc:
            logger.warning(f"[LiveTradingExecutor] 减仓后同步止损张数/保本止损失败({symbol} {position_side}): {exc}")
            if raise_on_error:
                raise

    async def _promote_filled_limit_orders(
        self,
        *,
        session: Optional[AsyncSession],
        norm_positions: List[Any],
        active_order_ids: set[str],
        algo_by_pos_key: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        """检测上轮挂出的限价入场单是否已成交，并自动补挂交易所侧保护性止损。"""
        pos_map = {_position_key(p.symbol, p.side): p for p in norm_positions}
        for order_id, meta in list(self._orders_meta.items()):
            if order_id in active_order_ids:
                continue
            sym = to_canonical_symbol(meta.get("symbol") or "")
            side = str(meta.get("position_side") or "").lower()
            key = _position_key(sym, side)
            pos = pos_map.get(key)
            if pos is not None and meta.get("stop_loss_price"):
                existing_meta = self._positions_meta.get(key) or {}
                existing_algos = algo_by_pos_key.get(key) or []
                need_sl = not existing_algos
                if need_sl:
                    try:
                        protective = await self.adapter.replace_protective_algo_orders(
                            symbol=sym,
                            position_side=side,
                            contracts=pos.contracts,
                            margin_mode=pos.mgn_mode or self.margin_mode,
                            stop_loss_price=_dec(meta["stop_loss_price"]),
                            take_profit_price=_dec(meta["take_profit_price"]) if meta.get("take_profit_price") else None,
                            old_algo_ids=[existing_meta["algo_id"]] if existing_meta.get("algo_id") else [],
                        )
                        self._positions_meta[key] = {
                            "symbol": sym,
                            "side": side,
                            "stop_loss_price": float(protective.stop_loss_price),
                            "take_profit_price": float(protective.take_profit_price) if protective.take_profit_price else None,
                            "algo_id": protective.algo_id,
                            "thesis": meta.get("thesis"),
                            "invalidation": meta.get("invalidation"),
                            "execution_role": meta.get("execution_role") or "standalone",
                            "client_intent_id": meta.get("client_intent_id"),
                            "updated_at": _utc_now().isoformat(),
                        }
                        if session is not None:
                            await self._record_execution_event(
                                session,
                                event_type="limit_fill_sl_attached",
                                exchange_order_id=order_id,
                                client_intent_id=meta.get("client_intent_id"),
                                payload={"protectiveOrder": protective.to_dict()},
                            )
                    except Exception as exc:
                        logger.error(
                            f"[LiveTradingExecutor] 限价单 {order_id} 成交后自动补挂止损失败: {exc}"
                        )
            self._orders_meta.pop(order_id, None)

    async def _reconcile_native_split_tp_breakeven(
        self,
        *,
        session: Optional[AsyncSession],
        norm_positions: List[Any],
        algo_by_pos_key: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        """巡检交易所原生分批 OCO 单：当检测到第一批 TP1 已由交易所成交（持仓张数缩减至余仓预期附近），
        自动将剩余仓位的保护单止损移至保本价（含手续费缓冲）并保留 TP2 目标。"""
        for pos in norm_positions:
            key = _position_key(pos.symbol, pos.side)
            meta = self._positions_meta.get(key)
            if not isinstance(meta, dict) or not meta.get("native_split_tp"):
                continue
            if meta.get("tp1_natively_filled"):
                continue

            expected_rem = _dec(meta.get("expected_remaining_contracts"), "0")
            init_contracts = _dec(meta.get("initial_contracts"), "0")
            if expected_rem <= 0 or init_contracts <= expected_rem:
                continue
            if pos.contracts > expected_rem * Decimal("1.05"):
                continue

            # 交易所已原生完成 TP1 减仓
            meta["tp1_natively_filled"] = True
            meta["native_tp1_filled_at"] = _utc_now().isoformat()
            logger.info(
                f"[LiveTradingExecutor] 检测到 {pos.symbol}({pos.side}) 交易所原生 TP1 已成交 "
                f"({init_contracts} -> {pos.contracts} 张)"
            )

            if meta.get("move_sl_to_breakeven_on_tp1", True) and not meta.get("breakeven_moved"):
                be_sl = _dec(meta.get("breakeven_sl_price"), "0")
                if be_sl <= 0 and pos.entry_price > 0:
                    buf = Decimal("1.0012") if pos.side == "long" else Decimal("0.9988")
                    be_sl = pos.entry_price * buf
                cur_sl = _dec(meta.get("stop_loss_price"), "0")
                mark_px = pos.mark_price if pos.mark_price > 0 else pos.entry_price
                be_is_better = (
                    be_sl > 0
                    and (
                        (pos.side == "long" and (cur_sl <= 0 or be_sl > cur_sl))
                        or (pos.side == "short" and (cur_sl <= 0 or be_sl < cur_sl))
                    )
                )
                be_safe_vs_mark = (
                    mark_px <= 0
                    or (pos.side == "long" and be_sl < mark_px)
                    or (pos.side == "short" and be_sl > mark_px)
                )
                if be_is_better and be_safe_vs_mark:
                    old_ids: List[str] = []
                    for aid in (
                        list(meta.get("algo_ids") or [])
                        + ([meta["algo_id"]] if meta.get("algo_id") else [])
                        + [str(a.get("algoId") or "") for a in (algo_by_pos_key.get(key) or [])]
                    ):
                        if aid and str(aid) not in old_ids:
                            old_ids.append(str(aid))
                    tp2_dec = (
                        _dec(meta.get("take_profit_price") or meta.get("tp2_price"), "0")
                        if meta.get("dynamic_tp2_trailing")
                        else _dec(meta.get("tp2_price") or meta.get("take_profit_price"), "0")
                    )
                    try:
                        protective = await self.adapter.replace_protective_algo_orders(
                            symbol=pos.symbol,
                            position_side=pos.side,
                            contracts=pos.contracts,
                            margin_mode=pos.mgn_mode or self.margin_mode,
                            stop_loss_price=be_sl,
                            take_profit_price=tp2_dec if tp2_dec > 0 else None,
                            old_algo_ids=old_ids,
                            client_key=f"{self.agent.id}:{pos.symbol}:{pos.side}:be:{uuid4().hex[:6]}",
                        )
                        meta["stop_loss_price"] = float(protective.stop_loss_price)
                        if protective.take_profit_price:
                            meta["take_profit_price"] = float(protective.take_profit_price)
                        meta["algo_id"] = protective.algo_id
                        meta["algo_ids"] = [protective.algo_id] if protective.algo_id else []
                        meta["breakeven_moved"] = True
                        meta["updated_at"] = _utc_now().isoformat()
                        algo_by_pos_key[key] = [
                            {
                                "algoId": protective.algo_id,
                                "slTriggerPx": format_decimal(protective.stop_loss_price),
                                "tpTriggerPx": format_decimal(protective.take_profit_price) if protective.take_profit_price else None,
                            }
                        ]
                        logger.info(
                            f"[LiveTradingExecutor] {pos.symbol}({pos.side}) 原生 TP1 成交后已自动将余仓({pos.contracts}张) "
                            f"止损移至保本价 {protective.stop_loss_price}"
                        )
                        if session is not None:
                            await self._record_execution_event(
                                session,
                                event_type="native_tp1_breakeven_synced",
                                exchange_order_id=protective.algo_id,
                                client_intent_id=meta.get("client_intent_id"),
                                payload={
                                    "symbol": pos.symbol,
                                    "side": pos.side,
                                    "remainingContracts": str(pos.contracts),
                                    "breakevenSl": str(protective.stop_loss_price),
                                    "tp2Price": str(protective.take_profit_price) if protective.take_profit_price else None,
                                },
                            )
                    except Exception as exc:
                        logger.warning(
                            f"[LiveTradingExecutor] {pos.symbol}({pos.side}) 原生 TP1 后移保本止损失败（保留原止损保护）: {exc}"
                        )
                elif be_is_better and not be_safe_vs_mark:
                    logger.warning(
                        f"[LiveTradingExecutor] {pos.symbol}({pos.side}) 原生 TP1 成交但当前标记价 {mark_px} "
                        f"已越过保本价 {be_sl}，跳过移保本避免触发即时市价强平"
                    )
            self._positions_meta[key] = meta

    async def _reconcile_unknown_intents(self, session: Optional[AsyncSession]) -> None:
        for key, info in list(self._unknown_intents.items()):
            cl_ord_id = info.get("cl_ord_id")
            inst_id = info.get("inst_id") or to_okx_swap_inst_id(info.get("symbol") or "")
            if not cl_ord_id:
                self._unknown_intents.pop(key, None)
                continue
            try:
                detail = await self.adapter.api.get_order(inst_id=inst_id, cl_ord_id=cl_ord_id)
                if detail and detail.get("ordId"):
                    self._submitted_intent_ids.add(str(info.get("client_intent_id") or key))
                    if session is not None:
                        await self._record_execution_event(
                            session,
                            event_type="reconciled",
                            client_intent_id=info.get("client_intent_id"),
                            exchange_order_id=str(detail.get("ordId")),
                            payload={"unknownIntent": info, "exchangeOrder": detail},
                        )
                    self._unknown_intents.pop(key, None)
            except Exception as exc:
                # 若交易所明确返回 51603(Order does not exist)，说明当时未受理，安全清除阻塞
                if "51603" in str(exc):
                    self._unknown_intents.pop(key, None)
                    logger.info(f"[LiveTradingExecutor] 对账确认超时意图 {key} 未被交易所受理，已解除阻塞")
                else:
                    logger.warning(f"[LiveTradingExecutor] 待对账订单 {key} 查询仍异常: {exc}")

    async def _hydrate_missing_orders_meta(
        self,
        *,
        session: Optional[AsyncSession],
        norm_orders: List[Any],
        cache_into_runtime: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """若活动挂单缺失 _orders_meta（如历史状态丢失/重启遗留），从本 Agent 操作日志与执行事件自愈回填元数据。"""
        if session is None or not norm_orders:
            return {}

        known_cl_ord_ids = {
            str(m.get("cl_ord_id"))
            for m in self._orders_meta.values()
            if isinstance(m, dict) and m.get("cl_ord_id")
        }
        missing_orders = [
            o
            for o in norm_orders
            if o.order_id
            and o.order_id not in self._orders_meta
            and (not o.cl_ord_id or o.cl_ord_id not in known_cl_ord_ids)
        ]
        if not missing_orders:
            return {}

        missing_oids = [str(o.order_id) for o in missing_orders]
        recovered: Dict[str, Dict[str, Any]] = {}
        try:
            op_rows = (
                await session.execute(
                    select(AgentOperationModel)
                    .where(
                        AgentOperationModel.agent_id == self.agent.id,
                        AgentOperationModel.order_id.in_(missing_oids),
                    )
                    .order_by(AgentOperationModel.created_at.desc())
                )
            ).scalars().all()
            op_by_oid: Dict[str, AgentOperationModel] = {}
            for op in op_rows:
                oid = str(op.order_id or "")
                if oid and oid not in op_by_oid:
                    op_by_oid[oid] = op

            ev_rows = (
                await session.execute(
                    select(TraderExecutionEventModel)
                    .where(
                        TraderExecutionEventModel.exchange_order_id.in_(missing_oids),
                        TraderExecutionEventModel.event_type.in_(["submitted", "reconciled"]),
                    )
                    .order_by(TraderExecutionEventModel.occurred_at.desc())
                )
            ).scalars().all()
            ev_by_oid: Dict[str, TraderExecutionEventModel] = {}
            for ev in ev_rows:
                oid = str(ev.exchange_order_id or "")
                if oid and oid not in ev_by_oid:
                    ev_by_oid[oid] = ev

            # 对仅在 execution_events 中出现且缺少 agent_id 标记的历史事件，核对 playbook_id 归属
            candidate_pb_ids = set()
            for oid, ev in ev_by_oid.items():
                if oid in op_by_oid:
                    continue
                payload = ev.payload_json if isinstance(ev.payload_json, dict) else {}
                if payload.get("agent_id") == self.agent.id:
                    continue
                dec = payload.get("decision") if isinstance(payload.get("decision"), dict) else {}
                pb_id = str(dec.get("playbook_id") or (dec.get("trade_plan") or {}).get("playbook_id") or "").strip()
                if pb_id:
                    candidate_pb_ids.add(pb_id)

            owned_pb_ids: set[str] = set()
            if candidate_pb_ids:
                from models.inner_models.trader_playbook_model import TraderPlaybookModel

                pb_rows = (
                    await session.execute(
                        select(TraderPlaybookModel.playbook_id).where(
                            TraderPlaybookModel.agent_id == self.agent.id,
                            TraderPlaybookModel.playbook_id.in_(list(candidate_pb_ids)),
                        )
                    )
                ).scalars().all()
                owned_pb_ids = {str(x) for x in pb_rows if x}

            for order in missing_orders:
                oid = str(order.order_id)
                op = op_by_oid.get(oid)
                ev = ev_by_oid.get(oid)
                payload = (ev.payload_json if (ev and isinstance(ev.payload_json, dict)) else {})
                dec = payload.get("decision") if isinstance(payload.get("decision"), dict) else {}
                trade_plan = dec.get("trade_plan") if isinstance(dec.get("trade_plan"), dict) else {}
                pb_id = str(dec.get("playbook_id") or trade_plan.get("playbook_id") or "").strip()

                belongs_to_agent = bool(
                    op is not None
                    or payload.get("agent_id") == self.agent.id
                    or (pb_id and pb_id in owned_pb_ids)
                )
                if not belongs_to_agent:
                    continue

                action = str(dec.get("action") or self._infer_order_action(order))
                _, _, pos_side = action.partition("_")
                if pos_side not in {"long", "short"}:
                    pos_side = str(getattr(order, "position_side", "") or "").lower()
                exec_role = str(dec.get("execution_role") or "").strip()
                source = dec.get("source")
                op_reason = str(getattr(op, "reason", "") or "")
                if not exec_role and ("CIO 计划预挂限价单" in op_reason or "[作战计划 v" in op_reason):
                    exec_role = "playbook_resting_limit"
                if not source and "[作战计划 v" in op_reason:
                    source = "playbook_cio"

                meta = {
                    "order_id": oid,
                    "client_intent_id": (ev.client_intent_id if ev else None) or order.client_intent_id,
                    "cl_ord_id": order.cl_ord_id,
                    "symbol": order.symbol,
                    "action": action,
                    "position_side": pos_side,
                    "execution_role": exec_role or "standalone",
                    "parent_intent_id": dec.get("parent_intent_id"),
                    "limit_price": str(dec.get("limit_price") or order.limit_price or ""),
                    "stop_loss_price": dec.get("stop_loss_price") or trade_plan.get("stop_loss_price"),
                    "take_profit_price": dec.get("take_profit_price") or trade_plan.get("take_profit_price"),
                    "leverage": dec.get("leverage"),
                    "created_at": (
                        ev.occurred_at.replace(tzinfo=timezone.utc).isoformat()
                        if (ev and ev.occurred_at)
                        else (
                            op.created_at.replace(tzinfo=timezone.utc).isoformat()
                            if (op and op.created_at)
                            else None
                        )
                    ),
                    "expires_at": dec.get("expires_at"),
                    "thesis": dec.get("thesis") or trade_plan.get("thesis"),
                    "invalidation": dec.get("invalidation") or trade_plan.get("invalidation"),
                    "plan_id": dec.get("plan_id") or trade_plan.get("plan_id"),
                    "playbook_id": pb_id or None,
                    "playbook_version": dec.get("playbook_version") or trade_plan.get("playbook_version"),
                    "source": source,
                }
                recovered[oid] = meta
                if cache_into_runtime:
                    self._orders_meta[oid] = meta
        except Exception as exc:
            logger.debug(f"[LiveTradingExecutor] 自愈回填活动挂单元数据跳过: {exc}")
        return recovered

    @staticmethod
    def _check_auto_cancel_order(
        *,
        odict: Dict[str, Any],
        meta: Dict[str, Any],
        now: datetime,
        active_pos_keys: set[str],
        active_order_ids: set[str],
    ) -> Optional[str]:
        expires_at = _parse_iso_utc(meta.get("expires_at"))
        if expires_at is not None and now >= expires_at:
            return f"限价挂单已超过有效期 {expires_at.isoformat()}"
        if str(meta.get("execution_role") or "") == "pullback_add":
            sym = to_canonical_symbol(odict.get("symbol") or "")
            side = str(odict.get("position_side") or "").lower()
            if _position_key(sym, side) not in active_pos_keys:
                return "主仓已不存在，自动撤销孤儿 pullback_add 挂单"
        return None

    @staticmethod
    def _index_algo_orders(algo_orders: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        indexed: Dict[str, List[Dict[str, Any]]] = {}
        for algo in algo_orders or []:
            inst_id = str(algo.get("instId") or "")
            if not inst_id:
                continue
            sym = to_canonical_symbol(inst_id)
            pos_side = str(algo.get("posSide") or "").lower()
            if pos_side not in {"long", "short"}:
                # net 模式下卖出平多、买入平空
                pos_side = "long" if str(algo.get("side") or "").lower() == "sell" else "short"
            indexed.setdefault(_position_key(sym, pos_side), []).append(algo)
        return indexed

    @staticmethod
    def _infer_order_action(order: Any) -> str:
        side = str(getattr(order, "side", "")).lower()
        pos_side = str(getattr(order, "position_side", "")).lower()
        reduce_only = bool(getattr(order, "reduce_only", False))
        if reduce_only:
            return f"reduce_{pos_side}" if pos_side in {"long", "short"} else ("reduce_long" if side == "sell" else "reduce_short")
        if pos_side == "long":
            return "open_long" if side == "buy" else "close_long"
        if pos_side == "short":
            return "open_short" if side == "sell" else "close_short"
        return "open_long" if side == "buy" else "open_short"

    # ==================== 幂等检查、收益记录与应急平仓 ====================

    async def _intent_already_submitted(
        self, session: AsyncSession, client_intent_id: str
    ) -> bool:
        result = await session.execute(
            select(TraderExecutionEventModel.id).where(
                TraderExecutionEventModel.client_intent_id == client_intent_id,
                TraderExecutionEventModel.event_type.in_(["submitted", "reconciled", "unknown_pending"]),
            ).limit(1)
        )
        return result.scalar_one_or_none() is not None

    @staticmethod
    async def _record_execution_event(
        session: AsyncSession,
        *,
        event_type: str,
        payload: Dict[str, Any],
        proposal_id: Optional[str] = None,
        client_intent_id: Optional[str] = None,
        exchange_order_id: Optional[str] = None,
    ) -> None:
        session.add(TraderExecutionEventModel(
            id=str(uuid4()),
            proposal_id=proposal_id,
            client_intent_id=client_intent_id[:128] if client_intent_id else None,
            exchange_order_id=exchange_order_id,
            event_type=event_type,
            payload_json=payload,
            occurred_at=_utc_now().replace(tzinfo=None),
        ))
        await session.flush()

    async def record_profit(
        self,
        session: AsyncSession,
        account_snapshot: LiveAccountSnapshot,
    ) -> None:
        """记录收益变化（持久化 initial_equity / last_equity / peak_equity）"""
        await self.load_runtime_state(session)
        current_equity = account_snapshot.equity
        if self._initial_equity is None:
            self._initial_equity = current_equity
            self._last_equity = current_equity
            self._peak_equity = current_equity
            total_upl, upl_rate = calc_unrealized_summary(account_snapshot.positions)
            await create_agent_profit_record(
                session=session,
                agent_id=self.agent.id,
                record_time=account_snapshot.timestamp.replace(tzinfo=None),
                value="0",
                cumulative="0",
                equity=str(current_equity),
                unrealized_pnl=str(total_upl),
                unrealized_pnl_rate=str(upl_rate),
            )
            await self.save_runtime_state(session)
            return

        prev_equity = self._last_equity if self._last_equity is not None else current_equity
        raw_delta = current_equity - prev_equity

        # 空仓且近期无任何交易动作时的巨幅权益跳变（>=30% 且 >=500 USDT）判定为账户出入金/子账户划转，自动除权平移基线避免伪造爆仓亏损
        is_capital_transfer = False
        if (
            not account_snapshot.positions
            and not self._positions_meta
            and prev_equity > 0
            and abs(raw_delta) >= max(Decimal("500"), prev_equity * Decimal("0.30"))
        ):
            try:
                cutoff = _utc_now().replace(tzinfo=None) - timedelta(hours=2)
                recent_trade_q = select(AgentOperationModel.id).where(
                    AgentOperationModel.agent_id == self.agent.id,
                    AgentOperationModel.created_at >= cutoff,
                    AgentOperationModel.type.in_([
                        OperationType.OPEN_LONG,
                        OperationType.OPEN_SHORT,
                        OperationType.CLOSE_LONG,
                        OperationType.CLOSE_SHORT,
                        OperationType.ADJUST,
                    ]),
                ).limit(1)
                has_recent_trade = (await session.execute(recent_trade_q)).scalar_one_or_none() is not None
            except Exception:
                has_recent_trade = False

            if not has_recent_trade:
                is_capital_transfer = True
                self._initial_equity = max(Decimal("0"), self._initial_equity + raw_delta)
                shifted_peak = (self._peak_equity + raw_delta) if self._peak_equity is not None else current_equity
                self._peak_equity = max(current_equity, shifted_peak)
                if self._peak_realized_equity is not None:
                    self._peak_realized_equity = max(Decimal("0"), self._peak_realized_equity + raw_delta)
                logger.info(
                    f"[LiveTradingExecutor] 检测到空仓资金划转 ({prev_equity} -> {current_equity})，"
                    f"自动除权平移 initial_equity={self._initial_equity}"
                )

        if self._peak_equity is None or current_equity > self._peak_equity:
            self._peak_equity = current_equity

        period_profit = Decimal("0") if is_capital_transfer else raw_delta
        cumulative_profit = current_equity - self._initial_equity
        total_upl, upl_rate = calc_unrealized_summary(account_snapshot.positions)
        realized_eq_now = current_equity - total_upl
        if self._peak_realized_equity is None or realized_eq_now > self._peak_realized_equity:
            self._peak_realized_equity = realized_eq_now

        await create_agent_profit_record(
            session=session,
            agent_id=self.agent.id,
            record_time=account_snapshot.timestamp.replace(tzinfo=None),
            value=str(period_profit),
            cumulative=str(cumulative_profit),
            equity=str(current_equity),
            unrealized_pnl=str(total_upl),
            unrealized_pnl_rate=str(upl_rate),
        )

        self._last_equity = current_equity
        await self.save_runtime_state(session)
        logger.debug(
            f"[LiveTradingExecutor] 收益记录: unrealized={total_upl} ({upl_rate}%), equity={current_equity}"
        )

    async def cancel_agent_entry_pending_orders(
        self,
        session: Optional[AsyncSession] = None,
        *,
        symbols: Optional[List[str]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """仅撤销本 Agent 托管的在途普通入场挂单。

        严格排除：
        - 止盈止损策略委托（algo orders）
        - 只减仓挂单（reduce_only）
        - 用户手动挂单或其他 Agent 的挂单
        """
        import copy

        await self.load_runtime_state(session)
        raw_symbols = symbols if symbols is not None else ((self.agent.strategy_config or {}).get("symbols") or [])
        canonical_symbols = [to_canonical_symbol(str(s)) for s in raw_symbols if s]

        norm_orders = await self.adapter.get_pending_orders(canonical_symbols or None)
        hydrated = await self._hydrate_missing_orders_meta(
            session=session,
            norm_orders=norm_orders,
            cache_into_runtime=False,
        )

        latest_playbook_row = None
        playbook_order_ids: set[str] = set()
        if session is not None:
            try:
                from sqlalchemy import desc
                from models.inner_models.trader_playbook_model import TraderPlaybookModel

                pb_res = await session.execute(
                    select(TraderPlaybookModel)
                    .where(TraderPlaybookModel.agent_id == self.agent.id)
                    .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
                    .limit(1)
                )
                latest_playbook_row = pb_res.scalar_one_or_none()
                if latest_playbook_row is not None and isinstance(latest_playbook_row.playbook_json, dict):
                    for plan in latest_playbook_row.playbook_json.get("action_plans") or []:
                        if isinstance(plan, dict) and plan.get("resting_order_id"):
                            playbook_order_ids.add(str(plan["resting_order_id"]))
            except Exception as pb_exc:
                logger.warning(f"[LiveTradingExecutor] 查询 Agent {self.agent.id} 最新 Playbook 挂单失败: {pb_exc}")

        known_cl_ord_ids = {
            str(m.get("cl_ord_id"))
            for m in self._orders_meta.values()
            if isinstance(m, dict) and m.get("cl_ord_id")
        }

        cancelled_items: List[Dict[str, Any]] = []
        cancelled_ids: set[str] = set()
        cancel_errors: List[str] = []
        active_order_ids = {str(o.order_id) for o in norm_orders if o.order_id}

        for order in norm_orders:
            oid = str(order.order_id or "")
            if not oid or getattr(order, "reduce_only", False):
                continue
            is_owned = bool(
                oid in self._orders_meta
                or (order.cl_ord_id and str(order.cl_ord_id) in known_cl_ord_ids)
                or oid in hydrated
                or oid in playbook_order_ids
            )
            if not is_owned:
                continue
            try:
                cancel_res = await self.adapter.cancel_order(order.symbol, oid)
                self._orders_meta.pop(oid, None)
                cancelled_ids.add(oid)
                item = {
                    "order_id": oid,
                    "orderId": oid,
                    "symbol": order.symbol,
                    "raw": cancel_res,
                }
                cancelled_items.append(item)
                if session is not None:
                    await create_agent_operation(
                        session=session,
                        agent_id=self.agent.id,
                        operation_type=OperationType.CANCEL_ORDER,
                        symbol=order.symbol,
                        reason="Agent 停止，自动撤销本 Agent 在途入场挂单",
                        result=OperationResult.SUCCESS,
                        order_id=oid,
                    )
                    await self._record_execution_event(
                        session,
                        event_type="cancelled",
                        exchange_order_id=oid,
                        payload={
                            "agent_id": self.agent.id,
                            "reason": "agent_stopped_cleanup",
                            "symbol": order.symbol,
                            "result": cancel_res,
                        },
                    )
            except Exception as cancel_exc:
                err_msg = f"撤销挂单 {oid}({order.symbol}) 失败: {cancel_exc}"
                logger.warning(f"[LiveTradingExecutor] {err_msg}")
                cancel_errors.append(err_msg)

        for oid in list(self._orders_meta.keys()):
            if str(oid) not in active_order_ids or str(oid) in cancelled_ids:
                self._orders_meta.pop(oid, None)
        await self.save_runtime_state(session)

        if (
            latest_playbook_row is not None
            and cancelled_ids
            and isinstance(latest_playbook_row.playbook_json, dict)
        ):
            pb_payload = copy.deepcopy(latest_playbook_row.playbook_json)
            pb_changed = False
            for plan in pb_payload.get("action_plans") or []:
                if not isinstance(plan, dict):
                    continue
                resting_oid = str(plan.get("resting_order_id") or "")
                if resting_oid and resting_oid in cancelled_ids:
                    if plan.get("status") == "order_resting":
                        plan["status"] = "watching"
                    plan["resting_order_id"] = None
                    plan["resting_order_price"] = None
                    plan["resting_order_quantity"] = None
                    plan["resting_order_placed_at"] = None
                    plan["status_reason"] = "Agent 停止，已自动撤销在途预挂单"
                    pb_changed = True
            if pb_changed and session is not None:
                latest_playbook_row.playbook_json = pb_payload
                latest_playbook_row.updated_at = _utc_now().replace(tzinfo=None)
                await session.flush()

        return cancelled_items, cancel_errors

    async def cancel_all_pending_orders(self, symbol: str) -> List[Dict[str, Any]]:
        """撤销指定交易对的所有未成交普通挂单与策略委托"""
        cancelled = await self.adapter.cancel_all_orders(symbol)
        await self.adapter.cancel_all_algo_orders(symbol)
        canonical = to_canonical_symbol(symbol)
        for oid, meta in list(self._orders_meta.items()):
            if to_canonical_symbol(meta.get("symbol") or "") == canonical:
                self._orders_meta.pop(oid, None)
        return cancelled

    async def close_all_positions(self, symbol: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        """平掉指定交易对的所有合约持仓，返回 (平仓结果列表, 错误列表)。"""
        results, errors = await self.adapter.close_all_positions(
            symbol, margin_mode=self.margin_mode
        )
        canonical = to_canonical_symbol(symbol)
        for key in list(self._positions_meta.keys()):
            if key.startswith(f"{canonical}:"):
                self._positions_meta.pop(key, None)
        return [item.to_dict() for item in results], errors

    @staticmethod
    def _normalize_symbol(symbol: str) -> str:
        return to_okx_swap_inst_id(symbol)


async def create_live_executor(
    session: AsyncSession,
    agent: TradingAgentModel,
    is_sandbox: Optional[bool] = None,
    *,
    allow_read_only: bool = False,
) -> LiveTradingExecutor:
    """创建实盘执行器的工厂函数。"""
    if not agent.exchange_account_id:
        raise ValueError("Agent 未绑定交易所账户")

    exchange_account = await get_exchange_account_by_id(session, agent.exchange_account_id)
    if not exchange_account:
        raise ValueError(f"交易所账户不存在: {agent.exchange_account_id}")
    if exchange_account.user_id != agent.user_id:
        raise ValueError("交易所账户不属于当前 Agent 用户")
    from app.v1.services.query_contracts import resolve_account_is_sandbox
    effective_sandbox = resolve_account_is_sandbox(exchange_account, fallback=is_sandbox)

    return LiveTradingExecutor(
        agent=agent,
        exchange_account=exchange_account,
        is_sandbox=effective_sandbox,
        allow_read_only=allow_read_only,
    )
