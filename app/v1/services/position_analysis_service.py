#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析（Position Analysis）业务服务层

负责：
1. 聚合用户实盘账号余额、实时持仓（含杠杆/强平/保证金/累计资金费）与策略止盈止损挂单；
2. 并发拉取 OKX 公共资金费率与多周期 K 线，驱动组合健康评分、相关性矩阵、压力测试与单仓穿透；
3. 联动本地交易轨迹、交易复盘与交易 Agent 决策记录还原开仓上下文；
4. 编排 AI 持仓风控官推演与报告持久化 CRUD（严格用户隔离）。
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from loguru import logger
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.exchange_account_crud import get_exchange_accounts
from app.v1.services.analytics_service import AnalyticsService
from app.v1.services.deep_research_data import (
    OkxPublicResearchClient,
    collect_market_and_derivatives_snapshot,
    fetch_relevant_news_items,
    normalize_research_symbol,
)
from app.v1.services.managed_llm_service import (
    build_llm_from_managed_model,
    resolve_default_llm,
)
from app.v1.services.position_analysis_ai import run_position_ai_diagnosis_pipeline
from app.v1.services.position_analysis_quant import (
    _base_asset,
    _compute_log_returns,
    _parse_iso,
    _sf,
    build_analyzed_position,
    build_correlation_matrix,
    build_portfolio_kpis_and_health,
    build_protection_plans,
    compute_atr_pct,
    compute_beta_to_btc,
    compute_history_insights,
    compute_mfe_mae,
    compute_stress_test,
    map_timeframes_to_position,
    quick_alignment_from_bars,
)
from app.v1.services.position_service import PositionService
from models.inner_models.exchange_account_model import (
    BindStatus,
    ExchangeAccountModel,
    ExchangeCode,
)
from models.inner_models.position_analysis_model import (
    PositionAnalysisMode,
    PositionAnalysisReportModel,
    PositionAnalysisScope,
    PositionAnalysisStatus,
)
from models.inner_models.trade_trajectory_model import (
    AccountTradeRecordModel,
    TradeReviewModel,
)
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    TradingAgentModel,
)


_BACKGROUND_TASKS: Set[asyncio.Task] = set()
_PUBLIC_MARKET_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_TTL_SECONDS = 25.0


def _cache_get(key: str) -> Any:
    entry = _PUBLIC_MARKET_CACHE.get(key)
    if not entry:
        return None
    ts, val = entry
    if time.monotonic() - ts > _CACHE_TTL_SECONDS:
        _PUBLIC_MARKET_CACHE.pop(key, None)
        return None
    return val


def _cache_set(key: str, value: Any) -> None:
    if len(_PUBLIC_MARKET_CACHE) > 256:
        _PUBLIC_MARKET_CACHE.clear()
    _PUBLIC_MARKET_CACHE[key] = (time.monotonic(), value)


class PositionAnalysisService:
    """持仓分析核心业务服务"""

    def __init__(
        self,
        position_service: Optional[PositionService] = None,
        analytics_service: Optional[AnalyticsService] = None,
        okx_public_client: Optional[OkxPublicResearchClient] = None,
    ) -> None:
        self._position_service = position_service or PositionService()
        self._analytics_service = analytics_service or AnalyticsService()
        self._okx_public = okx_public_client or OkxPublicResearchClient()

    async def _fetch_public_symbol_metrics(
        self,
        symbol: str,
        corr_bars_limit: int = 90,
    ) -> Dict[str, Any]:
        """拉取单个交易对的资金费率、4H K 线（用于相关性与快速顺势度）与 1D K 线（用于 ATR）。"""
        cache_key = f"pub:{symbol}:{corr_bars_limit}"
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        try:
            norm_sym, inst_type, _ = normalize_research_symbol(symbol)
        except Exception:
            norm_sym, inst_type = symbol, ("SWAP" if symbol.endswith("-SWAP") else "SPOT")

        async def _safe(coro):
            try:
                return await coro
            except Exception as exc:
                logger.warning("拉取公共行情指标失败 ({}): {}", norm_sym, exc)
                return None

        bars_4h, bars_1d, funding_raw = await asyncio.gather(
            _safe(self._okx_public.get_candlesticks(norm_sym, "4H", limit=corr_bars_limit)),
            _safe(self._okx_public.get_candlesticks(norm_sym, "1D", limit=35)),
            _safe(self._okx_public.get_funding_rate(norm_sym)) if inst_type == "SWAP" else asyncio.sleep(0, result=None),
        )

        bars_4h = bars_4h if isinstance(bars_4h, list) else []
        bars_1d = bars_1d if isinstance(bars_1d, list) else []
        funding_rate_pct = 0.0
        if isinstance(funding_raw, dict) and funding_raw.get("fundingRate") not in (None, ""):
            funding_rate_pct = round(_sf(funding_raw.get("fundingRate")) * 100.0, 4)

        daily_atr_pct = compute_atr_pct(bars_1d, period=14) if len(bars_1d) >= 5 else 4.0
        if daily_atr_pct <= 0.1:
            daily_atr_pct = 3.5

        payload = {
            "symbol": symbol,
            "normSymbol": norm_sym,
            "fundingRatePct": funding_rate_pct,
            "dailyAtrPct": daily_atr_pct,
            "bars4h": bars_4h,
            "returns4h": _compute_log_returns(bars_4h),
        }
        _cache_set(cache_key, payload)
        return payload

    async def _fetch_account_bundle(
        self,
        account: ExchangeAccountModel,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        """并发拉取单个实盘账户的余额、当前持仓与策略挂单。"""
        bal_res, pos_res, algo_res = await asyncio.gather(
            self._analytics_service._fetch_account_balance(account),
            self._position_service._fetch_positions_from_exchange(account),
            self._position_service.fetch_protection_orders_from_exchange(account),
            return_exceptions=True,
        )

        total_eq = 0.0
        avail_usd = 0.0
        frozen_usd = 0.0
        if isinstance(bal_res, dict):
            total_eq = _sf(bal_res.get("totalEqUsd"))
            for item in bal_res.get("balances") or []:
                eq_u = _sf(item.get("eqUsd"))
                tot = _sf(item.get("total"))
                av = _sf(item.get("available"))
                fr = _sf(item.get("frozen"))
                if tot > 0 and eq_u > 0:
                    avail_usd += eq_u * (av / tot)
                    frozen_usd += eq_u * (fr / tot)
                elif str(item.get("currency") or "").upper() in ("USDT", "USDC", "USD"):
                    avail_usd += av
                    frozen_usd += fr
        elif isinstance(bal_res, Exception):
            logger.warning("持仓分析拉取账户余额失败 (account={}): {}", account.id, bal_res)

        raw_positions: List[Dict[str, Any]] = []
        remark = account.remark or f"{account.exchange.value.upper()} 账户"
        if isinstance(pos_res, list):
            for p in pos_res:
                item = dict(p)
                item.setdefault("accountId", str(account.id))
                item.setdefault("accountRemark", remark)
                raw_positions.append(item)
        elif isinstance(pos_res, Exception):
            logger.warning("持仓分析拉取账户持仓失败 (account={}): {}", account.id, pos_res)

        algo_orders = algo_res if isinstance(algo_res, list) else []

        account_opt = {
            "accountId": str(account.id),
            "exchange": account.exchange.value,
            "remark": remark,
            "totalEqUsd": round(total_eq, 2),
            "availableUsd": round(avail_usd, 2),
            "frozenUsd": round(frozen_usd, 2),
            "positionCount": len(raw_positions),
            "readOnly": bool(account.read_only),
        }
        return account_opt, raw_positions, algo_orders

    async def get_portfolio_analysis(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        exchange: Optional[str] = None,
        side: Optional[str] = None,
        corr_window_days: int = 14,
    ) -> Dict[str, Any]:
        """获取组合级实时量化持仓体检。"""
        exchange_enum = None
        if exchange:
            try:
                exchange_enum = ExchangeCode(exchange)
            except ValueError:
                raise ValueError(f"不支持的交易所: {exchange}") from None

        accounts = await get_exchange_accounts(
            session=session,
            user_id=user_id,
            exchange=exchange_enum,
            enabled=True,
            bind_status=BindStatus.SUCCESS,
        )
        if not accounts:
            empty_corr = {"symbols": [], "matrix": [], "avgPairwiseCorr": 0.0, "highRiskPairs": []}
            kpis, health = build_portfolio_kpis_and_health([], [], empty_corr)
            return {
                "asOf": datetime.now().isoformat(),
                "accounts": [],
                "selectedAccountId": account_id,
                "health": health,
                "kpis": kpis,
                "positions": [],
                "correlation": empty_corr,
            }

        bundles = await asyncio.gather(*(self._fetch_account_bundle(acc) for acc in accounts))
        all_account_opts: List[Dict[str, Any]] = []
        scoped_account_opts: List[Dict[str, Any]] = []
        scoped_raw_positions: List[Tuple[Dict[str, Any], float, List[Dict[str, Any]]]] = []

        for acc_opt, raw_pos_list, algo_orders in bundles:
            all_account_opts.append(acc_opt)
            if account_id and acc_opt["accountId"] != account_id:
                continue
            scoped_account_opts.append(acc_opt)
            for rp in raw_pos_list:
                if side and rp.get("side") != side:
                    continue
                scoped_raw_positions.append((rp, acc_opt["totalEqUsd"], algo_orders))

        # 并发拉取所有持仓币种 + BTC 基准的公共行情与资金费率
        unique_syms = list({rp.get("symbol", "") for rp, _, _ in scoped_raw_positions if rp.get("symbol")})
        if unique_syms and "BTC-USDT-SWAP" not in unique_syms:
            unique_syms.append("BTC-USDT-SWAP")

        corr_bars_limit = max(30, min(180, corr_window_days * 6))
        pub_metrics_list = await asyncio.gather(
            *(self._fetch_public_symbol_metrics(sym, corr_bars_limit=corr_bars_limit) for sym in unique_syms)
        )
        pub_map: Dict[str, Dict[str, Any]] = {m["symbol"]: m for m in pub_metrics_list}
        returns_map: Dict[str, List[float]] = {sym: m.get("returns4h", []) for sym, m in pub_map.items()}
        btc_returns = returns_map.get("BTC-USDT-SWAP", [])

        analyzed_positions: List[Dict[str, Any]] = []
        for rp, acc_eq, algo_orders in scoped_raw_positions:
            sym = rp.get("symbol", "")
            pub = pub_map.get(sym, {})
            align_score, align_status = quick_alignment_from_bars(pub.get("bars4h", []), str(rp.get("side") or "long"))
            beta = compute_beta_to_btc(returns_map.get(sym, []), btc_returns, sym)
            analyzed_positions.append(
                build_analyzed_position(
                    raw_pos=rp,
                    account_equity_usd=acc_eq or 1.0,
                    algo_orders=algo_orders,
                    funding_rate_pct=_sf(pub.get("fundingRatePct")),
                    daily_atr_pct=_sf(pub.get("dailyAtrPct"), 4.0),
                    alignment_score=align_score,
                    alignment_status=align_status,
                    beta_to_btc=beta,
                )
            )

        # 按风险严重度与名义价值排序，高危仓位优先靠前
        risk_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        analyzed_positions.sort(key=lambda p: (risk_rank.get(p["riskLevel"], 4), -p["notional"]))

        correlation = build_correlation_matrix(analyzed_positions, returns_map)
        kpis, health = build_portfolio_kpis_and_health(scoped_account_opts, analyzed_positions, correlation)

        return {
            "asOf": datetime.now().isoformat(),
            "accounts": all_account_opts,
            "selectedAccountId": account_id,
            "health": health,
            "kpis": kpis,
            "positions": analyzed_positions,
            "correlation": correlation,
        }

    async def run_stress_test(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        btc_shock_pct: float = -10.0,
        respect_stop_loss: bool = True,
        volatility_multiplier: float = 1.0,
    ) -> Dict[str, Any]:
        """执行组合极端行情压力测试。"""
        portfolio = await self.get_portfolio_analysis(
            session=session,
            user_id=user_id,
            account_id=account_id,
        )
        return compute_stress_test(
            positions=portfolio["positions"],
            total_equity_usd=portfolio["kpis"]["totalEquityUsd"],
            margin_used_usd=portfolio["kpis"]["marginUsedUsd"],
            btc_shock_pct=btc_shock_pct,
            respect_stop_loss=respect_stop_loss,
            volatility_multiplier=volatility_multiplier,
        )

    async def _fetch_trade_markers_and_origin(
        self,
        session: AsyncSession,
        user_id: str,
        pos: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """关联本地交易轨迹与 Agent 操作记录，还原单仓成交打点与开仓逻辑。"""
        markers: List[Dict[str, Any]] = []
        opened_dt = _parse_iso(pos.get("openedAt"))
        since_dt = (opened_dt - timedelta(hours=2)) if opened_dt else (datetime.now() - timedelta(days=14))

        rows: List[AccountTradeRecordModel] = []
        try:
            q = (
                select(AccountTradeRecordModel)
                .where(
                    and_(
                        AccountTradeRecordModel.user_id == user_id,
                        AccountTradeRecordModel.symbol == pos["symbol"],
                        AccountTradeRecordModel.executed_at >= since_dt,
                    )
                )
                .order_by(AccountTradeRecordModel.executed_at.asc())
                .limit(20)
            )
            if pos.get("accountId"):
                q = q.where(AccountTradeRecordModel.exchange_account_id == pos["accountId"])
            rows = list((await session.execute(q)).scalars().all())
        except Exception as exc:
            logger.debug("查询持仓关联成交轨迹跳过: {}", exc)

        action_label_map = {
            "open_long": "开多建仓",
            "close_long": "部分平多",
            "open_short": "开空建仓",
            "close_short": "部分平空",
            "buy": "买入成交",
            "sell": "卖出成交",
        }
        first_agent_id: Optional[str] = None
        first_agent_op_id: Optional[str] = None
        first_trade_id: Optional[str] = None

        for idx, rec in enumerate(rows):
            act = str(rec.action or "open_long")
            if pos["side"] == "long":
                mk_act = "reduce_long" if act in ("close_long", "sell") else ("open_long" if idx == 0 else "add_long")
            else:
                mk_act = "reduce_short" if act in ("close_short", "buy") else ("open_short" if idx == 0 else "add_short")
            markers.append(
                {
                    "id": rec.id,
                    "time": rec.executed_at.isoformat() if rec.executed_at else datetime.now().isoformat(),
                    "action": mk_act,
                    "label": action_label_map.get(act, act),
                    "price": round(_sf(rec.price), 6),
                    "quantity": round(_sf(rec.quantity), 6),
                    "source": "agent" if rec.source == "agent" else "manual",
                }
            )
            if first_trade_id is None:
                first_trade_id = rec.id
            if not first_agent_id and rec.agent_id:
                first_agent_id = rec.agent_id
            if not first_agent_op_id and rec.agent_operation_id:
                first_agent_op_id = rec.agent_operation_id

        # 构造开仓逻辑溯源
        source = "agent" if first_agent_id else "manual"
        agent_name: Optional[str] = None
        opened_reason = "实盘交易所持仓同步（暂无本地开仓笔记，可在「交易轨迹」补充复盘理由）"
        original_thesis = (
            f"当前持有 {pos['symbol']} {'多头' if pos['side'] == 'long' else '空头'} {pos['lever']}x 仓位，"
            f"成本价 {pos['costPrice']}，已持有 {pos['holdHours']} 小时。"
        )
        planned_tp = next((o["tpTriggerPx"] for o in pos["protectionOrders"] if o.get("tpTriggerPx")), None)
        planned_sl = next((o["slTriggerPx"] for o in pos["protectionOrders"] if o.get("slTriggerPx")), None)

        if first_agent_id:
            try:
                ag = (
                    await session.execute(select(TradingAgentModel).where(TradingAgentModel.id == first_agent_id))
                ).scalar_one_or_none()
                if ag:
                    agent_name = ag.name
            except Exception:
                pass

        if first_agent_op_id:
            try:
                op = (
                    await session.execute(
                        select(AgentOperationModel).where(AgentOperationModel.id == first_agent_op_id)
                    )
                ).scalar_one_or_none()
                if op and getattr(op, "reason", None):
                    opened_reason = str(op.reason)[:280]
                    original_thesis = opened_reason
            except Exception:
                pass
        elif first_trade_id:
            try:
                rev = (
                    await session.execute(
                        select(TradeReviewModel).where(TradeReviewModel.trade_record_id == first_trade_id)
                    )
                ).scalar_one_or_none()
                if rev and rev.entry_reason:
                    opened_reason = rev.entry_reason
                    original_thesis = rev.content_md[:280] if rev.content_md else rev.entry_reason
            except Exception:
                pass

        if pos["alignmentStatus"] == "counter" and pos["unrealizedPnl"] < 0:
            thesis_status = "invalidated"
            thesis_note = "多周期趋势已与持仓方向逆转且仓位浮亏，原开仓假设面临失效风险，建议优先风控减仓或止损。"
        elif pos["alignmentStatus"] == "neutral" or not pos["hasStopLoss"]:
            thesis_status = "weakening"
            thesis_note = (
                "持仓缺乏交易所端止损保护，建议尽快补设硬止损并跟踪关键支撑/阻力突破情况。"
                if not pos["hasStopLoss"]
                else "当前盘面进入震荡整理，动量趋弱，建议收紧防守位。"
            )
        else:
            thesis_status = "intact"
            thesis_note = "当前多周期结构与持仓方向共振良好，继续按止盈止损纪律跟踪即可。"

        origin = {
            "source": source,
            "agentId": first_agent_id,
            "agentName": agent_name,
            "openedReason": opened_reason,
            "originalThesis": original_thesis,
            "plannedTpPrice": planned_tp,
            "plannedSlPrice": planned_sl,
            "thesisStatus": thesis_status,
            "thesisCheckNote": thesis_note,
        }
        return markers, origin

    async def get_position_detail(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        position_id: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取单笔实盘持仓的深度穿透视图。"""
        portfolio = await self.get_portfolio_analysis(
            session=session,
            user_id=user_id,
            account_id=account_id,
        )
        positions = portfolio["positions"]
        if not positions:
            raise ValueError("当前账户暂无在途持仓")

        pos = None
        if position_id:
            pos = next((p for p in positions if p["id"] == position_id), None)
        if pos is None and symbol:
            pos = next(
                (p for p in positions if p["symbol"] == symbol and (not side or p["side"] == side)),
                None,
            )
        if pos is None:
            pos = positions[0]

        acc_eq = next(
            (a["totalEqUsd"] for a in portfolio["accounts"] if a["accountId"] == pos["accountId"]),
            portfolio["kpis"]["totalEquityUsd"] or 1.0,
        )

        # 复用 DeepResearch 的全量 4 周期 + 衍生品快照与本地消息面引擎
        # 注意：网络采集与数据库查询并行，但同一 AsyncSession 上的查询串行执行避免并发冲突
        norm_sym, inst_type, base_ccy = normalize_research_symbol(pos["symbol"])

        async def _load_db_context():
            news_rows = await fetch_relevant_news_items(
                session=session,
                user_id=user_id,
                base_ccy=base_ccy,
                limit=6,
                max_age_days=3,
            )
            markers_and_origin = await self._fetch_trade_markers_and_origin(
                session=session,
                user_id=user_id,
                pos=pos,
            )
            return news_rows, markers_and_origin

        snapshot, (raw_news, (trade_markers, origin)) = await asyncio.gather(
            collect_market_and_derivatives_snapshot(
                symbol=norm_sym,
                inst_type=inst_type,
                base_ccy=base_ccy,
                session=None,
                client=self._okx_public,
            ),
            _load_db_context(),
        )

        mapped_tfs, align_score, align_status = map_timeframes_to_position(
            snapshot.get("timeframes") or [],
            pos["side"],
        )
        pos = {**pos, "alignmentScore": align_score, "alignmentStatus": align_status}

        key_levels = snapshot.get("quantitativeKeyLevels") or {
            "strongResistance": [],
            "pivotPrice": pos["markPrice"],
            "strongSupport": [],
            "watchZone": None,
            "invalidationPrice": None,
        }
        kline_series = snapshot.get("klineSeries") or {"15m": [], "1h": [], "4h": [], "1d": []}
        mfe_mae = compute_mfe_mae(pos, kline_series.get("1h") or [])

        raw_deriv = snapshot.get("derivatives")
        if raw_deriv:
            f_rate = _sf(raw_deriv.get("fundingRatePct"))
            f_ann = _sf(raw_deriv.get("fundingAnnualizedPct"))
            f_impact = (
                "favorable"
                if pos["estFundingDaily"] > 0.2
                else ("unfavorable" if abs(f_rate) >= 0.015 and pos["estFundingDaily"] < 0 else "neutral")
            )
            crowding = (
                "high"
                if raw_deriv.get("fundingState") == "overheated" or _sf(raw_deriv.get("longAccountPct"), 50) >= 65
                else ("medium" if abs(f_rate) >= 0.012 else "low")
            )
            derivatives = {
                "fundingRatePct": f_rate,
                "fundingAnnualizedPct": f_ann,
                "fundingImpactOnPosition": f_impact,
                "openInterestUsd": _sf(raw_deriv.get("openInterestUsd")),
                "openInterestChange24hPct": _sf(raw_deriv.get("openInterestChange24hPct")),
                "longAccountPct": _sf(raw_deriv.get("longAccountPct"), 50.0),
                "shortAccountPct": _sf(raw_deriv.get("shortAccountPct"), 50.0),
                "crowdingRisk": crowding,
                "basisPct": _sf(raw_deriv.get("basisPct")),
                "summary": raw_deriv.get("summary") or "衍生品资金情绪中性。",
            }
        else:
            derivatives = {
                "fundingRatePct": pos["fundingRatePct"],
                "fundingAnnualizedPct": round(pos["fundingRatePct"] * 3 * 365, 1),
                "fundingImpactOnPosition": "neutral",
                "openInterestUsd": 0.0,
                "openInterestChange24hPct": 0.0,
                "longAccountPct": 50.0,
                "shortAccountPct": 50.0,
                "crowdingRisk": "low",
                "basisPct": 0.0,
                "summary": "当前合约暂无衍生品拥挤度统计数据。",
            }

        news_items: List[Dict[str, Any]] = []
        for item in raw_news:
            raw_imp = str(item.get("impact") or "neutral")
            if raw_imp == "neutral":
                pos_imp = "neutral"
            elif (raw_imp == "bullish" and pos["side"] == "long") or (raw_imp == "bearish" and pos["side"] == "short"):
                pos_imp = "favorable"
            else:
                pos_imp = "unfavorable"
            news_items.append(
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or ""),
                    "sourceName": str(item.get("sourceName") or "消息面分析"),
                    "publishedAt": str(item.get("publishedAt") or ""),
                    "impactOnPosition": pos_imp,
                    "importance": str(item.get("importance") or "medium"),
                    "note": str(item.get("impactNote") or item.get("summary") or "")[:160],
                }
            )

        protection_plans = build_protection_plans(pos, acc_eq, key_levels)

        return {
            "asOf": datetime.now().isoformat(),
            "position": pos,
            "accountEquityUsd": round(acc_eq, 2),
            "klineSeries": kline_series,
            "keyLevels": key_levels,
            "tradeMarkers": trade_markers,
            "mfeMae": mfe_mae,
            "origin": origin,
            "timeframes": mapped_tfs,
            "derivatives": derivatives,
            "newsItems": news_items,
            "protectionPlans": protection_plans,
        }

    async def get_history_insights(
        self,
        session: AsyncSession,
        user_id: str,
        account_id: Optional[str] = None,
        days: int = 30,
    ) -> Dict[str, Any]:
        """获取历史持仓行为归因分析。"""
        history, _, _ = await self._position_service.get_positions_history(
            session=session,
            user_id=user_id,
            account_id=account_id,
            page=1,
            page_size=200,
        )
        return compute_history_insights(history, days=days)

    # ==================== AI 诊断报告持久化 CRUD ====================

    @staticmethod
    def serialize_report_list_item(row: PositionAnalysisReportModel) -> Dict[str, Any]:
        return {
            "id": row.id,
            "scope": row.scope,
            "accountRemark": row.account_remark or "全部实盘账号汇总",
            "symbol": row.symbol,
            "side": row.side,
            "mode": row.mode,
            "status": row.status,
            "llmModelName": row.llm_model_name or "",
            "verdictAction": row.verdict_action or "HOLD",
            "verdictLabel": row.verdict_label or "",
            "confidence": int(row.confidence or 0),
            "healthScoreAtAnalysis": int(row.health_score_at_analysis or 0),
            "executiveSummary": row.executive_summary or "",
            "createdAt": row.created_at.isoformat() if row.created_at else "",
        }

    @staticmethod
    def serialize_report(row: PositionAnalysisReportModel, live_price: Optional[float] = None) -> Dict[str, Any]:
        structured = row.structured_json if isinstance(row.structured_json, dict) else {}
        cur_px = live_price if (live_price is not None and live_price > 0) else row.current_price
        return {
            "id": row.id,
            "scope": row.scope,
            "accountId": row.account_id,
            "accountRemark": row.account_remark or "全部实盘账号汇总",
            "positionId": row.position_id,
            "symbol": row.symbol,
            "side": row.side,
            "mode": row.mode,
            "status": row.status,
            "progressStep": row.progress_step or "",
            "progressPercent": int(row.progress_percent or 0),
            "llmModelId": row.llm_model_id,
            "llmModelName": row.llm_model_name or "",
            "userIntent": row.user_intent,
            "healthScoreAtAnalysis": int(row.health_score_at_analysis or 0),
            "priceAtAnalysis": row.price_at_analysis,
            "currentPrice": cur_px,
            "unrealizedPnlAtAnalysis": float(row.unrealized_pnl_at_analysis or 0.0),
            "structured": structured,
            "reportMd": row.report_md or "",
            "createdAt": row.created_at.isoformat() if row.created_at else "",
            "completedAt": row.completed_at.isoformat() if row.completed_at else None,
        }

    async def create_and_run_ai_diagnosis(
        self,
        session: AsyncSession,
        user_id: str,
        scope: str = "portfolio",
        account_id: Optional[str] = None,
        position_id: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        mode: str = "deep",
        llm_model_id: Optional[int] = None,
        user_intent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建并执行 AI 持仓风控官诊断，结果持久化入库。"""
        portfolio = await self.get_portfolio_analysis(
            session=session,
            user_id=user_id,
            account_id=account_id,
        )
        detail: Optional[Dict[str, Any]] = None
        if scope == "single":
            detail = await self.get_position_detail(
                session=session,
                user_id=user_id,
                account_id=account_id,
                position_id=position_id,
                symbol=symbol,
                side=side,
            )

        llm = None
        model_name = "量化风控引擎（未配置默认 LLM）"
        try:
            if llm_model_id is not None:
                llm, llm_err, resolved_name = await build_llm_from_managed_model(session, llm_model_id, temperature=0.3)
                if resolved_name:
                    model_name = resolved_name
                elif llm_err:
                    logger.warning("持仓 AI 诊断加载指定模型失败 (id={}): {}", llm_model_id, llm_err)
            else:
                llm, llm_err, resolved_name = await resolve_default_llm(session, temperature=0.3)
                if resolved_name:
                    model_name = resolved_name
                elif llm_err:
                    logger.info("持仓 AI 诊断未命中默认模型，使用量化规则引擎: {}", llm_err)
        except Exception as exc:
            logger.warning("持仓 AI 诊断解析 LLM 失败，将使用量化风控兜底: {}", exc)

        target_pos = detail["position"] if detail else None
        acc_remark = (
            target_pos["accountRemark"]
            if target_pos
            else (
                next((a["remark"] for a in portfolio["accounts"] if a["accountId"] == account_id), None)
                or "全部实盘账号汇总"
            )
        )

        row = PositionAnalysisReportModel(
            id=str(uuid.uuid4()),
            user_id=user_id,
            account_id=target_pos["accountId"] if target_pos else account_id,
            account_remark=acc_remark,
            scope=scope,
            position_id=target_pos["id"] if target_pos else position_id,
            symbol=target_pos["symbol"] if target_pos else symbol,
            side=target_pos["side"] if target_pos else side,
            mode=mode,
            status=PositionAnalysisStatus.RUNNING.value,
            progress_step="正在执行 AI 持仓风控官诊断...",
            progress_percent=30,
            llm_model_id=llm_model_id,
            llm_model_name=model_name,
            user_intent=(user_intent or "").strip() or None,
            health_score_at_analysis=int(portfolio["health"]["total"]),
            price_at_analysis=target_pos["markPrice"] if target_pos else None,
            current_price=target_pos["markPrice"] if target_pos else None,
            unrealized_pnl_at_analysis=(
                float(target_pos["unrealizedPnl"]) if target_pos else float(portfolio["kpis"]["totalUnrealizedPnl"])
            ),
            position_snapshot_json=target_pos if target_pos else portfolio["kpis"],
        )
        session.add(row)
        await session.commit()

        try:
            structured, report_md = await run_position_ai_diagnosis_pipeline(
                llm=llm,
                scope=scope,
                mode=mode,
                portfolio=portfolio,
                detail=detail,
                user_intent=user_intent,
            )
            row.status = PositionAnalysisStatus.COMPLETED.value
            row.progress_step = "持仓深度诊断已完成"
            row.progress_percent = 100
            row.verdict_action = structured["verdictAction"]
            row.verdict_label = structured["verdictLabel"]
            row.confidence = int(structured["confidence"])
            row.executive_summary = structured["executiveSummary"]
            row.structured_json = structured
            row.report_md = report_md
            row.completed_at = datetime.now()
            await session.commit()
            await session.refresh(row)
            return self.serialize_report(row)
        except Exception as exc:
            row.status = PositionAnalysisStatus.FAILED.value
            row.error_message = str(exc)
            row.progress_step = "诊断失败"
            await session.commit()
            raise

    async def list_reports(
        self,
        session: AsyncSession,
        user_id: str,
        scope: Optional[str] = None,
        symbol: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        conds = [PositionAnalysisReportModel.user_id == user_id]
        if scope:
            conds.append(PositionAnalysisReportModel.scope == scope)
        if symbol and symbol.strip():
            conds.append(PositionAnalysisReportModel.symbol.ilike(f"%{symbol.strip()}%"))

        total = int(
            (await session.execute(select(func.count(PositionAnalysisReportModel.id)).where(and_(*conds)))).scalar()
            or 0
        )
        stmt = (
            select(PositionAnalysisReportModel)
            .where(and_(*conds))
            .order_by(desc(PositionAnalysisReportModel.created_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await session.execute(stmt)).scalars().all())
        return {
            "list": [self.serialize_report_list_item(r) for r in rows],
            "total": total,
        }

    async def get_report_detail(
        self,
        session: AsyncSession,
        user_id: str,
        report_id: str,
        refresh_live_price: bool = True,
    ) -> Optional[Dict[str, Any]]:
        row = (
            await session.execute(
                select(PositionAnalysisReportModel).where(
                    and_(
                        PositionAnalysisReportModel.id == report_id,
                        PositionAnalysisReportModel.user_id == user_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if not row:
            return None

        live_px: Optional[float] = None
        if refresh_live_price and row.symbol:
            try:
                norm_sym, _, _ = normalize_research_symbol(row.symbol)
                ticker = await self._okx_public.get_ticker(norm_sym, timeout=4.0)
                if ticker and ticker.get("last"):
                    live_px = _sf(ticker.get("last"))
            except Exception:
                pass
        return self.serialize_report(row, live_price=live_px)

    async def delete_report(
        self,
        session: AsyncSession,
        user_id: str,
        report_id: str,
    ) -> bool:
        row = (
            await session.execute(
                select(PositionAnalysisReportModel).where(
                    and_(
                        PositionAnalysisReportModel.id == report_id,
                        PositionAnalysisReportModel.user_id == user_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if not row:
            return False
        await session.delete(row)
        await session.commit()
        return True
