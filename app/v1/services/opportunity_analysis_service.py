#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
机会分析业务服务层

负责：
1. 手动触发全市场机会扫描并落库快照（覆盖加密永续、加密现货、美股永续）
2. 历史扫描查询与最近快照读取（实时附加每个标的的全局自选状态）
3. 按需生成 AI 机会快评（单次 LLM 调用，高性价比）
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from loguru import logger
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud import favorite_symbol_crud
from app.v1.services.deep_research_pipeline import (
    extract_llm_text,
    is_llm_error_reply,
    parse_json_payload,
)
from app.v1.services.managed_llm_service import (
    build_llm_from_managed_model,
    resolve_default_llm,
)
from app.v1.services.opportunity_scanner import OpportunityScanner
from models.inner_models.opportunity_analysis_model import (
    OpportunityScanRunModel,
    OpportunityScanStatus,
)


class OpportunityAnalysisService:
    """机会分析服务"""

    def __init__(self, scanner: Optional[OpportunityScanner] = None) -> None:
        self._scanner = scanner or OpportunityScanner()

    async def _get_user_favorite_symbol_sets(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> Set[str]:
        rows = await favorite_symbol_crud.get_user_favorites(session, user_id)
        symbols: Set[str] = set()
        for row in rows:
            if row.symbol:
                symbols.add(row.symbol.upper())
        return symbols

    @staticmethod
    def _decorate_signals_with_favorites(
        signals: List[Dict[str, Any]],
        fav_symbols: Set[str],
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for sig in signals:
            item = dict(sig)
            sym = str(item.get("symbol") or "").upper()
            canon = str(item.get("canonicalSymbol") or "").upper()
            is_fav = (sym in fav_symbols) or (item.get("instType") == "SPOT" and canon in fav_symbols)
            item["isFavorite"] = is_fav
            out.append(item)
        return out

    @classmethod
    def serialize_summary(cls, row: OpportunityScanRunModel) -> Dict[str, Any]:
        regime = row.market_regime_json if isinstance(row.market_regime_json, dict) else {}
        return {
            "id": row.id,
            "marketScope": row.market_scope,
            "scenario": row.scenario,
            "timeframe": row.timeframe,
            "direction": row.direction,
            "minVolumeUsdt": float(row.min_volume_usdt or 0.0),
            "status": row.status,
            "scannedUniverseCount": int(row.scanned_universe_count or 0),
            "analyzedCandidateCount": int(row.analyzed_candidate_count or 0),
            "opportunityCount": int(row.opportunity_count or 0),
            "durationMs": int(row.duration_ms or 0),
            "regimeLabel": regime.get("regimeLabel", ""),
            "hasAiBrief": bool(row.ai_brief_json),
            "llmModelName": row.llm_model_name or "",
            "errorMessage": row.error_message,
            "createdAt": row.created_at.isoformat() if row.created_at else "",
        }

    @classmethod
    def serialize_detail(
        cls,
        row: OpportunityScanRunModel,
        fav_symbols: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        raw_signals = row.signals_json if isinstance(row.signals_json, list) else []
        signals = (
            cls._decorate_signals_with_favorites(raw_signals, fav_symbols)
            if fav_symbols is not None
            else raw_signals
        )
        return {
            **cls.serialize_summary(row),
            "marketRegime": row.market_regime_json if isinstance(row.market_regime_json, dict) else {},
            "signals": signals,
            "aiBrief": row.ai_brief_json if isinstance(row.ai_brief_json, dict) else None,
        }

    async def run_scan(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        market_scope: str = "all",
        scenario: str = "all",
        timeframe: str = "4h",
        direction: str = "all",
        min_volume_usdt: float = 5_000_000.0,
        max_candidates: int = 32,
        limit: int = 24,
        keyword: Optional[str] = None,
    ) -> Dict[str, Any]:
        """手动执行一次全市场机会扫描并持久化快照。"""
        scan_result = await self._scanner.scan(
            session=session,
            user_id=user_id,
            market_scope=market_scope,
            scenario=scenario,
            timeframe=timeframe,
            direction=direction,
            min_volume_usdt=min_volume_usdt,
            max_candidates=max_candidates,
            limit=limit,
            keyword=keyword,
        )

        record = OpportunityScanRunModel(
            id=str(uuid.uuid4()),
            user_id=user_id,
            market_scope=market_scope,
            scenario=scenario,
            timeframe=timeframe,
            direction=direction,
            min_volume_usdt=min_volume_usdt,
            status=OpportunityScanStatus.COMPLETED.value,
            scanned_universe_count=int(scan_result["scannedUniverseCount"]),
            analyzed_candidate_count=int(scan_result["analyzedCandidateCount"]),
            opportunity_count=int(scan_result["opportunityCount"]),
            duration_ms=int(scan_result["durationMs"]),
            market_regime_json=scan_result["marketRegime"],
            signals_json=scan_result["signals"],
            ai_brief_json=None,
            created_at=datetime.now(),
        )
        session.add(record)
        await session.commit()
        await session.refresh(record)

        fav_symbols = await self._get_user_favorite_symbol_sets(session, user_id)
        return self.serialize_detail(record, fav_symbols=fav_symbols)

    async def get_latest_scan(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> Optional[Dict[str, Any]]:
        q = (
            select(OpportunityScanRunModel)
            .where(OpportunityScanRunModel.user_id == user_id)
            .order_by(desc(OpportunityScanRunModel.created_at))
            .limit(1)
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            return None
        fav_symbols = await self._get_user_favorite_symbol_sets(session, user_id)
        return self.serialize_detail(row, fav_symbols=fav_symbols)

    async def get_scan_detail(
        self,
        session: AsyncSession,
        user_id: str,
        scan_id: str,
    ) -> Optional[Dict[str, Any]]:
        q = select(OpportunityScanRunModel).where(
            and_(
                OpportunityScanRunModel.id == scan_id,
                OpportunityScanRunModel.user_id == user_id,
            )
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            return None
        fav_symbols = await self._get_user_favorite_symbol_sets(session, user_id)
        return self.serialize_detail(row, fav_symbols=fav_symbols)

    async def list_scans(
        self,
        session: AsyncSession,
        user_id: str,
        page: int = 1,
        page_size: int = 15,
    ) -> Dict[str, Any]:
        cond = [OpportunityScanRunModel.user_id == user_id]
        total = int(
            (await session.execute(select(func.count(OpportunityScanRunModel.id)).where(and_(*cond)))).scalar() or 0
        )
        offset = max(0, (page - 1) * page_size)
        rows = list(
            (
                await session.execute(
                    select(OpportunityScanRunModel)
                    .where(and_(*cond))
                    .order_by(desc(OpportunityScanRunModel.created_at))
                    .offset(offset)
                    .limit(page_size)
                )
            ).scalars().all()
        )
        return {
            "list": [self.serialize_summary(r) for r in rows],
            "total": total,
            "page": page,
            "pageSize": page_size,
        }

    async def delete_scan(
        self,
        session: AsyncSession,
        user_id: str,
        scan_id: str,
    ) -> bool:
        q = select(OpportunityScanRunModel).where(
            and_(
                OpportunityScanRunModel.id == scan_id,
                OpportunityScanRunModel.user_id == user_id,
            )
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            return False
        await session.delete(row)
        await session.commit()
        return True

    async def _resolve_llm(
        self,
        session: AsyncSession,
        llm_model_id: Optional[int],
    ):
        if llm_model_id is not None:
            llm, err, display_name = await build_llm_from_managed_model(
                session=session,
                model_id=llm_model_id,
                temperature=0.3,
            )
            if not llm:
                raise ValueError(err or "所选模型不可用，请在模型管理中检查配置")
            return llm, display_name or f"model-{llm_model_id}"

        llm, err, display_name = await resolve_default_llm(session=session, temperature=0.3)
        if not llm:
            raise ValueError(err or "未配置可用默认模型，请先在「系统管理 -> 模型管理」设置默认模型")
        return llm, display_name or "默认模型"

    async def generate_ai_brief(
        self,
        session: AsyncSession,
        user_id: str,
        scan_id: str,
        *,
        llm_model_id: Optional[int] = None,
        top_n: int = 8,
    ) -> Dict[str, Any]:
        """按需调用 LLM 对本次扫描 Top 候选做高性价比机会快评。"""
        q = select(OpportunityScanRunModel).where(
            and_(
                OpportunityScanRunModel.id == scan_id,
                OpportunityScanRunModel.user_id == user_id,
            )
        )
        row = (await session.execute(q)).scalar_one_or_none()
        if not row:
            raise ValueError("扫描记录不存在")

        signals = row.signals_json if isinstance(row.signals_json, list) else []
        if not signals:
            raise ValueError("本次扫描无候选机会，无法生成 AI 快评")

        llm, model_name = await self._resolve_llm(session, llm_model_id)
        regime = row.market_regime_json if isinstance(row.market_regime_json, dict) else {}

        compact_candidates = []
        for s in signals[:top_n]:
            compact_candidates.append({
                "symbol": s.get("symbol"),
                "name": s.get("name"),
                "assetClass": s.get("assetClass"),
                "instType": s.get("instType"),
                "direction": s.get("direction"),
                "totalScore": s.get("totalScore"),
                "tags": s.get("tags"),
                "latestPrice": s.get("latestPrice"),
                "change24h": s.get("change24h"),
                "volRatio": s.get("volRatio"),
                "rsi14": s.get("rsi14"),
                "fundingRatePct": s.get("fundingRatePct"),
                "relativeAlpha": s.get("relativeAlpha"),
                "entryZone": s.get("entryZone"),
                "invalidationPrice": s.get("invalidationPrice"),
                "targetPrice": s.get("targetPrice"),
                "rrRatio": s.get("rrRatio"),
                "thesis": s.get("thesis"),
                "newsTitles": [n.get("title") for n in (s.get("newsMatches") or [])[:2]],
            })

        prompt = (
            "你是一位资深加密货币与美股量化交易员。以下是系统刚完成的全市场机会扫描结果（包含加密永续、加密现货与美股永续）。"
            "请基于客观量化数据输出简洁、可执行的中文机会快评，严格以 JSON 对象返回，不要输出多余文本。\n\n"
            f"市场体制快照：{json.dumps(regime, ensure_ascii=False)}\n"
            f"主周期：{row.timeframe}，Top 候选列表：{json.dumps(compact_candidates, ensure_ascii=False)}\n\n"
            "请严格返回如下 JSON 结构：\n"
            "{\n"
            '  "marketTheme": "一句话概括当前市场主线与资金风格（40-80字）",\n'
            '  "topPicks": [\n'
            "    {\n"
            '      "symbol": "必须来自候选列表的原始symbol",\n'
            '      "action": "做多观察 / 做空观察 / 变盘埋伏",\n'
            '      "conviction": "高 / 中",\n'
            '      "reason": "为何排在前列（结合量价/共振/费率/消息面，40-70字）",\n'
            '      "riskNote": "核心风险或失效条件（20-40字）"\n'
            "    }\n"
            "  ],\n"
            '  "riskWarnings": ["当前最需要注意的1-3条全局风险提示"]\n'
            "}\n"
            "要求：topPicks 精选 3 个最具性价比的标的，不可编造候选列表外的价格或标的。"
        )

        raw = await llm.ainvoke(prompt)
        text = extract_llm_text(raw)
        if not text or is_llm_error_reply(text):
            raise RuntimeError(text or "LLM 返回空内容，请检查模型服务状态")

        parsed = parse_json_payload(text)
        if not isinstance(parsed, dict):
            parsed = {
                "marketTheme": text[:240],
                "topPicks": [],
                "riskWarnings": ["AI 未严格按 JSON 格式返回，已展示原始摘要。"],
            }

        brief = {
            "marketTheme": str(parsed.get("marketTheme") or "").strip(),
            "topPicks": parsed.get("topPicks") if isinstance(parsed.get("topPicks"), list) else [],
            "riskWarnings": parsed.get("riskWarnings") if isinstance(parsed.get("riskWarnings"), list) else [],
            "modelName": model_name,
            "generatedAt": datetime.now().isoformat(),
        }
        row.ai_brief_json = brief
        row.llm_model_name = model_name
        await session.commit()
        await session.refresh(row)

        fav_symbols = await self._get_user_favorite_symbol_sets(session, user_id)
        return self.serialize_detail(row, fav_symbols=fav_symbols)
