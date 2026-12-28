#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判业务服务层

负责：
1. 研报记录持久化 CRUD（用户隔离）
2. 同步 / 异步多阶段流水线编排与实时进度落库
3. 详情查看时的现价复验（轻量级实时 Ticker 刷新，失败静默降级）
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from loguru import logger
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.services.deep_research_data import (
    OkxPublicResearchClient,
    collect_market_and_derivatives_snapshot,
    fetch_relevant_news_items,
    normalize_research_symbol,
    round_price,
)
from app.v1.services.deep_research_pipeline import run_deep_research_llm_pipeline
from app.v1.services.managed_llm_service import (
    build_llm_from_managed_model,
    resolve_default_llm,
)
from models.inner_models.deep_research_model import (
    DeepResearchBias,
    DeepResearchReportModel,
    DeepResearchStatus,
)


_BACKGROUND_TASKS: Set[asyncio.Task] = set()


def _empty_structured_payload() -> Dict[str, Any]:
    return {
        "executiveSummary": "",
        "horizons": [],
        "keyLevels": {
            "strongResistance": [],
            "pivotPrice": 0.0,
            "strongSupport": [],
            "watchZone": None,
            "invalidationPrice": None,
        },
        "bullArguments": [],
        "bearArguments": [],
        "scenarios": [],
        "riskWarnings": [],
        "actionableChecklist": [],
    }


def _empty_kline_series() -> Dict[str, List[Dict[str, Any]]]:
    return {"15m": [], "1h": [], "4h": [], "1d": []}


class DeepResearchService:
    """深度研判业务服务"""

    def __init__(self, okx_client: Optional[OkxPublicResearchClient] = None) -> None:
        self._okx_client = okx_client or OkxPublicResearchClient()

    @staticmethod
    def serialize_list_item(row: DeepResearchReportModel) -> Dict[str, Any]:
        structured = row.structured_json if isinstance(row.structured_json, dict) else {}
        summary = (row.executive_summary or "").strip() or str(structured.get("executiveSummary") or "")
        return {
            "id": row.id,
            "symbol": row.symbol,
            "mode": row.mode,
            "status": row.status,
            "llmModelName": row.llm_model_name or "",
            "priceAtAnalysis": float(row.price_at_analysis or 0.0),
            "currentPrice": float(row.current_price or row.price_at_analysis or 0.0),
            "overallBias": row.overall_bias or DeepResearchBias.NEUTRAL.value,
            "confidence": int(row.confidence or 0),
            "executiveSummary": summary,
            "errorMessage": row.error_message,
            "createdAt": row.created_at.isoformat() if row.created_at else "",
            "completedAt": row.completed_at.isoformat() if row.completed_at else None,
        }

    @staticmethod
    def serialize_report(
        row: DeepResearchReportModel,
        live_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        kline_raw = row.kline_series_json if isinstance(row.kline_series_json, dict) else {}
        kline_series = {
            tf: (kline_raw.get(tf) if isinstance(kline_raw.get(tf), list) else [])
            for tf in ("15m", "1h", "4h", "1d")
        }
        structured_raw = row.structured_json if isinstance(row.structured_json, dict) else {}
        structured = {**_empty_structured_payload(), **structured_raw}
        if not structured.get("executiveSummary") and row.executive_summary:
            structured["executiveSummary"] = row.executive_summary

        cur_price = (
            float(live_price)
            if live_price is not None and live_price > 0
            else float(row.current_price or row.price_at_analysis or 0.0)
        )
        return {
            "id": row.id,
            "symbol": row.symbol,
            "instType": row.inst_type if row.inst_type in ("SWAP", "SPOT") else "SWAP",
            "mode": row.mode,
            "status": row.status,
            "progressStep": row.progress_step or "",
            "progressPercent": int(row.progress_percent or 0),
            "llmModelId": row.llm_model_id,
            "llmModelName": row.llm_model_name or "",
            "newsAgentIds": row.news_agent_ids if isinstance(row.news_agent_ids, list) else [],
            "customContext": row.custom_context,
            "priceAtAnalysis": float(row.price_at_analysis or 0.0),
            "currentPrice": cur_price,
            "change24hPct": float(row.change_24h_pct or 0.0),
            "overallBias": row.overall_bias or DeepResearchBias.NEUTRAL.value,
            "confidence": int(row.confidence or 0),
            "timeframes": row.timeframes_json if isinstance(row.timeframes_json, list) else [],
            "klineSeries": kline_series,
            "derivatives": row.derivatives_json if isinstance(row.derivatives_json, dict) else None,
            "newsItems": row.news_items_json if isinstance(row.news_items_json, list) else [],
            "structured": structured,
            "reportMd": row.report_md or "",
            "errorMessage": row.error_message,
            "createdAt": row.created_at.isoformat() if row.created_at else "",
            "completedAt": row.completed_at.isoformat() if row.completed_at else None,
        }

    async def _resolve_llm(
        self,
        session: AsyncSession,
        llm_model_id: Optional[int] = None,
    ) -> Tuple[Any, Optional[int], str]:
        """解析模型管理中的 LLM 实例（优先指定 ID，否则走默认模型）。"""
        if llm_model_id is not None:
            llm, err, display_name = await build_llm_from_managed_model(
                session=session,
                llm_model_id=llm_model_id,
                temperature=0.3,
            )
            if not llm:
                raise ValueError(err or f"模型 id={llm_model_id} 不可用，请检查「模型管理」配置")
            return llm, llm_model_id, display_name or f"model-{llm_model_id}"

        llm, err, display_name = await resolve_default_llm(session=session, temperature=0.3)
        if not llm:
            raise ValueError(err or "未配置可用默认模型，请先在「系统管理 -> 模型管理」设置默认模型")
        return llm, None, display_name or "默认模型"

    async def list_reports(
        self,
        session: AsyncSession,
        user_id: str,
        symbol: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        cond = [DeepResearchReportModel.user_id == user_id]
        if symbol and symbol.strip():
            kw = f"%{symbol.strip().upper()}%"
            cond.append(DeepResearchReportModel.symbol.like(kw))

        total_q = select(func.count(DeepResearchReportModel.id)).where(and_(*cond))
        total = int((await session.execute(total_q)).scalar() or 0)

        offset = max(0, (page - 1) * page_size)
        rows_q = (
            select(DeepResearchReportModel)
            .where(and_(*cond))
            .order_by(desc(DeepResearchReportModel.created_at))
            .offset(offset)
            .limit(page_size)
        )
        rows = list((await session.execute(rows_q)).scalars().all())
        return {
            "list": [self.serialize_list_item(r) for r in rows],
            "total": total,
        }

    async def get_report_detail(
        self,
        session: AsyncSession,
        user_id: str,
        report_id: str,
        refresh_live_price: bool = True,
    ) -> Optional[Dict[str, Any]]:
        q = select(DeepResearchReportModel).where(
            and_(
                DeepResearchReportModel.id == report_id,
                DeepResearchReportModel.user_id == user_id,
            )
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            return None

        live_price: Optional[float] = None
        if refresh_live_price and row.status == DeepResearchStatus.COMPLETED.value and row.symbol:
            try:
                ticker = await self._okx_client.get_ticker(row.symbol, timeout=2.5)
                if ticker and ticker.get("last"):
                    px = float(ticker["last"])
                    if px > 0:
                        live_price = round_price(px, px)
            except Exception:
                live_price = None

        return self.serialize_report(row, live_price=live_price)

    async def delete_report(
        self,
        session: AsyncSession,
        user_id: str,
        report_id: str,
    ) -> bool:
        q = select(DeepResearchReportModel).where(
            and_(
                DeepResearchReportModel.id == report_id,
                DeepResearchReportModel.user_id == user_id,
            )
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            return False
        await session.delete(row)
        await session.commit()
        return True

    async def create_and_run(
        self,
        session: AsyncSession,
        user_id: str,
        symbol: str,
        mode: str = "deep",
        llm_model_id: Optional[int] = None,
        news_agent_ids: Optional[Sequence[str]] = None,
        custom_context: Optional[str] = None,
        async_run: bool = False,
        db: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        创建深度研判任务并执行：
        - async_run=True 且传入 db 时：立即落库并返回 running 状态，后台任务实时推进阶段进度。
        - async_run=False：同步执行完整流水线并返回最终结果。
        """
        norm_symbol, inst_type, base_ccy = normalize_research_symbol(symbol)
        clean_mode = "standard" if str(mode).lower() == "standard" else "deep"
        clean_news_ids = [str(i).strip() for i in (news_agent_ids or []) if str(i).strip()]
        clean_context = (custom_context or "").strip() or None

        # 前置校验并解析模型，配置异常时快速报错给用户
        llm, resolved_model_id, model_name = await self._resolve_llm(
            session=session,
            llm_model_id=llm_model_id,
        )

        report_id = str(uuid.uuid4())
        now = datetime.now()
        record = DeepResearchReportModel(
            id=report_id,
            user_id=user_id,
            symbol=norm_symbol,
            inst_type=inst_type,
            mode=clean_mode,
            status=DeepResearchStatus.RUNNING.value,
            progress_step="正在采集 1d / 4h / 1h / 15m 多周期 K 线与共振指标...",
            progress_percent=16,
            llm_model_id=resolved_model_id,
            llm_model_name=model_name,
            news_agent_ids=clean_news_ids,
            custom_context=clean_context,
            price_at_analysis=0.0,
            current_price=0.0,
            change_24h_pct=0.0,
            overall_bias=DeepResearchBias.NEUTRAL.value,
            confidence=50,
            executive_summary="",
            timeframes_json=[],
            kline_series_json=_empty_kline_series(),
            derivatives_json=None,
            news_items_json=[],
            structured_json=_empty_structured_payload(),
            report_md="",
            error_message=None,
            created_at=now,
            completed_at=None,
        )
        session.add(record)
        await session.commit()
        await session.refresh(record)

        if async_run and db is not None:
            task = asyncio.create_task(
                self._run_background_pipeline(
                    db=db,
                    report_id=report_id,
                    user_id=user_id,
                    symbol=norm_symbol,
                    inst_type=inst_type,
                    base_ccy=base_ccy,
                    mode=clean_mode,
                    llm=llm,
                    model_name=model_name,
                    news_agent_ids=clean_news_ids,
                    custom_context=clean_context,
                )
            )
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)
            return self.serialize_report(record)

        # 同步模式：直接在当前会话完成全流水线
        return await self._execute_pipeline_inline(
            session=session,
            record=record,
            user_id=user_id,
            symbol=norm_symbol,
            inst_type=inst_type,
            base_ccy=base_ccy,
            mode=clean_mode,
            llm=llm,
            model_name=model_name,
            news_agent_ids=clean_news_ids,
            custom_context=clean_context,
        )

    async def _update_progress_in_bg(
        self,
        db: Any,
        report_id: str,
        step: str,
        percent: int,
    ) -> None:
        try:
            async with db.get_session() as s:
                row = (
                    await s.execute(
                        select(DeepResearchReportModel).where(DeepResearchReportModel.id == report_id)
                    )
                ).scalar_one_or_none()
                if row and row.status == DeepResearchStatus.RUNNING.value:
                    row.progress_step = step
                    row.progress_percent = percent
                    await s.commit()
        except Exception as exc:
            logger.debug("更新深度研判进度失败 (id={}): {}", report_id, exc)

    async def _run_background_pipeline(
        self,
        db: Any,
        report_id: str,
        user_id: str,
        symbol: str,
        inst_type: str,
        base_ccy: str,
        mode: str,
        llm: Any,
        model_name: str,
        news_agent_ids: List[str],
        custom_context: Optional[str],
    ) -> None:
        try:
            await self._update_progress_in_bg(
                db,
                report_id,
                "正在采集 1d / 4h / 1h / 15m 多周期 K 线与衍生品资金情绪..."
                if inst_type == "SWAP"
                else "正在采集 1d / 4h / 1h / 15m 多周期 K 线与共振指标...",
                28,
            )
            async with db.get_session() as s:
                snapshot = await collect_market_and_derivatives_snapshot(
                    symbol=symbol,
                    inst_type=inst_type,  # type: ignore[arg-type]
                    base_ccy=base_ccy,
                    session=s,
                    client=self._okx_client,
                )
                row = (
                    await s.execute(
                        select(DeepResearchReportModel).where(DeepResearchReportModel.id == report_id)
                    )
                ).scalar_one_or_none()
                if row:
                    self._apply_market_snapshot(row, snapshot)
                    row.progress_step = "正在检索「消息面分析」本地资讯库与宏观事件..."
                    row.progress_percent = 56
                    await s.commit()

            async with db.get_session() as s:
                news_items = await fetch_relevant_news_items(
                    session=s,
                    user_id=user_id,
                    base_ccy=base_ccy,
                    news_agent_ids=news_agent_ids,
                    custom_context=custom_context,
                )

            async def _on_llm_progress(step: str, pct: int) -> None:
                await self._update_progress_in_bg(db, report_id, step, pct)

            bundle = await run_deep_research_llm_pipeline(
                llm=llm,
                model_name=model_name,
                mode=mode,
                snapshot=snapshot,
                news_items=news_items,
                custom_context=custom_context,
                on_progress=_on_llm_progress,
            )

            async with db.get_session() as s:
                row = (
                    await s.execute(
                        select(DeepResearchReportModel).where(DeepResearchReportModel.id == report_id)
                    )
                ).scalar_one_or_none()
                if not row:
                    return
                self._apply_completed_result(row, snapshot, bundle)
                await s.commit()
            logger.info("深度研判后台任务完成: id={}, symbol={}, bias={}", report_id, symbol, bundle["overallBias"])
        except Exception as exc:
            logger.error("深度研判后台任务失败 (id={}, symbol={}): {}", report_id, symbol, exc)
            try:
                async with db.get_session() as s:
                    row = (
                        await s.execute(
                            select(DeepResearchReportModel).where(DeepResearchReportModel.id == report_id)
                        )
                    ).scalar_one_or_none()
                    if row:
                        row.status = DeepResearchStatus.FAILED.value
                        row.progress_step = "深度研判执行失败"
                        row.error_message = str(exc)[:1000]
                        await s.commit()
            except Exception as inner_exc:
                logger.error("写入深度研判失败状态异常 (id={}): {}", report_id, inner_exc)

    async def _execute_pipeline_inline(
        self,
        session: AsyncSession,
        record: DeepResearchReportModel,
        user_id: str,
        symbol: str,
        inst_type: str,
        base_ccy: str,
        mode: str,
        llm: Any,
        model_name: str,
        news_agent_ids: List[str],
        custom_context: Optional[str],
    ) -> Dict[str, Any]:
        try:
            snapshot = await collect_market_and_derivatives_snapshot(
                symbol=symbol,
                inst_type=inst_type,  # type: ignore[arg-type]
                base_ccy=base_ccy,
                session=session,
                client=self._okx_client,
            )
            self._apply_market_snapshot(record, snapshot)
            news_items = await fetch_relevant_news_items(
                session=session,
                user_id=user_id,
                base_ccy=base_ccy,
                news_agent_ids=news_agent_ids,
                custom_context=custom_context,
            )
            bundle = await run_deep_research_llm_pipeline(
                llm=llm,
                model_name=model_name,
                mode=mode,
                snapshot=snapshot,
                news_items=news_items,
                custom_context=custom_context,
            )
            self._apply_completed_result(record, snapshot, bundle)
            await session.commit()
            await session.refresh(record)
            return self.serialize_report(record)
        except Exception as exc:
            record.status = DeepResearchStatus.FAILED.value
            record.progress_step = "深度研判执行失败"
            record.error_message = str(exc)[:1000]
            await session.commit()
            raise

    @staticmethod
    def _apply_market_snapshot(
        row: DeepResearchReportModel,
        snapshot: Dict[str, Any],
    ) -> None:
        row.price_at_analysis = float(snapshot["priceAtAnalysis"])
        row.current_price = float(snapshot["currentPrice"])
        row.change_24h_pct = float(snapshot["change24hPct"])
        row.timeframes_json = snapshot["timeframes"]
        row.kline_series_json = snapshot["klineSeries"]
        row.derivatives_json = snapshot["derivatives"]

    @staticmethod
    def _apply_completed_result(
        row: DeepResearchReportModel,
        snapshot: Dict[str, Any],
        bundle: Dict[str, Any],
    ) -> None:
        now = datetime.now()
        row.status = DeepResearchStatus.COMPLETED.value
        row.progress_step = "深度研判已完成"
        row.progress_percent = 100
        row.price_at_analysis = float(snapshot["priceAtAnalysis"])
        row.current_price = float(snapshot["currentPrice"])
        row.change_24h_pct = float(snapshot["change24hPct"])
        row.overall_bias = bundle["overallBias"]
        row.confidence = int(bundle["confidence"])
        row.executive_summary = bundle["structured"]["executiveSummary"]
        row.timeframes_json = bundle["timeframes"]
        row.kline_series_json = snapshot["klineSeries"]
        row.derivatives_json = bundle["derivatives"]
        row.news_items_json = bundle["newsItems"]
        row.structured_json = bundle["structured"]
        row.report_md = bundle["reportMd"]
        row.error_message = None
        row.completed_at = now
