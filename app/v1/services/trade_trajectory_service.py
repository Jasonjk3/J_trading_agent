#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易轨迹与复盘服务（实盘账户）
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from loguru import logger
from sqlalchemy import and_, asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import (
    get_exchange_account_by_id_and_user,
    get_exchange_accounts,
)
from app.v1.services.exchange_account_service import ExchangeAccountService
from app.v1.services.query_contracts import resolve_account_is_sandbox
from app.v1.services.trade_trajectory_analytics import (
    PERIODIC_MARKDOWN_TEMPLATES,
    build_attribution_report,
    build_periodic_workspace_stats,
    build_trade_episodes,
    choose_replay_interval,
    compute_episodes_summary,
    resolve_period_window,
)
from models.inner_models.exchange_account_model import (
    BindStatus,
    ExchangeAccountModel,
    ExchangeCode,
)
from models.inner_models.trade_trajectory_model import (
    AccountTradeRecordModel,
    PeriodicReviewModel,
    ReviewEmotion,
    ReviewPeriodType,
    TradeAction,
    TradeReviewModel,
    TradeSource,
)
from models.inner_models.trader_state_model import (
    TraderExecutionEventModel,
    TraderOrderProposalModel,
    TraderTurnModel,
)
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    OperationResult,
    OperationType,
    TradingAgentModel,
)


DEFAULT_SYNC_INST_TYPES = ["SWAP", "SPOT", "FUTURES", "MARGIN"]

EMOTION_PRESETS = [
    {"value": ReviewEmotion.CALM.value, "label": "冷静客观", "tone": "positive"},
    {"value": ReviewEmotion.CONFIDENT.value, "label": "笃定执行", "tone": "positive"},
    {"value": ReviewEmotion.FOMO.value, "label": "FOMO 追涨", "tone": "negative"},
    {"value": ReviewEmotion.ANXIOUS.value, "label": "紧张焦虑", "tone": "negative"},
    {"value": ReviewEmotion.FEARFUL.value, "label": "恐惧犹豫", "tone": "negative"},
    {"value": ReviewEmotion.GREEDY.value, "label": "贪婪恋战", "tone": "negative"},
    {"value": ReviewEmotion.REVENGE.value, "label": "报复性交易", "tone": "negative"},
]

POSITIVE_TAG_PRESETS = [
    "顺势交易",
    "计划内执行",
    "严格止损",
    "盈亏比达标",
    "耐心等待买点",
    "分批止盈",
    "仓位控制得当",
    "及时纠错",
]

NEGATIVE_TAG_PRESETS = [
    "逆势抄底/摸顶",
    "追涨杀跌",
    "未设止损",
    "扛单抱侥幸",
    "过早止盈卖飞",
    "重仓梭哈",
    "频繁交易",
    "临盘情绪干扰",
]

REVIEW_MARKDOWN_TEMPLATE = """### 1. 交易背景与入场逻辑
- 市场结构 / 趋势判断：
- 触发信号与入场位：
- 预设止损与目标位：

### 2. 持仓过程与实际演变
- 实际走势是否符合预期：
- 盘中是否有情绪波动或临时改动计划：

### 3. 核心结论
- 做得好的地方：
- 需要修正的错误：
"""


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    try:
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _format_decimal(val: Any) -> str:
    dec = _to_decimal(val)
    normalized = format(dec.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return "0" if normalized in ("", "-0") else normalized


def _parse_datetime(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            dt = datetime.fromisoformat(text[:-1] + "+00:00")
            return dt.astimezone().replace(tzinfo=None)
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            return dt.astimezone().replace(tzinfo=None)
        return dt
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None


def _parse_okx_timestamp(ts_raw: Any) -> datetime:
    if ts_raw is not None and str(ts_raw).strip() != "":
        try:
            ms = int(float(str(ts_raw).strip()))
            if ms > 10_000_000_000:
                return datetime.fromtimestamp(ms / 1000)
            return datetime.fromtimestamp(ms)
        except (TypeError, ValueError, OSError):
            pass
    return datetime.now()


def infer_trade_action(
    side: str,
    pos_side: Optional[str] = None,
    inst_type: Optional[str] = None,
    realized_pnl: Decimal = Decimal("0"),
) -> str:
    """将交易所成交方向与持仓方向标准化为交易动作。"""
    s = (side or "").strip().lower()
    p = (pos_side or "").strip().lower()
    it = (inst_type or "").strip().upper()

    if p == "long":
        return TradeAction.OPEN_LONG.value if s == "buy" else TradeAction.CLOSE_LONG.value
    if p == "short":
        return TradeAction.OPEN_SHORT.value if s == "sell" else TradeAction.CLOSE_SHORT.value

    if it in ("SWAP", "FUTURES"):
        if realized_pnl != Decimal("0"):
            return TradeAction.CLOSE_LONG.value if s == "sell" else TradeAction.CLOSE_SHORT.value
        return TradeAction.OPEN_LONG.value if s == "buy" else TradeAction.OPEN_SHORT.value

    return TradeAction.BUY.value if s == "buy" else TradeAction.SELL.value


def _canonical_symbol(symbol: Optional[str]) -> str:
    """统一不同来源的合约/现货标的命名（如 ETH-USDT-SWAP / ETHUSDT -> ETHUSDT）。"""
    raw = str(symbol or "").strip().upper()
    if not raw:
        return ""
    if raw.endswith("-SWAP"):
        raw = raw[:-5]
    return raw.replace("-", "").replace("/", "")


def _to_naive_local(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def normalize_okx_fill(
    account: ExchangeAccountModel,
    fill: Dict[str, Any],
    contract_size: Optional[Decimal] = None,
) -> Optional[Dict[str, Any]]:
    """把 OKX 单条 fill 原始数据标准化为落库字典。

    注意：OKX SWAP/FUTURES 成交明细中的 `fillSz` 单位为「张（contracts）」，
    传入对应合约的单张面值 `contract_size = ctVal * ctMult`（例如 ETH-USDT-SWAP=0.1 ETH/张、
    BTC-USDT-SWAP=0.01 BTC/张）后，会将 `quantity` 换算为标的币种数量，并据此计算真实名义成交额 `amount`。
    """
    if not isinstance(fill, dict):
        return None
    symbol = str(fill.get("instId") or "").strip()
    if not symbol:
        return None

    order_id = str(fill.get("ordId") or "").strip() or None
    ts_raw = fill.get("ts") or fill.get("fillTime")
    trade_id = str(fill.get("tradeId") or fill.get("billId") or "").strip()
    if not trade_id:
        trade_id = f"{order_id or symbol}_{ts_raw or uuid.uuid4().hex[:8]}"

    side = str(fill.get("side") or "buy").strip().lower()
    if side not in ("buy", "sell"):
        side = "buy"
    pos_side = str(fill.get("posSide") or "").strip().lower() or None
    inst_type = str(fill.get("instType") or "").strip().upper() or None
    exec_type = str(fill.get("execType") or "").strip().upper() or None

    price = _to_decimal(fill.get("fillPx"))
    raw_quantity = _to_decimal(fill.get("fillSz"))
    eff_contract_size: Optional[Decimal] = None
    if inst_type in ("SWAP", "FUTURES"):
        if contract_size is not None and contract_size > 0:
            eff_contract_size = contract_size
        elif fill.get("ctVal"):
            ct_val = _to_decimal(fill.get("ctVal"))
            ct_mult = _to_decimal(fill.get("ctMult"), "1")
            if ct_val > 0 and ct_mult > 0:
                eff_contract_size = ct_val * ct_mult

    if eff_contract_size is not None and raw_quantity > 0:
        quantity = (raw_quantity * eff_contract_size).quantize(Decimal("0.00000001"))
    else:
        quantity = raw_quantity
    amount = (price * quantity).quantize(Decimal("0.00000001")) if price > 0 and quantity > 0 else Decimal("0")
    fee = _to_decimal(fill.get("fee"))
    fee_ccy = str(fill.get("feeCcy") or "").strip() or None
    realized_pnl = _to_decimal(fill.get("fillPnl"))
    executed_at = _parse_okx_timestamp(ts_raw)
    action = infer_trade_action(side=side, pos_side=pos_side, inst_type=inst_type, realized_pnl=realized_pnl)

    return {
        "user_id": account.user_id,
        "exchange_account_id": account.id,
        "exchange": account.exchange.value if isinstance(account.exchange, ExchangeCode) else str(account.exchange),
        "external_trade_id": trade_id,
        "order_id": order_id,
        "inst_type": inst_type,
        "symbol": symbol,
        "side": side,
        "pos_side": pos_side,
        "action": action,
        "exec_type": exec_type,
        "price": price,
        "quantity": quantity,
        "amount": amount,
        "fee": fee,
        "fee_ccy": fee_ccy,
        "realized_pnl": realized_pnl,
        "executed_at": executed_at,
        "raw_payload": fill,
    }


def compute_trajectory_summary(
    records: Iterable[AccountTradeRecordModel],
    reviewed_trade_ids: set[str],
) -> Dict[str, Any]:
    """根据筛选后的全量轨迹计算 KPI 概览统计。"""
    total_trades = 0
    closed_trades = 0
    win_count = 0
    loss_count = 0
    gross_profit = Decimal("0")
    gross_loss = Decimal("0")
    total_realized_pnl = Decimal("0")
    total_fee = Decimal("0")
    reviewed_count = 0

    for rec in records:
        total_trades += 1
        pnl = _to_decimal(rec.realized_pnl)
        fee = _to_decimal(rec.fee)
        total_realized_pnl += pnl
        total_fee += abs(fee)

        if rec.id in reviewed_trade_ids:
            reviewed_count += 1

        is_close_action = rec.action in (TradeAction.CLOSE_LONG.value, TradeAction.CLOSE_SHORT.value)
        if pnl > 0:
            closed_trades += 1
            win_count += 1
            gross_profit += pnl
        elif pnl < 0:
            closed_trades += 1
            loss_count += 1
            gross_loss += abs(pnl)
        elif is_close_action:
            closed_trades += 1

    win_rate = round((win_count / closed_trades) * 100, 2) if closed_trades > 0 else 0.0
    if gross_loss > 0:
        profit_factor: Optional[float] = round(float(gross_profit / gross_loss), 2)
    elif gross_profit > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    review_rate = round((reviewed_count / total_trades) * 100, 1) if total_trades > 0 else 0.0

    return {
        "totalTrades": total_trades,
        "closedTrades": closed_trades,
        "winCount": win_count,
        "lossCount": loss_count,
        "winRate": win_rate,
        "profitFactor": profit_factor,
        "totalRealizedPnl": _format_decimal(total_realized_pnl),
        "totalFee": _format_decimal(total_fee),
        "reviewedCount": reviewed_count,
        "reviewCompletionRate": review_rate,
    }


class TradeTrajectoryService:
    """实盘交易轨迹与复盘服务"""

    def __init__(self) -> None:
        self._exchange_account_service = ExchangeAccountService()

    async def get_account_options(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        """获取当前用户的实盘账户选项及其轨迹统计。"""
        accounts = await get_exchange_accounts(session=session, user_id=user_id, limit=100)
        if not accounts:
            return []

        account_ids = [acc.id for acc in accounts]

        trade_stats_q = (
            select(
                AccountTradeRecordModel.exchange_account_id,
                func.count(AccountTradeRecordModel.id),
                func.max(AccountTradeRecordModel.synced_at),
                func.max(AccountTradeRecordModel.executed_at),
            )
            .where(
                and_(
                    AccountTradeRecordModel.user_id == user_id,
                    AccountTradeRecordModel.exchange_account_id.in_(account_ids),
                )
            )
            .group_by(AccountTradeRecordModel.exchange_account_id)
        )
        trade_stats_rows = (await session.execute(trade_stats_q)).all()
        trade_stats_map = {
            row[0]: {
                "tradeCount": int(row[1] or 0),
                "lastSyncedAt": row[2].isoformat() if row[2] else None,
                "lastTradeAt": row[3].isoformat() if row[3] else None,
            }
            for row in trade_stats_rows
        }

        review_stats_q = (
            select(
                AccountTradeRecordModel.exchange_account_id,
                func.count(TradeReviewModel.id),
            )
            .join(TradeReviewModel, TradeReviewModel.trade_record_id == AccountTradeRecordModel.id)
            .where(
                and_(
                    AccountTradeRecordModel.user_id == user_id,
                    AccountTradeRecordModel.exchange_account_id.in_(account_ids),
                )
            )
            .group_by(AccountTradeRecordModel.exchange_account_id)
        )
        review_stats_map = {
            row[0]: int(row[1] or 0)
            for row in (await session.execute(review_stats_q)).all()
        }

        agents_q = select(TradingAgentModel).where(
            and_(
                TradingAgentModel.user_id == user_id,
                TradingAgentModel.exchange_account_id.in_(account_ids),
            )
        )
        agents_by_account: Dict[str, List[Dict[str, str]]] = {}
        for agent in (await session.execute(agents_q)).scalars().all():
            if not agent.exchange_account_id:
                continue
            agents_by_account.setdefault(agent.exchange_account_id, []).append(
                {"id": agent.id, "name": agent.name}
            )

        result: List[Dict[str, Any]] = []
        for acc in accounts:
            stat = trade_stats_map.get(acc.id, {})
            exchange_str = acc.exchange.value if isinstance(acc.exchange, ExchangeCode) else str(acc.exchange)
            bind_str = acc.bind_status.value if isinstance(acc.bind_status, BindStatus) else str(acc.bind_status)
            result.append(
                {
                    "id": acc.id,
                    "exchange": exchange_str,
                    "remark": acc.remark or f"{exchange_str.upper()} 实盘账户",
                    "apiKeyMasked": acc.get_api_key_masked(),
                    "enabled": bool(acc.enabled),
                    "bindStatus": bind_str,
                    "readyForSync": bool(acc.enabled and bind_str == BindStatus.SUCCESS.value),
                    "tradeCount": stat.get("tradeCount", 0),
                    "reviewedCount": review_stats_map.get(acc.id, 0),
                    "lastSyncedAt": stat.get("lastSyncedAt"),
                    "lastTradeAt": stat.get("lastTradeAt"),
                    "linkedAgents": agents_by_account.get(acc.id, []),
                }
            )
        return result

    async def sync_exchange_trades(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        inst_types: Optional[List[str]] = None,
        include_archive: bool = True,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """从实盘交易所同步成交明细并落库，同时自动回链 Agent 决策。"""
        if account_id:
            account = await get_exchange_account_by_id_and_user(session, account_id, user_id)
            if not account:
                raise ValueError("未找到指定的实盘账户")
            if not account.enabled or account.bind_status != BindStatus.SUCCESS:
                raise ValueError("该实盘账户未启用或尚未完成连接校验，请先在交易所配置中验证")
            accounts = [account]
        else:
            accounts = await get_exchange_accounts(
                session=session,
                user_id=user_id,
                enabled=True,
                bind_status=BindStatus.SUCCESS,
                limit=50,
            )
            if not accounts:
                raise ValueError("未找到已启用且已验证的实盘账户，请先在「交易所配置」中绑定并校验账户")

        target_inst_types = inst_types or DEFAULT_SYNC_INST_TYPES
        warnings: List[str] = []
        fetched_count = 0
        inserted_count = 0
        updated_count = 0
        synced_accounts = 0
        now = datetime.now()

        for account in accounts:
            try:
                raw_fills, acc_warnings = await self._fetch_fills_from_exchange(
                    account=account,
                    inst_types=target_inst_types,
                    include_archive=include_archive,
                    limit=limit,
                )
                warnings.extend(acc_warnings)
                synced_accounts += 1
            except Exception as exc:
                logger.error("同步实盘账户 {} 成交失败: {}", account.id, exc)
                warnings.append(f"账户 {account.remark or account.id} 同步失败：{exc}")
                continue

            normalized_by_ext: Dict[str, Dict[str, Any]] = {}
            is_sandbox = resolve_account_is_sandbox(account)
            for raw in raw_fills:
                raw_inst_type = str(raw.get("instType") or "").strip().upper() if isinstance(raw, dict) else ""
                raw_symbol = str(raw.get("instId") or "").strip() if isinstance(raw, dict) else ""
                contract_size = (
                    self._get_cached_contract_size(is_sandbox, raw_inst_type, raw_symbol)
                    if raw_inst_type in ("SWAP", "FUTURES") and raw_symbol
                    else None
                )
                item = normalize_okx_fill(account, raw, contract_size=contract_size)
                if not item:
                    continue
                normalized_by_ext[item["external_trade_id"]] = item

            if not normalized_by_ext:
                continue

            fetched_count += len(normalized_by_ext)
            ins, upd = await self._upsert_account_fills(
                session=session,
                user_id=user_id,
                account_id=account.id,
                items=list(normalized_by_ext.values()),
                synced_at=now,
            )
            inserted_count += ins
            updated_count += upd

        await session.commit()

        return {
            "syncedAccounts": synced_accounts,
            "totalAccounts": len(accounts),
            "fetchedCount": fetched_count,
            "insertedCount": inserted_count,
            "updatedCount": updated_count,
            "syncedAt": now.isoformat(),
            "warnings": warnings,
        }

    async def _fetch_fills_from_exchange(
        self,
        account: ExchangeAccountModel,
        inst_types: List[str],
        include_archive: bool,
        limit: int,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """从对应交易所拉取成交明细。"""
        if account.exchange != ExchangeCode.OKX:
            raise ValueError(f"暂不支持交易所 {account.exchange} 的实盘成交同步")

        api_key = self._exchange_account_service.decrypt(account.api_key)
        api_secret = self._exchange_account_service.decrypt(account.api_secret)
        passphrase = self._exchange_account_service.decrypt(account.passphrase) if account.passphrase else None
        if not passphrase:
            raise ValueError("OKX 实盘账户缺少 Passphrase")

        from lib.okx.okx_api import ApiService

        client = ApiService(
            API_KEY=api_key,
            SECRET_KEY=api_secret,
            PASSPHRASE=passphrase,
            IS_SANDBOX=resolve_account_is_sandbox(account),
        )

        fills: List[Dict[str, Any]] = []
        warnings: List[str] = []

        # 1. 拉取近 3 天成交明细（不限 instType，一次拿全）
        try:
            recent = await client.get_fills(limit=limit)
            if isinstance(recent, list):
                fills.extend(recent)
        except Exception as exc:
            logger.warning("拉取 OKX 近3天成交失败 (account={}): {}", account.id, exc)
            warnings.append(f"近3天成交拉取异常：{exc}")

        # 2. 拉取近 3 个月历史成交（OKX 要求指定 instType）
        if include_archive:
            for inst_type in inst_types:
                try:
                    archived = await client.get_fills_history(inst_type=inst_type, limit=limit)
                    if isinstance(archived, list):
                        fills.extend(archived)
                except Exception as exc:
                    logger.warning("拉取 OKX 历史成交失败 (account={}, instType={}): {}", account.id, inst_type, exc)
                    warnings.append(f"{inst_type} 历史成交拉取跳过：{exc}")

        # 3. 预加载本次涉及的 SWAP / FUTURES 线性合约面值（ctVal * ctMult），避免张数被当作币数导致成交额放大 10x/100x
        is_sandbox = resolve_account_is_sandbox(account)
        derivative_types = {
            str(f.get("instType") or "").strip().upper()
            for f in fills
            if isinstance(f, dict) and str(f.get("instType") or "").strip().upper() in ("SWAP", "FUTURES")
        }
        for d_type in derivative_types:
            if self._is_contract_cache_fresh(is_sandbox, d_type):
                continue
            try:
                instruments = await client.get_instruments(inst_type=d_type)
                if isinstance(instruments, list):
                    self._update_contract_size_cache(is_sandbox, d_type, instruments)
            except Exception as exc:
                logger.warning("拉取 OKX 合约面值规格失败 (account={}, instType={}): {}", account.id, d_type, exc)

        return fills, warnings

    _contract_size_cache: Dict[Tuple[bool, str], Tuple[datetime, Dict[str, Decimal]]] = {}
    _CONTRACT_CACHE_TTL_SECONDS: int = 6 * 3600

    @classmethod
    def _is_contract_cache_fresh(cls, is_sandbox: bool, inst_type: str) -> bool:
        entry = cls._contract_size_cache.get((bool(is_sandbox), inst_type.upper()))
        if not entry:
            return False
        cached_at, mapping = entry
        return bool(mapping) and (datetime.now() - cached_at).total_seconds() < cls._CONTRACT_CACHE_TTL_SECONDS

    @classmethod
    def _update_contract_size_cache(
        cls,
        is_sandbox: bool,
        inst_type: str,
        instruments: List[Dict[str, Any]],
    ) -> None:
        mapping: Dict[str, Decimal] = {}
        for inst in instruments:
            if not isinstance(inst, dict):
                continue
            inst_id = str(inst.get("instId") or "").strip()
            if not inst_id:
                continue
            ct_type = str(inst.get("ctType") or "").strip().lower()
            ct_val_ccy = str(inst.get("ctValCcy") or "").strip().upper()
            # 仅对 USDT/币种计价的线性合约按 ctVal * ctMult 换算标的币种数量，避免误改币本位反向合约（ctVal 为 USD）
            if ct_type == "inverse" or ct_val_ccy == "USD":
                continue
            ct_val = _to_decimal(inst.get("ctVal"))
            ct_mult = _to_decimal(inst.get("ctMult"), "1")
            if ct_val > 0 and ct_mult > 0:
                mapping[inst_id] = ct_val * ct_mult
        if mapping:
            cls._contract_size_cache[(bool(is_sandbox), inst_type.upper())] = (datetime.now(), mapping)

    @classmethod
    def _get_cached_contract_size(cls, is_sandbox: bool, inst_type: str, inst_id: str) -> Optional[Decimal]:
        entry = cls._contract_size_cache.get((bool(is_sandbox), inst_type.upper()))
        if not entry:
            return None
        return entry[1].get(inst_id)

    async def _resolve_agent_links(
        self,
        session: AsyncSession,
        user_id: str,
        order_ids: List[str],
    ) -> Dict[str, Dict[str, Optional[str]]]:
        """根据交易所 order_id 批量回链 Agent 操作记录与 AI 交易员决策。"""
        clean_order_ids = [oid for oid in set(order_ids) if oid]
        if not clean_order_ids:
            return {}

        links: Dict[str, Dict[str, Optional[str]]] = {}

        # 1. 查当前用户的交易 Agent 列表
        user_agents_q = select(TradingAgentModel.id).where(TradingAgentModel.user_id == user_id)
        user_agent_ids = list((await session.execute(user_agents_q)).scalars().all())
        user_agent_id_set = set(user_agent_ids)
        if user_agent_ids:
            ops_q = (
                select(AgentOperationModel)
                .where(
                    and_(
                        AgentOperationModel.agent_id.in_(user_agent_ids),
                        AgentOperationModel.order_id.in_(clean_order_ids),
                    )
                )
                .order_by(desc(AgentOperationModel.created_at))
            )
            for op in (await session.execute(ops_q)).scalars().all():
                if op.order_id and op.order_id not in links:
                    links[op.order_id] = {
                        "agent_id": op.agent_id,
                        "agent_operation_id": op.id,
                        "decision_id": None,
                    }

        # 2. 查 TraderExecutionEventModel -> TraderOrderProposalModel 回链 decision_id 与 Playbook agent_id
        exec_q = (
            select(TraderExecutionEventModel)
            .where(TraderExecutionEventModel.exchange_order_id.in_(clean_order_ids))
            .order_by(desc(TraderExecutionEventModel.occurred_at))
        )
        exec_events = list((await session.execute(exec_q)).scalars().all())
        proposal_ids = list({ev.proposal_id for ev in exec_events if ev.proposal_id})
        proposal_map: Dict[str, TraderOrderProposalModel] = {}
        if proposal_ids:
            prop_q = select(TraderOrderProposalModel).where(
                TraderOrderProposalModel.proposal_id.in_(proposal_ids)
            )
            for prop in (await session.execute(prop_q)).scalars().all():
                proposal_map[prop.proposal_id] = prop

        for ev in exec_events:
            oid = ev.exchange_order_id
            if not oid:
                continue
            prop = proposal_map.get(ev.proposal_id or "")
            payload = ev.payload_json if isinstance(ev.payload_json, dict) else {}
            ev_agent_id = str(payload.get("agent_id") or "").strip() or None
            if ev_agent_id and user_agent_id_set and ev_agent_id not in user_agent_id_set:
                ev_agent_id = None
            if not prop and not ev_agent_id:
                continue
            entry = links.setdefault(
                oid,
                {"agent_id": None, "agent_operation_id": None, "decision_id": None},
            )
            if not entry["agent_id"] and ev_agent_id:
                entry["agent_id"] = ev_agent_id
            if prop and not entry["decision_id"]:
                entry["decision_id"] = prop.decision_id

        return links

    async def _resolve_closing_fill_agent_fallback(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        items: List[Dict[str, Any]],
        order_links: Dict[str, Dict[str, Optional[str]]],
    ) -> Dict[str, Dict[str, Optional[str]]]:
        """为交易所原生触发的平仓单（如 OCO 止损/分批止盈，其 ordId 不在 AgentOperationModel 中）回链归属 Agent。

        规则：仅对未命中 order_id 精确匹配的 close_long / close_short 成交生效；
        检查该账户绑定的 Agent 及账户历史开仓轨迹，若该标的同方向在平仓前最近一次开仓归属于某 Agent（且其后无更近的手工开仓），
        则归因于该 Agent。
        """
        unlinked_closes = [
            item
            for item in items
            if item.get("action") in (TradeAction.CLOSE_LONG.value, TradeAction.CLOSE_SHORT.value)
            and not order_links.get(item.get("order_id") or "")
        ]
        if not unlinked_closes:
            return {}

        bound_agents_q = select(TradingAgentModel.id).where(
            and_(
                TradingAgentModel.user_id == user_id,
                TradingAgentModel.exchange_account_id == account_id,
            )
        )
        bound_agent_ids = list((await session.execute(bound_agents_q)).scalars().all())
        if not bound_agent_ids:
            return {}
        bound_agent_set = set(bound_agent_ids)

        close_times = [_to_naive_local(i["executed_at"]) for i in unlinked_closes if i.get("executed_at")]
        if not close_times:
            return {}
        min_window = min(close_times) - timedelta(days=30)
        max_window = max(close_times) + timedelta(minutes=5)

        # (canonical_symbol, direction) -> list of (open_ts, is_agent, agent_id, decision_id)
        open_events: Dict[Tuple[str, str], List[Tuple[datetime, bool, Optional[str], Optional[str]]]] = {}

        # 1) 账户绑定 Agent 的开仓操作记录
        ops_q = (
            select(AgentOperationModel)
            .where(
                and_(
                    AgentOperationModel.agent_id.in_(bound_agent_ids),
                    AgentOperationModel.type.in_([OperationType.OPEN_LONG, OperationType.OPEN_SHORT]),
                    AgentOperationModel.created_at >= min_window,
                    AgentOperationModel.created_at <= max_window,
                )
            )
            .order_by(asc(AgentOperationModel.created_at))
        )
        for op in (await session.execute(ops_q)).scalars().all():
            if op.result == OperationResult.FAILED:
                continue
            canon = _canonical_symbol(op.symbol)
            if not canon:
                continue
            direction = "long" if op.type == OperationType.OPEN_LONG else "short"
            ts = _to_naive_local(op.created_at)
            if ts is not None:
                open_events.setdefault((canon, direction), []).append((ts, True, op.agent_id, None))

        # 2) 已入库的历史开仓成交（用于区分 Agent 开仓与之后的手工开仓）
        db_opens_q = (
            select(AccountTradeRecordModel)
            .where(
                and_(
                    AccountTradeRecordModel.exchange_account_id == account_id,
                    AccountTradeRecordModel.action.in_([TradeAction.OPEN_LONG.value, TradeAction.OPEN_SHORT.value]),
                    AccountTradeRecordModel.executed_at >= min_window,
                    AccountTradeRecordModel.executed_at <= max_window,
                )
            )
            .order_by(asc(AccountTradeRecordModel.executed_at))
        )
        for rec in (await session.execute(db_opens_q)).scalars().all():
            canon = _canonical_symbol(rec.symbol)
            if not canon:
                continue
            direction = "long" if rec.action == TradeAction.OPEN_LONG.value else "short"
            ts = _to_naive_local(rec.executed_at)
            if ts is None:
                continue
            is_agent = rec.source == TradeSource.AGENT.value and bool(rec.agent_id in bound_agent_set)
            open_events.setdefault((canon, direction), []).append(
                (ts, is_agent, rec.agent_id if is_agent else None, rec.decision_id if is_agent else None)
            )

        # 3) 当前批次内的开仓成交
        for item in items:
            act = item.get("action")
            if act not in (TradeAction.OPEN_LONG.value, TradeAction.OPEN_SHORT.value):
                continue
            canon = _canonical_symbol(item.get("symbol"))
            if not canon:
                continue
            direction = "long" if act == TradeAction.OPEN_LONG.value else "short"
            ts = _to_naive_local(item.get("executed_at"))
            if ts is None:
                continue
            link = order_links.get(item.get("order_id") or "")
            is_agent = bool(link and link.get("agent_id") in bound_agent_set)
            open_events.setdefault((canon, direction), []).append(
                (
                    ts,
                    is_agent,
                    link["agent_id"] if is_agent and link else None,
                    link.get("decision_id") if is_agent and link else None,
                )
            )

        fallback_links: Dict[str, Dict[str, Optional[str]]] = {}
        for item in unlinked_closes:
            canon = _canonical_symbol(item.get("symbol"))
            direction = "long" if item.get("action") == TradeAction.CLOSE_LONG.value else "short"
            close_ts = _to_naive_local(item.get("executed_at"))
            if not canon or close_ts is None:
                continue
            candidates = [
                ev
                for ev in open_events.get((canon, direction), [])
                if ev[0] <= close_ts + timedelta(seconds=60)
                and (close_ts - ev[0]) <= timedelta(days=30)
            ]
            if not candidates:
                continue
            # 取时间最近的一次开仓；若手工/Agent 时间差在 10 秒内（同一笔开仓），优先归属 Agent
            latest_ts = max(ev[0] for ev in candidates)
            near_latest = [ev for ev in candidates if abs((latest_ts - ev[0]).total_seconds()) <= 10.0]
            agent_hits = [ev for ev in near_latest if ev[1] and ev[2]]
            if agent_hits:
                chosen = max(agent_hits, key=lambda e: e[0])
                fallback_links[item["external_trade_id"]] = {
                    "agent_id": chosen[2],
                    "agent_operation_id": None,
                    "decision_id": chosen[3],
                }

        return fallback_links

    async def _upsert_account_fills(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: str,
        items: List[Dict[str, Any]],
        synced_at: datetime,
    ) -> Tuple[int, int]:
        """批量幂等写入成交轨迹记录。"""
        ext_ids = [item["external_trade_id"] for item in items]
        existing_q = select(AccountTradeRecordModel).where(
            and_(
                AccountTradeRecordModel.exchange_account_id == account_id,
                AccountTradeRecordModel.external_trade_id.in_(ext_ids),
            )
        )
        existing_map = {
            rec.external_trade_id: rec
            for rec in (await session.execute(existing_q)).scalars().all()
        }

        order_links = await self._resolve_agent_links(
            session=session,
            user_id=user_id,
            order_ids=[item["order_id"] for item in items if item.get("order_id")],
        )
        closing_fallback_links = await self._resolve_closing_fill_agent_fallback(
            session=session,
            user_id=user_id,
            account_id=account_id,
            items=items,
            order_links=order_links,
        )

        inserted = 0
        updated = 0

        for item in items:
            link = order_links.get(item.get("order_id") or "") or closing_fallback_links.get(item["external_trade_id"])
            source = TradeSource.AGENT.value if link else TradeSource.MANUAL.value
            agent_id = link["agent_id"] if link else None
            agent_op_id = link["agent_operation_id"] if link else None
            decision_id = link["decision_id"] if link else None

            existing = existing_map.get(item["external_trade_id"])
            if existing:
                existing.price = item["price"]
                existing.quantity = item["quantity"]
                existing.amount = item["amount"]
                existing.fee = item["fee"]
                existing.fee_ccy = item["fee_ccy"]
                existing.realized_pnl = item["realized_pnl"]
                existing.action = item["action"]
                existing.raw_payload = item["raw_payload"]
                existing.synced_at = synced_at
                if link:
                    existing.source = TradeSource.AGENT.value
                    existing.agent_id = existing.agent_id or agent_id
                    existing.agent_operation_id = existing.agent_operation_id or agent_op_id
                    existing.decision_id = existing.decision_id or decision_id
                updated += 1
            else:
                record = AccountTradeRecordModel(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    exchange_account_id=account_id,
                    exchange=item["exchange"],
                    external_trade_id=item["external_trade_id"],
                    order_id=item["order_id"],
                    inst_type=item["inst_type"],
                    symbol=item["symbol"],
                    side=item["side"],
                    pos_side=item["pos_side"],
                    action=item["action"],
                    exec_type=item["exec_type"],
                    price=item["price"],
                    quantity=item["quantity"],
                    amount=item["amount"],
                    fee=item["fee"],
                    fee_ccy=item["fee_ccy"],
                    realized_pnl=item["realized_pnl"],
                    source=source,
                    agent_id=agent_id,
                    agent_operation_id=agent_op_id,
                    decision_id=decision_id,
                    executed_at=item["executed_at"],
                    raw_payload=item["raw_payload"],
                    synced_at=synced_at,
                )
                session.add(record)
                inserted += 1

        return inserted, updated

    async def get_timeline(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        symbol: Optional[str] = None,
        action: Optional[str] = None,
        side: Optional[str] = None,
        source: Optional[str] = None,
        pnl_filter: Optional[str] = None,
        review_status: Optional[str] = None,
        tag: Optional[str] = None,
        emotion: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        order: str = "desc",
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """查询实盘交易轨迹时间轴、KPI 概览与筛选项元数据。"""
        conditions = [AccountTradeRecordModel.user_id == user_id]

        if account_id:
            conditions.append(AccountTradeRecordModel.exchange_account_id == account_id)
        if symbol and symbol.strip():
            conditions.append(AccountTradeRecordModel.symbol.ilike(f"%{symbol.strip()}%"))
        if action and action.strip():
            conditions.append(AccountTradeRecordModel.action == action.strip())
        if side and side.strip():
            conditions.append(AccountTradeRecordModel.side == side.strip().lower())
        if source and source.strip():
            conditions.append(AccountTradeRecordModel.source == source.strip().lower())
        if pnl_filter == "profit":
            conditions.append(AccountTradeRecordModel.realized_pnl > 0)
        elif pnl_filter == "loss":
            conditions.append(AccountTradeRecordModel.realized_pnl < 0)
        elif pnl_filter == "flat":
            conditions.append(AccountTradeRecordModel.realized_pnl == 0)

        start_dt = _parse_datetime(start_time)
        end_dt = _parse_datetime(end_time)
        if start_dt:
            conditions.append(AccountTradeRecordModel.executed_at >= start_dt)
        if end_dt:
            conditions.append(AccountTradeRecordModel.executed_at <= end_dt)

        order_clause = (
            asc(AccountTradeRecordModel.executed_at)
            if str(order).lower() == "asc"
            else desc(AccountTradeRecordModel.executed_at)
        )

        query = select(AccountTradeRecordModel).where(and_(*conditions)).order_by(order_clause, desc(AccountTradeRecordModel.created_at))
        all_records = list((await session.execute(query)).scalars().all())

        # 查询关联复盘记录
        record_ids = [r.id for r in all_records]
        reviews_map: Dict[str, TradeReviewModel] = {}
        if record_ids:
            rev_q = select(TradeReviewModel).where(
                and_(
                    TradeReviewModel.user_id == user_id,
                    TradeReviewModel.trade_record_id.in_(record_ids),
                )
            )
            for rev in (await session.execute(rev_q)).scalars().all():
                reviews_map[rev.trade_record_id] = rev

        # 应用复盘维度筛选（复盘状态 / 情绪 / 标签）
        filtered_records: List[AccountTradeRecordModel] = []
        clean_tag = tag.strip() if tag else ""
        clean_emotion = emotion.strip().lower() if emotion else ""

        for rec in all_records:
            rev = reviews_map.get(rec.id)
            if review_status == "reviewed" and rev is None:
                continue
            if review_status == "unreviewed" and rev is not None:
                continue
            if clean_emotion:
                if rev is None or (rev.emotion or "").lower() != clean_emotion:
                    continue
            if clean_tag:
                if rev is None:
                    continue
                all_tags = [*(rev.positive_tags or []), *(rev.negative_tags or [])]
                if clean_tag not in all_tags:
                    continue
            filtered_records.append(rec)

        reviewed_ids = {r.id for r in filtered_records if r.id in reviews_map}
        summary = compute_trajectory_summary(filtered_records, reviewed_ids)

        total = len(filtered_records)
        start_idx = (page - 1) * page_size
        page_records = filtered_records[start_idx : start_idx + page_size]

        serialized_items = await self._serialize_trade_items(
            session=session,
            user_id=user_id,
            records=page_records,
            reviews_map=reviews_map,
            include_full_context=False,
        )

        # 元数据（常用交易对、最近同步时间）
        symbols_set = sorted({r.symbol for r in all_records})
        last_synced_at = max((r.synced_at for r in all_records if r.synced_at), default=None)

        return {
            "list": serialized_items,
            "total": total,
            "page": page,
            "pageSize": page_size,
            "summary": summary,
            "meta": {
                "symbols": symbols_set,
                "lastSyncedAt": last_synced_at.isoformat() if last_synced_at else None,
            },
        }

    async def get_trade_detail(
        self,
        session: AsyncSession,
        user_id: str,
        trade_id: str,
    ) -> Optional[Dict[str, Any]]:
        """获取单条交易轨迹详情（含完整 Agent 决策上下文与复盘）。"""
        query = select(AccountTradeRecordModel).where(
            and_(
                AccountTradeRecordModel.id == trade_id,
                AccountTradeRecordModel.user_id == user_id,
            )
        )
        record = (await session.execute(query)).scalar_one_or_none()
        if not record:
            return None

        rev_q = select(TradeReviewModel).where(
            and_(
                TradeReviewModel.trade_record_id == record.id,
                TradeReviewModel.user_id == user_id,
            )
        )
        review = (await session.execute(rev_q)).scalar_one_or_none()
        reviews_map = {record.id: review} if review else {}

        items = await self._serialize_trade_items(
            session=session,
            user_id=user_id,
            records=[record],
            reviews_map=reviews_map,
            include_full_context=True,
        )
        return items[0] if items else None

    async def upsert_review(
        self,
        session: AsyncSession,
        user_id: str,
        trade_id: str,
        rating: Optional[int],
        emotion: Optional[str],
        positive_tags: List[str],
        negative_tags: List[str],
        entry_reason: Optional[str],
        content_md: Optional[str],
        improvement_action: Optional[str],
    ) -> Dict[str, Any]:
        """创建或更新指定交易轨迹的复盘记录。"""
        trade_q = select(AccountTradeRecordModel).where(
            and_(
                AccountTradeRecordModel.id == trade_id,
                AccountTradeRecordModel.user_id == user_id,
            )
        )
        trade = (await session.execute(trade_q)).scalar_one_or_none()
        if not trade:
            raise ValueError("交易轨迹记录不存在或无权访问")

        rev_q = select(TradeReviewModel).where(
            and_(
                TradeReviewModel.trade_record_id == trade_id,
                TradeReviewModel.user_id == user_id,
            )
        )
        review = (await session.execute(rev_q)).scalar_one_or_none()
        now = datetime.now()

        if review:
            review.rating = rating
            review.emotion = emotion
            review.positive_tags = positive_tags
            review.negative_tags = negative_tags
            review.entry_reason = entry_reason.strip() if isinstance(entry_reason, str) and entry_reason.strip() else None
            review.content_md = content_md.strip() if isinstance(content_md, str) and content_md.strip() else None
            review.improvement_action = (
                improvement_action.strip()
                if isinstance(improvement_action, str) and improvement_action.strip()
                else None
            )
            review.reviewed_at = now
        else:
            review = TradeReviewModel(
                id=str(uuid.uuid4()),
                user_id=user_id,
                trade_record_id=trade_id,
                rating=rating,
                emotion=emotion,
                positive_tags=positive_tags,
                negative_tags=negative_tags,
                entry_reason=entry_reason.strip() if isinstance(entry_reason, str) and entry_reason.strip() else None,
                content_md=content_md.strip() if isinstance(content_md, str) and content_md.strip() else None,
                improvement_action=(
                    improvement_action.strip()
                    if isinstance(improvement_action, str) and improvement_action.strip()
                    else None
                ),
                reviewed_at=now,
            )
            session.add(review)

        await session.commit()
        await session.refresh(review)
        return self._serialize_review(review)

    async def delete_review(
        self,
        session: AsyncSession,
        user_id: str,
        trade_id: str,
    ) -> bool:
        """删除指定交易轨迹的复盘记录。"""
        rev_q = select(TradeReviewModel).where(
            and_(
                TradeReviewModel.trade_record_id == trade_id,
                TradeReviewModel.user_id == user_id,
            )
        )
        review = (await session.execute(rev_q)).scalar_one_or_none()
        if not review:
            return False
        await session.delete(review)
        await session.commit()
        return True

    async def get_review_presets(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> Dict[str, Any]:
        """获取复盘预设（情绪、标签库、Markdown 模板及用户历史自定义标签）。"""
        rev_q = select(TradeReviewModel.positive_tags, TradeReviewModel.negative_tags).where(
            TradeReviewModel.user_id == user_id
        )
        rows = (await session.execute(rev_q)).all()
        custom_pos: List[str] = []
        custom_neg: List[str] = []
        for pos_list, neg_list in rows:
            for tag in pos_list or []:
                if tag not in POSITIVE_TAG_PRESETS and tag not in custom_pos:
                    custom_pos.append(tag)
            for tag in neg_list or []:
                if tag not in NEGATIVE_TAG_PRESETS and tag not in custom_neg:
                    custom_neg.append(tag)

        return {
            "emotions": EMOTION_PRESETS,
            "positiveTags": POSITIVE_TAG_PRESETS,
            "negativeTags": NEGATIVE_TAG_PRESETS,
            "customPositiveTags": custom_pos,
            "customNegativeTags": custom_neg,
            "markdownTemplate": REVIEW_MARKDOWN_TEMPLATE,
        }

    async def _serialize_trade_items(
        self,
        session: AsyncSession,
        user_id: str,
        records: List[AccountTradeRecordModel],
        reviews_map: Dict[str, TradeReviewModel],
        include_full_context: bool = False,
    ) -> List[Dict[str, Any]]:
        if not records:
            return []

        account_ids = list({r.exchange_account_id for r in records})
        acc_q = select(ExchangeAccountModel).where(
            and_(
                ExchangeAccountModel.user_id == user_id,
                ExchangeAccountModel.id.in_(account_ids),
            )
        )
        account_map = {a.id: a for a in (await session.execute(acc_q)).scalars().all()}

        agent_ids = list({r.agent_id for r in records if r.agent_id})
        agent_map: Dict[str, TradingAgentModel] = {}
        if agent_ids:
            ag_q = select(TradingAgentModel).where(TradingAgentModel.id.in_(agent_ids))
            agent_map = {a.id: a for a in (await session.execute(ag_q)).scalars().all()}

        op_ids = list({r.agent_operation_id for r in records if r.agent_operation_id})
        op_map: Dict[str, AgentOperationModel] = {}
        if op_ids:
            op_q = select(AgentOperationModel).where(AgentOperationModel.id.in_(op_ids))
            op_map = {op.id: op for op in (await session.execute(op_q)).scalars().all()}

        decision_ids = list({r.decision_id for r in records if r.decision_id})
        turn_map: Dict[str, TraderTurnModel] = {}
        if decision_ids:
            turn_q = select(TraderTurnModel).where(TraderTurnModel.decision_id.in_(decision_ids))
            turn_map = {t.decision_id: t for t in (await session.execute(turn_q)).scalars().all()}

        items: List[Dict[str, Any]] = []
        for rec in records:
            acc = account_map.get(rec.exchange_account_id)
            review = reviews_map.get(rec.id)
            agent = agent_map.get(rec.agent_id or "")
            op = op_map.get(rec.agent_operation_id or "")
            turn = turn_map.get(rec.decision_id or "")

            agent_context = self._build_agent_context(
                agent=agent,
                operation=op,
                turn=turn,
                include_full_context=include_full_context,
            )

            item: Dict[str, Any] = {
                "id": rec.id,
                "exchangeAccountId": rec.exchange_account_id,
                "accountRemark": (acc.remark if acc and acc.remark else f"{rec.exchange.upper()} 实盘账户"),
                "exchange": rec.exchange,
                "externalTradeId": rec.external_trade_id,
                "orderId": rec.order_id,
                "instType": rec.inst_type,
                "symbol": rec.symbol,
                "side": rec.side,
                "posSide": rec.pos_side,
                "action": rec.action,
                "execType": rec.exec_type,
                "price": _format_decimal(rec.price),
                "quantity": _format_decimal(rec.quantity),
                "amount": _format_decimal(rec.amount),
                "fee": _format_decimal(rec.fee),
                "feeCcy": rec.fee_ccy,
                "realizedPnl": _format_decimal(rec.realized_pnl),
                "source": rec.source,
                "agentId": rec.agent_id,
                "decisionId": rec.decision_id,
                "executedAt": rec.executed_at.isoformat() if rec.executed_at else None,
                "syncedAt": rec.synced_at.isoformat() if rec.synced_at else None,
                "reviewed": review is not None,
                "review": self._serialize_review(review) if review else None,
                "agentContext": agent_context,
            }
            if include_full_context:
                item["rawPayload"] = rec.raw_payload
            items.append(item)
        return items

    def _build_agent_context(
        self,
        agent: Optional[TradingAgentModel],
        operation: Optional[AgentOperationModel],
        turn: Optional[TraderTurnModel],
        include_full_context: bool = False,
    ) -> Optional[Dict[str, Any]]:
        if not agent and not operation and not turn:
            return None

        turn_data = turn.turn_json if turn and isinstance(turn.turn_json, dict) else {}
        thesis = turn_data.get("market_thesis") or turn_data.get("marketThesis")
        summary_text = turn_data.get("summary") or turn_data.get("reasoning")
        plan = turn_data.get("trade_plan") or turn_data.get("tradePlan")

        cot = operation.chain_of_thought if operation and isinstance(operation.chain_of_thought, list) else []

        ctx: Dict[str, Any] = {
            "agentId": agent.id if agent else (operation.agent_id if operation else None),
            "agentName": agent.name if agent else "AI 交易员",
            "operationType": operation.type.value if operation and operation.type else None,
            "reason": (operation.reason if operation else None) or summary_text,
            "marketThesis": thesis,
            "tradePlan": plan if include_full_context else None,
            "chainOfThought": cot if include_full_context else cot[:3],
            "decisionId": turn.decision_id if turn else None,
        }
        return ctx

    @staticmethod
    def _serialize_review(review: TradeReviewModel) -> Dict[str, Any]:
        return {
            "id": review.id,
            "tradeRecordId": review.trade_record_id,
            "rating": review.rating,
            "emotion": review.emotion,
            "positiveTags": list(review.positive_tags or []),
            "negativeTags": list(review.negative_tags or []),
            "entryReason": review.entry_reason,
            "contentMd": review.content_md,
            "improvementAction": review.improvement_action,
            "aiReviewMd": review.ai_review_md,
            "aiModelName": review.ai_model_name,
            "aiGeneratedAt": review.ai_generated_at.isoformat() if review.ai_generated_at else None,
            "reviewedAt": review.reviewed_at.isoformat() if review.reviewed_at else None,
            "updatedAt": review.updated_at.isoformat() if review.updated_at else None,
        }

    # ==================== Phase 2：交易回合聚合 ====================

    async def get_episodes(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        symbol: Optional[str] = None,
        direction: Optional[str] = None,
        status: Optional[str] = None,
        source: Optional[str] = None,
        pnl_filter: Optional[str] = None,
        review_status: Optional[str] = None,
        tag: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        order: str = "desc",
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """按开平仓状态机自动聚合实盘交易回合，并返回回合级 KPI 与分页结果。"""
        conditions = [AccountTradeRecordModel.user_id == user_id]
        if account_id:
            conditions.append(AccountTradeRecordModel.exchange_account_id == account_id)
        if symbol and symbol.strip():
            conditions.append(AccountTradeRecordModel.symbol.ilike(f"%{symbol.strip()}%"))

        query = (
            select(AccountTradeRecordModel)
            .where(and_(*conditions))
            .order_by(asc(AccountTradeRecordModel.executed_at), asc(AccountTradeRecordModel.created_at))
        )
        all_records = list((await session.execute(query)).scalars().all())

        record_ids = [r.id for r in all_records]
        reviews_map: Dict[str, TradeReviewModel] = {}
        if record_ids:
            rev_q = select(TradeReviewModel).where(
                and_(
                    TradeReviewModel.user_id == user_id,
                    TradeReviewModel.trade_record_id.in_(record_ids),
                )
            )
            for rev in (await session.execute(rev_q)).scalars().all():
                reviews_map[rev.trade_record_id] = rev

        serialized = await self._serialize_trade_items(
            session=session,
            user_id=user_id,
            records=all_records,
            reviews_map=reviews_map,
            include_full_context=False,
        )
        episodes = build_trade_episodes(serialized)

        # 应用回合维度筛选
        start_dt = _parse_datetime(start_time)
        end_dt = _parse_datetime(end_time)
        clean_tag = tag.strip() if tag else ""
        filtered: List[Dict[str, Any]] = []

        for ep in episodes:
            if direction and ep["direction"] != direction.strip().lower():
                continue
            if status and ep["status"] != status.strip().lower():
                continue
            if source:
                src = source.strip().lower()
                if src == "agent" and ep["source"] not in ("agent", "mixed"):
                    continue
                if src == "manual" and ep["source"] != "manual":
                    continue

            pnl = _to_decimal(ep["realizedPnl"])
            if pnl_filter == "profit" and pnl <= 0:
                continue
            if pnl_filter == "loss" and pnl >= 0:
                continue
            if pnl_filter == "flat" and pnl != 0:
                continue

            if review_status == "reviewed" and not ep["allReviewed"]:
                continue
            if review_status == "unreviewed" and ep["allReviewed"]:
                continue

            if clean_tag:
                ep_tags = set(ep.get("positiveTags") or []) | set(ep.get("negativeTags") or [])
                if clean_tag not in ep_tags:
                    continue

            anchor_dt = _parse_datetime(ep.get("closedAt") or ep.get("openedAt"))
            if start_dt and anchor_dt and anchor_dt < start_dt:
                continue
            if end_dt and anchor_dt and anchor_dt > end_dt:
                continue

            filtered.append(ep)

        reverse = str(order).lower() != "asc"
        filtered.sort(
            key=lambda item: item.get("lastTradeAt") or item.get("openedAt") or "",
            reverse=reverse,
        )

        summary = compute_episodes_summary(filtered)
        total = len(filtered)
        start_idx = (page - 1) * page_size
        page_items = filtered[start_idx : start_idx + page_size]

        symbols_set = sorted({r.symbol for r in all_records})
        last_synced_at = max((r.synced_at for r in all_records if r.synced_at), default=None)

        return {
            "list": page_items,
            "total": total,
            "page": page,
            "pageSize": page_size,
            "summary": summary,
            "meta": {
                "symbols": symbols_set,
                "lastSyncedAt": last_synced_at.isoformat() if last_synced_at else None,
            },
        }

    # ==================== Phase 2：K 线买卖点回放 ====================

    async def get_kline_replay(
        self,
        session: AsyncSession,
        user_id: str,
        trade_ids: List[str],
        interval: str = "auto",
        padding_bars: int = 36,
    ) -> Dict[str, Any]:
        """获取单笔或整回合交易的 K 线回放数据及买卖点标记。"""
        clean_ids = [tid.strip() for tid in trade_ids if tid and tid.strip()]
        if not clean_ids:
            raise ValueError("请提供至少一个交易记录 ID")

        query = (
            select(AccountTradeRecordModel)
            .where(
                and_(
                    AccountTradeRecordModel.user_id == user_id,
                    AccountTradeRecordModel.id.in_(clean_ids),
                )
            )
            .order_by(asc(AccountTradeRecordModel.executed_at))
        )
        records = list((await session.execute(query)).scalars().all())
        if not records:
            raise ValueError("未找到对应的交易轨迹记录")

        symbol = records[0].symbol
        exchange = records[0].exchange or "okx"
        same_symbol_records = [r for r in records if r.symbol == symbol]

        first_dt = min(r.executed_at for r in same_symbol_records)
        last_dt = max(r.executed_at for r in same_symbol_records)
        resolved_interval = choose_replay_interval(first_dt, last_dt, requested=interval)

        from backtest.kline_fetcher import KlineFetcher

        bar_seconds = KlineFetcher.INTERVAL_SECONDS.get(resolved_interval, 900)
        pad = max(10, min(int(padding_bars or 36), 120))
        window_start = first_dt - timedelta(seconds=bar_seconds * pad)
        window_end = min(datetime.now(), last_dt + timedelta(seconds=bar_seconds * pad))
        if window_end <= window_start:
            window_end = first_dt + timedelta(seconds=bar_seconds * pad)

        klines_payload: List[Dict[str, Any]] = []
        warning: Optional[str] = None
        try:
            klines_payload = await self._load_replay_klines(
                session=session,
                exchange=exchange,
                symbol=symbol,
                interval=resolved_interval,
                start_time=window_start,
                end_time=window_end,
            )
            if not klines_payload:
                warning = "当前时间窗口暂无本地或交易所 K 线缓存数据，可尝试切换周期或检查 OKX 行情配置。"
        except Exception as exc:
            logger.warning("拉取 K 线回放数据失败 (symbol={}, interval={}): {}", symbol, resolved_interval, exc)
            warning = f"K 线数据拉取失败：{exc}"

        markers = [
            {
                "tradeId": r.id,
                "executedAt": r.executed_at.isoformat(),
                "action": r.action,
                "side": r.side,
                "price": _format_decimal(r.price),
                "quantity": _format_decimal(r.quantity),
                "realizedPnl": _format_decimal(r.realized_pnl),
                "source": r.source,
            }
            for r in same_symbol_records
        ]

        # 计算窗口内最高价 / 最低价（辅助评估卖飞 / 扛单）
        window_high: Optional[str] = None
        window_low: Optional[str] = None
        if klines_payload:
            highs = [_to_decimal(k["high"]) for k in klines_payload if k.get("high") is not None]
            lows = [_to_decimal(k["low"]) for k in klines_payload if k.get("low") is not None]
            if highs:
                window_high = _format_decimal(max(highs))
            if lows:
                window_low = _format_decimal(min(lows))

        return {
            "symbol": symbol,
            "exchange": exchange,
            "interval": resolved_interval,
            "startTime": window_start.isoformat(),
            "endTime": window_end.isoformat(),
            "klines": klines_payload,
            "markers": markers,
            "windowHigh": window_high,
            "windowLow": window_low,
            "warning": warning,
        }

    async def _load_replay_klines(
        self,
        session: AsyncSession,
        exchange: str,
        symbol: str,
        interval: str,
        start_time: datetime,
        end_time: datetime,
    ) -> List[Dict[str, Any]]:
        """优先复用历史 K 线缓存与补拉机制获取窗口 K 线。"""
        from backtest.kline_fetcher import ensure_and_get_klines

        rows = await ensure_and_get_klines(
            session=session,
            exchange=exchange,
            symbol=symbol,
            interval=interval,
            start_time=start_time,
            end_time=end_time,
            limit=500,
        )
        return [
            {
                "time": row.timestamp.isoformat(),
                "open": float(row.open_price),
                "high": float(row.high_price),
                "low": float(row.low_price),
                "close": float(row.close_price),
                "volume": float(row.volume or 0),
            }
            for row in rows
        ]

    # ==================== Phase 2：日 / 周 / 月周期复盘 ====================

    @staticmethod
    def _normalize_account_scope(account_id: Optional[str]) -> str:
        clean = (account_id or "").strip()
        return clean if clean else "__all__"

    async def get_periodic_review_workspace(
        self,
        session: AsyncSession,
        user_id: str,
        period_type: str = ReviewPeriodType.WEEKLY.value,
        period_key: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """加载日/周/月周期复盘工作台数据（自动汇总统计 + Top 交易 + 标签/情绪分布 + 已存复盘）。"""
        norm_key, label, start_dt, end_dt = resolve_period_window(period_type, period_key)
        scope = self._normalize_account_scope(account_id)

        conditions = [
            AccountTradeRecordModel.user_id == user_id,
            AccountTradeRecordModel.executed_at >= start_dt,
            AccountTradeRecordModel.executed_at <= end_dt,
        ]
        if scope != "__all__":
            conditions.append(AccountTradeRecordModel.exchange_account_id == scope)

        trade_q = (
            select(AccountTradeRecordModel)
            .where(and_(*conditions))
            .order_by(desc(AccountTradeRecordModel.executed_at))
        )
        records = list((await session.execute(trade_q)).scalars().all())

        record_ids = [r.id for r in records]
        reviews_map: Dict[str, TradeReviewModel] = {}
        if record_ids:
            rev_q = select(TradeReviewModel).where(
                and_(
                    TradeReviewModel.user_id == user_id,
                    TradeReviewModel.trade_record_id.in_(record_ids),
                )
            )
            for rev in (await session.execute(rev_q)).scalars().all():
                reviews_map[rev.trade_record_id] = rev

        serialized = await self._serialize_trade_items(
            session=session,
            user_id=user_id,
            records=records,
            reviews_map=reviews_map,
            include_full_context=False,
        )
        agg = build_periodic_workspace_stats(serialized)

        existing_q = select(PeriodicReviewModel).where(
            and_(
                PeriodicReviewModel.user_id == user_id,
                PeriodicReviewModel.account_scope == scope,
                PeriodicReviewModel.period_type == period_type.lower(),
                PeriodicReviewModel.period_key == norm_key,
            )
        )
        existing = (await session.execute(existing_q)).scalar_one_or_none()

        return {
            "period": {
                "periodType": period_type.lower(),
                "periodKey": norm_key,
                "label": label,
                "accountId": None if scope == "__all__" else scope,
                "startTime": start_dt.isoformat(),
                "endTime": end_dt.isoformat(),
            },
            **agg,
            "review": self._serialize_periodic_review(existing) if existing else None,
            "markdownTemplate": PERIODIC_MARKDOWN_TEMPLATES.get(
                period_type.lower(),
                PERIODIC_MARKDOWN_TEMPLATES[ReviewPeriodType.WEEKLY.value],
            ),
        }

    async def list_periodic_reviews(
        self,
        session: AsyncSession,
        user_id: str,
        period_type: Optional[str] = None,
        account_id: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """获取历史周期复盘归档列表。"""
        conditions = [PeriodicReviewModel.user_id == user_id]
        if period_type and period_type.strip():
            conditions.append(PeriodicReviewModel.period_type == period_type.strip().lower())
        if account_id is not None and account_id != "":
            conditions.append(PeriodicReviewModel.account_scope == account_id.strip())

        count_q = select(func.count(PeriodicReviewModel.id)).where(and_(*conditions))
        total = int((await session.execute(count_q)).scalar() or 0)

        list_q = (
            select(PeriodicReviewModel)
            .where(and_(*conditions))
            .order_by(desc(PeriodicReviewModel.period_start), desc(PeriodicReviewModel.updated_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await session.execute(list_q)).scalars().all())

        # 补充账户备注映射
        acc_ids = [r.account_scope for r in rows if r.account_scope != "__all__"]
        acc_map: Dict[str, str] = {}
        if acc_ids:
            acc_q = select(ExchangeAccountModel).where(
                and_(
                    ExchangeAccountModel.user_id == user_id,
                    ExchangeAccountModel.id.in_(acc_ids),
                )
            )
            for acc in (await session.execute(acc_q)).scalars().all():
                acc_map[acc.id] = acc.remark or f"{acc.exchange.value.upper()} 实盘账户"

        return {
            "list": [
                {
                    **self._serialize_periodic_review(r),
                    "accountRemark": "全部实盘账户" if r.account_scope == "__all__" else acc_map.get(r.account_scope, "实盘账户"),
                }
                for r in rows
            ],
            "total": total,
            "page": page,
            "pageSize": page_size,
        }

    async def upsert_periodic_review(
        self,
        session: AsyncSession,
        user_id: str,
        period_type: str,
        period_key: str,
        account_id: Optional[str],
        title: Optional[str],
        rating: Optional[int],
        highlights: Optional[str],
        mistakes: Optional[str],
        content_md: Optional[str],
        next_plan: Optional[str],
    ) -> Dict[str, Any]:
        """创建或更新指定周期复盘，并自动保存当前周期的交易统计快照。"""
        norm_key, label, start_dt, end_dt = resolve_period_window(period_type, period_key)
        scope = self._normalize_account_scope(account_id)

        if scope != "__all__":
            acc = await get_exchange_account_by_id_and_user(session, scope, user_id)
            if not acc:
                raise ValueError("指定的实盘账户不存在或无权访问")

        # 同步计算当前周期统计作为快照持久化
        workspace = await self.get_periodic_review_workspace(
            session=session,
            user_id=user_id,
            period_type=period_type,
            period_key=norm_key,
            account_id=None if scope == "__all__" else scope,
        )
        snapshot = workspace["stats"]

        existing_q = select(PeriodicReviewModel).where(
            and_(
                PeriodicReviewModel.user_id == user_id,
                PeriodicReviewModel.account_scope == scope,
                PeriodicReviewModel.period_type == period_type.lower(),
                PeriodicReviewModel.period_key == norm_key,
            )
        )
        review = (await session.execute(existing_q)).scalar_one_or_none()
        now = datetime.now()

        def _clean(text: Optional[str]) -> Optional[str]:
            return text.strip() if isinstance(text, str) and text.strip() else None

        final_title = _clean(title) or f"{label}复盘"

        if review:
            review.title = final_title
            review.rating = rating
            review.summary_snapshot = snapshot
            review.highlights = _clean(highlights)
            review.mistakes = _clean(mistakes)
            review.content_md = _clean(content_md)
            review.next_plan = _clean(next_plan)
            review.reviewed_at = now
        else:
            review = PeriodicReviewModel(
                id=str(uuid.uuid4()),
                user_id=user_id,
                account_scope=scope,
                period_type=period_type.lower(),
                period_key=norm_key,
                period_start=start_dt,
                period_end=end_dt,
                title=final_title,
                rating=rating,
                summary_snapshot=snapshot,
                highlights=_clean(highlights),
                mistakes=_clean(mistakes),
                content_md=_clean(content_md),
                next_plan=_clean(next_plan),
                reviewed_at=now,
            )
            session.add(review)

        await session.commit()
        await session.refresh(review)
        return self._serialize_periodic_review(review)

    async def delete_periodic_review(
        self,
        session: AsyncSession,
        user_id: str,
        review_id: str,
    ) -> bool:
        """删除指定的周期复盘记录。"""
        query = select(PeriodicReviewModel).where(
            and_(
                PeriodicReviewModel.id == review_id,
                PeriodicReviewModel.user_id == user_id,
            )
        )
        review = (await session.execute(query)).scalar_one_or_none()
        if not review:
            return False
        await session.delete(review)
        await session.commit()
        return True

    @staticmethod
    def _serialize_periodic_review(review: PeriodicReviewModel) -> Dict[str, Any]:
        return {
            "id": review.id,
            "accountId": None if review.account_scope == "__all__" else review.account_scope,
            "periodType": review.period_type,
            "periodKey": review.period_key,
            "periodStart": review.period_start.isoformat() if review.period_start else None,
            "periodEnd": review.period_end.isoformat() if review.period_end else None,
            "title": review.title,
            "rating": review.rating,
            "summarySnapshot": review.summary_snapshot or {},
            "highlights": review.highlights,
            "mistakes": review.mistakes,
            "contentMd": review.content_md,
            "nextPlan": review.next_plan,
            "aiSummaryMd": review.ai_summary_md,
            "aiModelName": review.ai_model_name,
            "aiGeneratedAt": review.ai_generated_at.isoformat() if review.ai_generated_at else None,
            "reviewedAt": review.reviewed_at.isoformat() if review.reviewed_at else None,
            "updatedAt": review.updated_at.isoformat() if review.updated_at else None,
        }

    # ==================== Phase 3：复盘归因与习惯统计看板 ====================

    async def get_attribution_report(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        symbol: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取指定范围内的多维复盘归因统计数据。"""
        conditions = [AccountTradeRecordModel.user_id == user_id]
        if account_id:
            conditions.append(AccountTradeRecordModel.exchange_account_id == account_id)
        if symbol and symbol.strip():
            conditions.append(AccountTradeRecordModel.symbol.ilike(f"%{symbol.strip()}%"))

        start_dt = _parse_datetime(start_time)
        end_dt = _parse_datetime(end_time)
        if start_dt:
            conditions.append(AccountTradeRecordModel.executed_at >= start_dt)
        if end_dt:
            conditions.append(AccountTradeRecordModel.executed_at <= end_dt)

        query = (
            select(AccountTradeRecordModel)
            .where(and_(*conditions))
            .order_by(desc(AccountTradeRecordModel.executed_at))
        )
        records = list((await session.execute(query)).scalars().all())

        record_ids = [r.id for r in records]
        reviews_map: Dict[str, TradeReviewModel] = {}
        if record_ids:
            rev_q = select(TradeReviewModel).where(
                and_(
                    TradeReviewModel.user_id == user_id,
                    TradeReviewModel.trade_record_id.in_(record_ids),
                )
            )
            for rev in (await session.execute(rev_q)).scalars().all():
                reviews_map[rev.trade_record_id] = rev

        serialized = await self._serialize_trade_items(
            session=session,
            user_id=user_id,
            records=records,
            reviews_map=reviews_map,
            include_full_context=False,
        )
        report = build_attribution_report(serialized, EMOTION_PRESETS)
        report["meta"] = {
            "symbols": sorted({r.symbol for r in records}),
            "accountId": account_id,
            "startTime": start_dt.isoformat() if start_dt else None,
            "endTime": end_dt.isoformat() if end_dt else None,
        }
        return report
