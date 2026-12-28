#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
AI 辅助复盘诊断服务（Phase 3）
复用「模型管理」统一 LLM 通道，为单笔实盘交易与日/周/月周期复盘生成客观诊断报告。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from loguru import logger
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.services.managed_llm_service import (
    build_llm_from_managed_model,
    resolve_default_llm,
)
from app.v1.services.trade_trajectory_analytics import resolve_period_window
from app.v1.services.trade_trajectory_service import (
    EMOTION_PRESETS,
    TradeTrajectoryService,
)
from models.inner_models.trade_trajectory_model import (
    PeriodicReviewModel,
    TradeReviewModel,
)


ACTION_CN_MAP = {
    "open_long": "开多",
    "close_long": "平多",
    "open_short": "开空",
    "close_short": "平空",
    "buy": "买入",
    "sell": "卖出",
}

PERIOD_CN_MAP = {
    "daily": "日复盘",
    "weekly": "周复盘",
    "monthly": "月复盘",
}


def _extract_llm_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    content = getattr(raw, "content", None)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "\n".join(parts).strip()
    return str(raw).strip()


def _emotion_cn(code: Optional[str]) -> str:
    if not code:
        return "未填写"
    for item in EMOTION_PRESETS:
        if item["value"] == code:
            return item["label"]
    return code


def build_trade_review_prompt(
    trade: Dict[str, Any],
    kline_ctx: Optional[Dict[str, Any]] = None,
) -> str:
    """构造单笔交易 AI 复盘诊断 Prompt。"""
    action_cn = ACTION_CN_MAP.get(trade.get("action", ""), trade.get("action", ""))
    source_cn = (
        f"AI Agent（{(trade.get('agentContext') or {}).get('agentName') or '交易员'}）"
        if trade.get("source") == "agent"
        else "手工交易"
    )

    lines = [
        "你是一位经验丰富、客观克制的资深数字资产实盘交易复盘教练。",
        "请基于以下真实成交事实、行情窗口上下文与交易员记录，给出结构化、可落地的交易复盘诊断（中文 Markdown 输出，不要编造未给出的价格或新闻）。",
        "",
        "## 一、成交基本事实",
        f"- 交易对：{trade.get('symbol')}（{trade.get('instType') or '未知类型'}）",
        f"- 账户：{trade.get('accountRemark')}（{str(trade.get('exchange') or '').upper()}）",
        f"- 交易动作：{action_cn}（方向：{trade.get('side')}，来源：{source_cn}）",
        f"- 成交时间：{trade.get('executedAt')}",
        f"- 成交价：{trade.get('price')}，成交量：{trade.get('quantity')}，成交额：{trade.get('amount')}",
        f"- 手续费：{trade.get('fee')} {trade.get('feeCcy') or ''}",
        f"- 已实现盈亏：{trade.get('realizedPnl')}",
    ]

    if kline_ctx and kline_ctx.get("klines"):
        lines.extend(
            [
                "",
                "## 二、成交前后 K 线行情窗口",
                f"- 回放周期：{kline_ctx.get('interval')}（共 {len(kline_ctx.get('klines', []))} 根 K 线）",
                f"- 窗口最高价：{kline_ctx.get('windowHigh') or '-'}，窗口最低价：{kline_ctx.get('windowLow') or '-'}",
            ]
        )

    agent_ctx = trade.get("agentContext")
    if agent_ctx:
        lines.extend(
            [
                "",
                "## 三、关联 AI 交易员决策上下文",
                f"- Agent 名称：{agent_ctx.get('agentName')}",
                f"- 决策理由：{agent_ctx.get('reason') or '无'}",
            ]
        )
        if agent_ctx.get("marketThesis"):
            lines.append(f"- 当时市场观点：{agent_ctx.get('marketThesis')}")
        cot = agent_ctx.get("chainOfThought") or []
        if cot:
            lines.append("- 思维链摘要：" + " -> ".join(str(s) for s in cot[:5]))

    review = trade.get("review")
    if review:
        lines.extend(
            [
                "",
                "## 四、交易员自评与已有笔记",
                f"- 执行纪律自评：{review.get('rating') or '未评分'} / 5 星",
                f"- 当时情绪：{_emotion_cn(review.get('emotion'))}",
                f"- 亮点标签：{', '.join(review.get('positiveTags') or []) or '无'}",
                f"- 问题标签：{', '.join(review.get('negativeTags') or []) or '无'}",
                f"- 入场/操作逻辑：{review.get('entryReason') or '未填写'}",
                f"- 复盘笔记：{review.get('contentMd') or '未填写'}",
                f"- 计划改进动作：{review.get('improvementAction') or '未填写'}",
            ]
        )

    lines.extend(
        [
            "",
            "## 输出要求（严格按以下 4 节 Markdown 输出，精炼务实，约 350~600 字）",
            "### 1. 执行与时机评估",
            "结合成交价、盈亏、手续费占比及窗口高低点（如有），客观评估这笔操作的时机与执行效率。",
            "### 2. 风控与盈亏诊断",
            "指出仓位、止盈/止损或持有节奏上的关键亮点与潜在风险（如卖飞、扛单或摩擦成本偏高）。",
            "### 3. 情绪与纪律盲点",
            "结合自评情绪/标签或 AI 决策逻辑，指出需要警惕的心理偏差或认知盲区。",
            "### 4. 下次可执行改进清单",
            "给出 2~3 条具体、可量化检验的改进规则（避免空泛鸡汤）。",
        ]
    )
    return "\n".join(lines)


def build_periodic_report_prompt(workspace: Dict[str, Any]) -> str:
    """构造日/周/月周期 AI 复盘报告 Prompt。"""
    period = workspace["period"]
    stats = workspace["stats"]
    period_cn = PERIOD_CN_MAP.get(period.get("periodType", ""), "周期复盘")

    lines = [
        "你是一位专业、客观的量化与实盘交易复盘导师。",
        f"请基于以下【{period.get('label')}】({period_cn}) 的真实实盘交易聚合数据与复盘记录，生成一份结构化、有洞察力的周期复盘报告（中文 Markdown）。",
        "",
        "## 一、周期核心绩效",
        f"- 周期：{period.get('label')}（{period.get('periodKey')}）",
        f"- 成交笔数：{stats.get('totalTrades')} 笔（平仓/有盈亏 {stats.get('closedTrades')} 笔）",
        f"- 净已实现盈亏：{stats.get('totalRealizedPnl')}（盈 {stats.get('winCount')} / 亏 {stats.get('lossCount')}）",
        f"- 平仓胜率：{stats.get('winRate')}%，盈亏比：{stats.get('profitFactor') if stats.get('profitFactor') is not None else '∞'}",
        f"- 累计手续费：{stats.get('totalFee')}",
        f"- 单笔复盘覆盖率：{stats.get('reviewCompletionRate')}%（平均执行纪律分：{stats.get('avgRating') or '暂无'}）",
    ]

    winners = workspace.get("topWinners") or []
    if winners:
        lines.append("\n## 二、本周期盈利 Top 交易")
        for t in winners:
            lines.append(f"- {t.get('symbol')} | {ACTION_CN_MAP.get(t.get('action', ''), t.get('action'))} | 盈亏 {t.get('realizedPnl')} | 时间 {t.get('executedAt')}")

    losers = workspace.get("topLosers") or []
    if losers:
        lines.append("\n## 三、本周期亏损 Top 交易")
        for t in losers:
            lines.append(f"- {t.get('symbol')} | {ACTION_CN_MAP.get(t.get('action', ''), t.get('action'))} | 盈亏 {t.get('realizedPnl')} | 时间 {t.get('executedAt')}")

    symbols = workspace.get("symbolBreakdown") or []
    if symbols:
        lines.append("\n## 四、交易对表现拆分")
        for s in symbols[:8]:
            lines.append(f"- {s['symbol']}：{s['tradeCount']} 笔，胜率 {s['winRate']}%，净盈亏 {s['realizedPnl']}")

    neg_tags = workspace.get("negativeTagStats") or []
    pos_tags = workspace.get("positiveTagStats") or []
    emos = workspace.get("emotionStats") or []
    if neg_tags or pos_tags or emos:
        lines.append("\n## 五、已记录的复盘归因标签与情绪")
        if neg_tags:
            lines.append("- 高频问题标签：" + "；".join(f"{t['tag']}({t['count']}次, 盈亏{t['totalPnl']})" for t in neg_tags[:6]))
        if pos_tags:
            lines.append("- 高频亮点标签：" + "；".join(f"{t['tag']}({t['count']}次, 盈亏{t['totalPnl']})" for t in pos_tags[:6]))
        if emos:
            lines.append("- 情绪分布：" + "；".join(f"{_emotion_cn(e['emotion'])}({e['count']}次, 均盈亏{e['avgPnl']})" for e in emos[:6]))

    existing_rev = workspace.get("review")
    if existing_rev:
        lines.extend(
            [
                "\n## 六、交易员本周期自写总结",
                f"- 亮点：{existing_rev.get('highlights') or '无'}",
                f"- 问题：{existing_rev.get('mistakes') or '无'}",
                f"- 计划：{existing_rev.get('nextPlan') or '无'}",
            ]
        )

    lines.extend(
        [
            "",
            "## 输出要求（按以下 4 节 Markdown 输出，数据驱动、直接指出核心杠杆点，约 500~800 字）",
            "### 1. 本周期成绩单与核心结论",
            "一句话定性本周期表现，并点明收益/回撤最核心的驱动因素。",
            "### 2. 主要失血点与行为归因",
            "聚焦亏损 Top 交易、高频错误标签、情绪与手续费损耗，找出 1~2 个最该立刻止血的问题。",
            "### 3. 可复制的优势动作",
            "从盈利标的与亮点标签中提炼值得放大的高胜率模式。",
            "### 4. 下一周期硬性纪律清单",
            "列出 3 条具体可执行的下一周期行动与风控底线。",
        ]
    )
    return "\n".join(lines)


LLM_ERROR_PREFIXES = (
    "AI服务请求失败",
    "AI服务认证失败",
    "AI服务请求参数错误",
    "AI服务请求网络错误",
    "AI服务请求超时",
    "AI服务请求连接错误",
)


def _is_llm_error_reply(text: str) -> bool:
    stripped = (text or "").strip()
    return any(stripped.startswith(prefix) for prefix in LLM_ERROR_PREFIXES)


class TradeReviewAiService:
    """交易轨迹 AI 复盘诊断服务"""

    def __init__(self, trajectory_service: Optional[TradeTrajectoryService] = None) -> None:
        self._trajectory_service = trajectory_service or TradeTrajectoryService()

    async def _resolve_llm(
        self,
        session: AsyncSession,
        llm_model_id: Optional[int] = None,
    ) -> Tuple[Any, str]:
        """优先按指定模型 ID 解析，否则走模型管理的默认模型。"""
        if llm_model_id is not None:
            llm, err, display_name = await build_llm_from_managed_model(
                session=session,
                llm_model_id=llm_model_id,
                temperature=0.35,
            )
            if not llm:
                raise ValueError(err or f"模型 id={llm_model_id} 不可用，请检查「模型管理」配置")
            return llm, display_name or f"model-{llm_model_id}"

        llm, err, display_name = await resolve_default_llm(session=session, temperature=0.35)
        if not llm:
            raise ValueError(err or "未配置可用默认模型，请先在「系统管理 -> 模型管理」设置默认模型")
        return llm, display_name or "默认模型"

    async def _invoke_llm(self, llm: Any, prompt: str) -> str:
        if hasattr(llm, "ainvoke"):
            raw = await llm.ainvoke(prompt)
        elif hasattr(llm, "invoke"):
            raw = llm.invoke(prompt)
        else:
            raw = llm(prompt)
        text = _extract_llm_text(raw)
        if not text:
            raise RuntimeError("模型返回内容为空，请稍后重试")
        if _is_llm_error_reply(text):
            raise ValueError(f"{text}（可切换其他可用模型或检查「模型管理」中的 API 额度与配置）")
        return text

    async def generate_trade_ai_review(
        self,
        session: AsyncSession,
        user_id: str,
        trade_id: str,
        llm_model_id: Optional[int] = None,
        save_to_review: bool = True,
    ) -> Dict[str, Any]:
        """为单笔实盘成交生成 AI 复盘诊断，并可选持久化到 trade_reviews。"""
        trade = await self._trajectory_service.get_trade_detail(
            session=session,
            user_id=user_id,
            trade_id=trade_id,
        )
        if not trade:
            raise ValueError("交易轨迹记录不存在或无权访问")

        # 尽量附带窗口 K 线高低点，失败时静默降级不阻塞 AI 诊断
        kline_ctx: Optional[Dict[str, Any]] = None
        try:
            kline_ctx = await self._trajectory_service.get_kline_replay(
                session=session,
                user_id=user_id,
                trade_ids=[trade_id],
                interval="auto",
                padding_bars=24,
            )
        except Exception as exc:
            logger.debug("AI 单笔复盘跳过 K 线上下文 (trade_id={}): {}", trade_id, exc)

        llm, model_name = await self._resolve_llm(session=session, llm_model_id=llm_model_id)
        prompt = build_trade_review_prompt(trade=trade, kline_ctx=kline_ctx)
        ai_md = await self._invoke_llm(llm, prompt)
        now = datetime.now()

        saved_review = None
        if save_to_review:
            rev_q = select(TradeReviewModel).where(
                and_(
                    TradeReviewModel.trade_record_id == trade_id,
                    TradeReviewModel.user_id == user_id,
                )
            )
            review = (await session.execute(rev_q)).scalar_one_or_none()
            if review:
                review.ai_review_md = ai_md
                review.ai_model_name = model_name
                review.ai_generated_at = now
            else:
                review = TradeReviewModel(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    trade_record_id=trade_id,
                    positive_tags=[],
                    negative_tags=[],
                    ai_review_md=ai_md,
                    ai_model_name=model_name,
                    ai_generated_at=now,
                    reviewed_at=now,
                )
                session.add(review)
            await session.commit()
            await session.refresh(review)
            saved_review = self._trajectory_service._serialize_review(review)

        return {
            "tradeId": trade_id,
            "aiReviewMd": ai_md,
            "modelName": model_name,
            "generatedAt": now.isoformat(),
            "review": saved_review,
        }

    async def generate_periodic_ai_report(
        self,
        session: AsyncSession,
        user_id: str,
        period_type: str,
        period_key: str,
        account_id: Optional[str] = None,
        llm_model_id: Optional[int] = None,
        save_to_review: bool = True,
    ) -> Dict[str, Any]:
        """为指定日/周/月周期生成 AI 复盘报告，并可选持久化到 periodic_reviews。"""
        workspace = await self._trajectory_service.get_periodic_review_workspace(
            session=session,
            user_id=user_id,
            period_type=period_type,
            period_key=period_key,
            account_id=account_id,
        )
        llm, model_name = await self._resolve_llm(session=session, llm_model_id=llm_model_id)
        prompt = build_periodic_report_prompt(workspace)
        ai_md = await self._invoke_llm(llm, prompt)
        now = datetime.now()

        saved_review = None
        if save_to_review:
            norm_key, label, start_dt, end_dt = resolve_period_window(period_type, period_key)
            scope = self._trajectory_service._normalize_account_scope(account_id)
            existing_q = select(PeriodicReviewModel).where(
                and_(
                    PeriodicReviewModel.user_id == user_id,
                    PeriodicReviewModel.account_scope == scope,
                    PeriodicReviewModel.period_type == period_type.lower(),
                    PeriodicReviewModel.period_key == norm_key,
                )
            )
            review = (await session.execute(existing_q)).scalar_one_or_none()
            if review:
                review.ai_summary_md = ai_md
                review.ai_model_name = model_name
                review.ai_generated_at = now
                review.summary_snapshot = workspace["stats"]
            else:
                review = PeriodicReviewModel(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    account_scope=scope,
                    period_type=period_type.lower(),
                    period_key=norm_key,
                    period_start=start_dt,
                    period_end=end_dt,
                    title=f"{label}复盘",
                    summary_snapshot=workspace["stats"],
                    ai_summary_md=ai_md,
                    ai_model_name=model_name,
                    ai_generated_at=now,
                    reviewed_at=now,
                )
                session.add(review)
            await session.commit()
            await session.refresh(review)
            saved_review = self._trajectory_service._serialize_periodic_review(review)

        return {
            "periodType": workspace["period"]["periodType"],
            "periodKey": workspace["period"]["periodKey"],
            "aiSummaryMd": ai_md,
            "modelName": model_name,
            "generatedAt": now.isoformat(),
            "review": saved_review,
        }
