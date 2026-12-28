#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析 AI 风控官与操盘策略师 LLM 推演流水线

复用 deep_research_pipeline 的健壮 LLM 调用与 JSON 解析机制：
- standard 模式：首席持仓风控官单轮综合诊断；
- deep 模式：持仓防守风控官 + 趋势操盘策略师并行评估，再由首席风控官裁决生成 If-Then 剧本。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from loguru import logger

from app.v1.services.deep_research_data import round_price
from app.v1.services.deep_research_pipeline import invoke_llm_text, parse_json_payload


ProgressCallback = Callable[[str, int], Awaitable[None]]

VALID_ACTIONS = (
    "HOLD",
    "MOVE_SL_BREAKEVEN",
    "TAKE_PROFIT_PARTIAL",
    "REDUCE_RISK",
    "SET_PROTECTION",
    "ADD_ON_PULLBACK",
    "HEDGE",
    "CLOSE_NOW",
)

ACTION_LABELS = {
    "HOLD": "结构健康，继续持有",
    "MOVE_SL_BREAKEVEN": "上移保本损锁定利润",
    "TAKE_PROFIT_PARTIAL": "分批止盈落袋",
    "REDUCE_RISK": "减仓降杠杆 + 补设止损",
    "SET_PROTECTION": "立即补设交易所止损",
    "ADD_ON_PULLBACK": "回踩关键位轻仓加仓",
    "HEDGE": "对冲保护净敞口",
    "CLOSE_NOW": "逻辑失效，建议离场",
}

VALID_URGENCY = ("low", "medium", "high", "immediate")
VALID_DIMS = ("technical", "risk", "derivatives", "news")


def build_portfolio_context_text(
    portfolio: Dict[str, Any],
    user_intent: Optional[str] = None,
) -> str:
    kpis = portfolio["kpis"]
    health = portfolio["health"]
    corr = portfolio["correlation"]
    lines = [
        "=== 实盘组合全局风控快照 ===",
        f"- 健康度综合评分: {health['total']}/100 ({health['grade']} 级 - {health['label']})",
        f"- 总权益: ${kpis['totalEquityUsd']:,.2f} | 可用: ${kpis['availableUsd']:,.2f} | 保证金占用: {kpis['marginUsagePct']:.1f}%",
        f"- 有效总杠杆: {kpis['effectiveLeverage']:.2f}x | 总名义价值: ${kpis['grossExposureUsd']:,.2f}",
        f"- 多头敞口: ${kpis['longExposureUsd']:,.2f} | 空头敞口: ${kpis['shortExposureUsd']:,.2f} | 净敞口: ${kpis['netExposureUsd']:+,.2f} ({kpis['netExposurePct']:+.1f}%)",
        f"- 等效 BTC 净敞口: ${kpis['btcEquivalentExposureUsd']:+,.2f} | HHI 集中度: {kpis['hhiConcentration']:.3f}",
        f"- 未实现总盈亏: ${kpis['totalUnrealizedPnl']:+,.2f} ({kpis['totalUnrealizedPnlPct']:+.2f}%)",
        f"- 裸仓审计: {kpis['unprotectedCount']}/{kpis['positionCount']} 笔未设止损 | 预计止损总风险: ${kpis['riskAtStopUsd']:,.2f} ({kpis['riskAtStopPct']:.2f}% 权益)",
        f"- 最近强平缓冲: {kpis['minLiqBufferAtr']}×日ATR (距强平 {kpis['minLiqDistancePct']}%)",
        f"- 预计资金费收支: 8h=${kpis['estFunding8hTotal']:+.2f} / 日=${kpis['estFundingDailyTotal']:+.2f}",
        f"- 持仓平均两两相关性: {corr.get('avgPairwiseCorr', 0):.2f}",
    ]
    if corr.get("highRiskPairs"):
        lines.append("- 同向高相关预警:")
        for pair in corr["highRiskPairs"]:
            lines.append(f"  * {pair['warning']}")

    lines.append("\n=== 逐笔持仓明细 ===")
    for pos in portfolio["positions"]:
        sl = next((o["slTriggerPx"] for o in pos["protectionOrders"] if o.get("slTriggerPx")), None)
        tp = next((o["tpTriggerPx"] for o in pos["protectionOrders"] if o.get("tpTriggerPx")), None)
        lines.append(
            f"- {pos['symbol']} | {pos['side'].upper()} {pos['lever']}x ({pos['mgnMode']}) | "
            f"名义=${pos['notional']:,.1f} | 成本={pos['costPrice']} 真实保本={pos['trueBreakevenPrice']} 现价={pos['markPrice']} | "
            f"浮盈={pos['unrealizedPnl']:+.2f} ({pos['unrealizedPnlRate']:+.1f}%) | "
            f"强平={pos['liqPrice']} (缓冲={pos['liqBufferAtr']}ATR) | "
            f"止损={sl or '无'} 止盈={tp or '无'} | 顺势={pos['alignmentScore']}/100 ({pos['alignmentStatus']}) | "
            f"日资金费={pos['estFundingDaily']:+.2f} | β={pos['betaToBtc']}"
        )

    if user_intent and user_intent.strip():
        lines.append(f"\n=== 用户补充的持仓目标 / 风控底线 ===\n{user_intent.strip()}")

    return "\n".join(lines)


def build_single_position_context_text(
    detail: Dict[str, Any],
    portfolio_health_score: int,
    user_intent: Optional[str] = None,
) -> str:
    pos = detail["position"]
    mfe = detail["mfeMae"]
    origin = detail["origin"]
    deriv = detail["derivatives"]
    qlv = detail["keyLevels"]
    sl = next((o["slTriggerPx"] for o in pos["protectionOrders"] if o.get("slTriggerPx")), None)
    tp = next((o["tpTriggerPx"] for o in pos["protectionOrders"] if o.get("tpTriggerPx")), None)

    lines = [
        "=== 单笔实盘持仓风控快照 ===",
        f"- 分析基准时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}（所有消息面均已按近 72h 严格过滤）",
        f"- 标的: {pos['symbol']} ({pos['instType']}) | 方向: {pos['side'].upper()} | 杠杆: {pos['lever']}x ({pos['mgnMode']})",
        f"- 数量: {pos['quantity']} | 名义价值: ${pos['notional']:,.2f} | 保证金: ${pos['marginUsed']:,.2f} | 账户权益: ${detail['accountEquityUsd']:,.2f}",
        f"- 开仓均价: {pos['costPrice']} | 真实保本价(含费): {pos['trueBreakevenPrice']} | 当前标记价: {pos['markPrice']}",
        f"- 未实现盈亏: ${pos['unrealizedPnl']:+,.2f} ({pos['unrealizedPnlRate']:+.2f}%) | 持仓时长: {pos['holdHours']}h",
        f"- 强平价: {pos['liqPrice']} | 距强平: {pos['liqDistancePct']}% | ATR 缓冲: {pos['liqBufferAtr']}× (日ATR={pos['dailyAtrPct']}%)",
        f"- 交易所挂单保护: 止损={sl or '未设置(裸仓)'} | 止盈={tp or '未设置'} | 止损风险=${pos['riskAtStopUsd']} ({pos['riskAtStopPct']}%)",
        f"- 资金费与成本: 费率={pos['fundingRatePct']:+.4f}% | 预计日资金费=${pos['estFundingDaily']:+.2f} | 累计费用=${pos['cumFundingFee'] + pos['cumTradeFee']:+.2f}",
        f"- 组合整体健康度: {portfolio_health_score}/100 | 相对BTC Beta: {pos['betaToBtc']}",
        "\n=== MFE / MAE 执行质量 ===",
        f"- MFE 最高浮盈: +${mfe['mfePnlUsd']:,.2f} (+{mfe['mfePnlPct']}%, 触及价 {mfe['mfePrice']})",
        f"- MAE 最深浮亏: ${mfe['maePnlUsd']:,.2f} ({mfe['maePnlPct']}%, 触及价 {mfe['maePrice']})",
        f"- 利润回吐率: {mfe['profitGivebackPct']}%",
        "\n=== 开仓逻辑溯源 ===",
        f"- 来源: {origin['source']} ({origin.get('agentName') or '手动'}) | 状态: {origin['thesisStatus']}",
        f"- 开仓理由: {origin['openedReason']}",
        f"- 有效性核验: {origin['thesisCheckNote']}",
        "\n=== 4 周期顺逆势共振矩阵 ===",
    ]
    for tf in detail["timeframes"]:
        lines.append(
            f"- [{tf['timeframe'].upper()}] 市场偏向={tf['marketBias']} | 对持仓={tf['alignment']} | "
            f"EMA={tf['emaAlignment']} | RSI={tf['rsi14']} | ATR={tf['atrPct']}% | {tf['impactOnPosition']}"
        )

    lines.extend(
        [
            "\n=== 量化关键价位锚点（严禁编造脱离现价的虚假价位） ===",
            f"- 强阻力: {qlv.get('strongResistance')} | 分水岭: {qlv.get('pivotPrice')} | 强支撑: {qlv.get('strongSupport')} | 失效位: {qlv.get('invalidationPrice')}",
            "\n=== 衍生品情绪 ===",
            f"- 年化资金费: {deriv['fundingAnnualizedPct']}% | OI 24h变化: {deriv['openInterestChange24hPct']:+.2f}% | 多空比: {deriv['longAccountPct']}%/{deriv['shortAccountPct']}% | 拥挤度: {deriv['crowdingRisk']}",
            f"- 解读: {deriv['summary']}",
        ]
    )

    if detail.get("newsItems"):
        lines.append("\n=== 持仓关联近期消息面（仅限近 72h 有效资讯） ===")
        for n in detail["newsItems"][:5]:
            lines.append(f"- [{n['impactOnPosition']}] ({str(n.get('publishedAt') or '')[:16]}) {n['title']} ({n['note']})")
    else:
        lines.append("\n=== 持仓关联近期消息面 ===\n- 近 72 小时本地无新入库资讯（已剔除过期旧闻），请完全基于实时仓位风控与多周期量价数据诊断。")

    if user_intent and user_intent.strip():
        lines.append(f"\n=== 用户补充的持仓目标 / 风控底线 ===\n{user_intent.strip()}")

    return "\n".join(lines)


def _build_strategist_prompt(
    context_text: str,
    scope: str,
    symbol: Optional[str],
    risk_officer_notes: Optional[str] = None,
) -> str:
    target = f"单笔持仓 **{symbol}**" if scope == "single" and symbol else "当前实盘持仓组合"
    extra = f"\n\n=== 专项风控官预审意见 ===\n{risk_officer_notes}" if risk_officer_notes else ""
    return f"""你是顶级加密量化基金的【首席持仓风控官兼操盘策略师】。
请完全基于下方真实持仓风控数据、多周期顺逆势结构与衍生品情绪，对{target}做出严谨、可执行、以风控为先的深度诊断与操盘剧本。
严禁编造未提供的行情价格或新闻；所有建议止损/止盈价必须围绕当前标记价与量化关键位合理锚定。

{context_text}{extra}

请严格返回如下合法 JSON（不要输出除 JSON 以外的任何文字）：
{{
  "executiveSummary": "120字以内的一句话核心裁决（点出最紧迫风险与首要动作）",
  "verdictAction": "HOLD | MOVE_SL_BREAKEVEN | TAKE_PROFIT_PARTIAL | REDUCE_RISK | SET_PROTECTION | ADD_ON_PULLBACK | HEDGE | CLOSE_NOW",
  "verdictLabel": "简明中文裁决标题（如：减仓降杠杆 + 补设止损）",
  "urgency": "low | medium | high | immediate",
  "confidence": 82,
  "supportingPoints": [
    {{ "title": "支持持有/积极依据标题（22字内）", "detail": "引用具体数值的论证（40-90字）", "dimension": "technical | risk | derivatives | news" }}
  ],
  "riskPoints": [
    {{ "title": "核心风险/减仓警示标题（22字内）", "detail": "引用强平缓冲/无止损/相关性/费率证据（40-90字）", "dimension": "technical | risk | derivatives | news" }}
  ],
  "suggestedSlPrice": null,
  "suggestedTpPrices": [],
  "suggestedReducePct": null,
  "playbooks": [
    {{
      "condition": "情景条件（如：立即执行风控 / 反抽至压力位 / 跌破失效位）",
      "triggerPrice": "触发价位描述（可选）",
      "action": "明确执行动作",
      "sizeSuggestion": "仓位比例或数量建议",
      "rationale": "背后的风控逻辑"
    }}
  ],
  "riskWarnings": ["1-3条尖锐、可落地的风控红线警示"]
}}"""


def _deterministic_fallback_structured(
    scope: str,
    portfolio: Dict[str, Any],
    detail: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """当 LLM 不可用或解析异常时，基于确定性量化指标生成稳健的兜底诊断结构。"""
    kpis = portfolio["kpis"]
    health = portfolio["health"]

    if scope == "single" and detail:
        pos = detail["position"]
        plans = detail.get("protectionPlans") or []
        rec_plan = next((p for p in plans if p.get("recommended")), plans[0] if plans else None)
        if not pos["hasStopLoss"] and pos["riskLevel"] == "critical":
            action = "REDUCE_RISK"
            urgency = "immediate"
            reduce_pct = 40
        elif not pos["hasStopLoss"]:
            action = "SET_PROTECTION"
            urgency = "high"
            reduce_pct = None
        elif pos["unrealizedPnl"] > 0:
            action = "MOVE_SL_BREAKEVEN"
            urgency = "medium"
            reduce_pct = 30
        else:
            action = "HOLD"
            urgency = "low"
            reduce_pct = None

        sl = rec_plan["stopLossPrice"] if rec_plan else None
        tps = [rec_plan["takeProfit1Price"], rec_plan["takeProfit2Price"]] if rec_plan else []
        return {
            "executiveSummary": (
                f"{pos['symbol']}（{pos['side'].upper()} {pos['lever']}x）当前顺势度 {pos['alignmentScore']}/100，"
                f"强平缓冲 {pos['liqBufferAtr'] or '—'} ATR。建议执行「{ACTION_LABELS[action]}」，优先明确止损锚点 {sl or '—'}。"
            ),
            "verdictAction": action,
            "verdictLabel": ACTION_LABELS[action],
            "urgency": urgency,
            "confidence": 76,
            "supportingPoints": [
                {
                    "title": "量化关键价位锚点清晰",
                    "detail": f"当前标记价 {pos['markPrice']}，结合 4 周期关键位可建立明确的风控边界。",
                    "dimension": "technical",
                }
            ],
            "riskPoints": [
                {
                    "title": "未设止损裸仓暴露" if not pos["hasStopLoss"] else "关注波动率与资金费磨损",
                    "detail": (
                        f"当前未检测到交易所端条件止损单，日均 ATR {pos['dailyAtrPct']}%，建议立刻补齐保护。"
                        if not pos["hasStopLoss"]
                        else f"预计每日资金费影响 {pos['estFundingDaily']:+.2f} USDT，需防利润回吐。"
                    ),
                    "dimension": "risk",
                }
            ],
            "suggestedSlPrice": sl,
            "suggestedTpPrices": tps,
            "suggestedReducePct": reduce_pct,
            "playbooks": [
                {
                    "condition": "优先落实交易所风控单",
                    "triggerPrice": f"止损 {sl}" if sl else "现价附近",
                    "action": "通过一键 TP/SL 下发条件止损保护单",
                    "sizeSuggestion": "覆盖 100% 持仓",
                    "rationale": "将单笔最大亏损锁死在可控区间。",
                },
                {
                    "condition": "到达第一目标位",
                    "triggerPrice": f"目标 {tps[0]}" if tps else "前高/前低阻力位",
                    "action": "分批止盈并将剩余止损上移至真实保本价",
                    "sizeSuggestion": "减仓 30%~40%",
                    "rationale": "先兑现部分利润，降低情绪干扰。",
                },
            ],
            "riskWarnings": ["禁止在逆势浮亏状态下无止损加仓摊平高杠杆仓位。"],
        }

    action = "SET_PROTECTION" if kpis["unprotectedCount"] > 0 else ("REDUCE_RISK" if kpis["effectiveLeverage"] > 3.0 else "HOLD")
    urgency = "immediate" if kpis["unprotectedCount"] > 0 else ("high" if kpis["effectiveLeverage"] > 3.0 else "medium")
    return {
        "executiveSummary": health["summary"],
        "verdictAction": action,
        "verdictLabel": ACTION_LABELS[action],
        "urgency": urgency,
        "confidence": 78,
        "supportingPoints": [
            {
                "title": "实时量化风控全景可见",
                "detail": f"组合总权益 ${kpis['totalEquityUsd']:,.2f}，保证金占用 {kpis['marginUsagePct']:.1f}%，净敞口 ${kpis['netExposureUsd']:+,.2f}。",
                "dimension": "risk",
            }
        ],
        "riskPoints": [
            {
                "title": f"{kpis['unprotectedCount']} 笔裸仓缺乏交易所硬止损" if kpis["unprotectedCount"] > 0 else "关注极端插针与相关性回撤",
                "detail": f"组合有效杠杆 {kpis['effectiveLeverage']:.2f}x，等效 BTC 净敞口 ${kpis['btcEquivalentExposureUsd']:+,.2f}。",
                "dimension": "risk",
            }
        ],
        "suggestedSlPrice": None,
        "suggestedTpPrices": [],
        "suggestedReducePct": 25 if action == "REDUCE_RISK" else None,
        "playbooks": [
            {
                "condition": "首要风控任务",
                "action": "逐一为未设止损仓位补齐交易所条件止损单",
                "sizeSuggestion": "100% 仓位覆盖",
                "rationale": "杜绝黑天鹅行情下的级联强平。",
            }
        ],
        "riskWarnings": ["高相关同向仓位在急跌行情下会同步放大回撤，请结合压力测试核验爆仓阈值。"],
    }


def normalize_structured_output(
    parsed: Optional[Dict[str, Any]],
    fallback: Dict[str, Any],
    reference_price: Optional[float] = None,
) -> Dict[str, Any]:
    """校验并规范化 LLM 输出，确保前端字段完整无缺失。"""
    if not isinstance(parsed, dict):
        return fallback

    action = str(parsed.get("verdictAction") or fallback["verdictAction"]).upper()
    if action not in VALID_ACTIONS:
        action = fallback["verdictAction"]

    urgency = str(parsed.get("urgency") or fallback["urgency"]).lower()
    if urgency not in VALID_URGENCY:
        urgency = fallback["urgency"]

    try:
        conf = max(10, min(99, int(round(float(parsed.get("confidence", fallback["confidence"]))))))
    except (TypeError, ValueError):
        conf = fallback["confidence"]

    def _clean_points(raw_list: Any, fb_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not isinstance(raw_list, list) or not raw_list:
            return fb_list
        out = []
        for item in raw_list[:5]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            detail = str(item.get("detail") or "").strip()
            if not title and not detail:
                continue
            dim = str(item.get("dimension") or "risk").lower()
            if dim not in VALID_DIMS:
                dim = "risk"
            out.append({"title": title or "核心要点", "detail": detail or title, "dimension": dim})
        return out or fb_list

    def _clean_playbooks(raw_list: Any, fb_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not isinstance(raw_list, list) or not raw_list:
            return fb_list
        out = []
        for item in raw_list[:5]:
            if not isinstance(item, dict):
                continue
            cond = str(item.get("condition") or "").strip()
            act = str(item.get("action") or "").strip()
            if not cond and not act:
                continue
            out.append(
                {
                    "condition": cond or "触发情景",
                    "triggerPrice": str(item.get("triggerPrice") or "").strip() or None,
                    "action": act or "按风控规则执行",
                    "sizeSuggestion": str(item.get("sizeSuggestion") or "按风险预算调整").strip(),
                    "rationale": str(item.get("rationale") or "").strip(),
                }
            )
        return out or fb_list

    def _clean_price(val: Any) -> Optional[float]:
        if val in (None, "", 0):
            return None
        try:
            num = float(val)
            if num <= 0:
                return None
            if reference_price and reference_price > 0 and (num > reference_price * 4 or num < reference_price * 0.25):
                return None
            return round_price(num, reference_price or num)
        except (TypeError, ValueError):
            return None

    sl_px = _clean_price(parsed.get("suggestedSlPrice"))
    if sl_px is None:
        sl_px = fallback.get("suggestedSlPrice")

    raw_tps = parsed.get("suggestedTpPrices")
    tp_prices: List[float] = []
    if isinstance(raw_tps, list):
        for tp in raw_tps[:3]:
            cleaned = _clean_price(tp)
            if cleaned is not None:
                tp_prices.append(cleaned)
    if not tp_prices:
        tp_prices = fallback.get("suggestedTpPrices") or []

    reduce_pct = parsed.get("suggestedReducePct")
    if reduce_pct not in (None, ""):
        try:
            reduce_pct = max(5, min(100, int(round(float(reduce_pct)))))
        except (TypeError, ValueError):
            reduce_pct = fallback.get("suggestedReducePct")
    else:
        reduce_pct = fallback.get("suggestedReducePct")

    warnings = [str(w).strip() for w in (parsed.get("riskWarnings") or []) if str(w).strip()][:5]
    if not warnings:
        warnings = fallback.get("riskWarnings") or []

    return {
        "executiveSummary": str(parsed.get("executiveSummary") or "").strip() or fallback["executiveSummary"],
        "verdictAction": action,
        "verdictLabel": str(parsed.get("verdictLabel") or "").strip() or ACTION_LABELS.get(action, fallback["verdictLabel"]),
        "urgency": urgency,
        "confidence": conf,
        "supportingPoints": _clean_points(parsed.get("supportingPoints"), fallback["supportingPoints"]),
        "riskPoints": _clean_points(parsed.get("riskPoints"), fallback["riskPoints"]),
        "suggestedSlPrice": sl_px,
        "suggestedTpPrices": tp_prices,
        "suggestedReducePct": reduce_pct,
        "playbooks": _clean_playbooks(parsed.get("playbooks"), fallback["playbooks"]),
        "riskWarnings": warnings,
    }


def render_report_markdown(
    scope: str,
    symbol: Optional[str],
    side: Optional[str],
    account_remark: str,
    structured: Dict[str, Any],
) -> str:
    title = f"# {symbol} ({(side or '').upper()}) 持仓深度诊断" if scope == "single" and symbol else f"# {account_remark} 组合持仓深度诊断"
    lines = [
        title,
        "",
        f"## 核心裁决：{structured['verdictLabel']}（置信度 {structured['confidence']}%）",
        structured["executiveSummary"],
        "",
    ]
    if structured.get("suggestedSlPrice") or structured.get("suggestedTpPrices"):
        tps = " / ".join(str(x) for x in structured.get("suggestedTpPrices") or []) or "—"
        lines.append(f"- **建议止损**：`{structured.get('suggestedSlPrice') or '—'}` | **建议止盈**：`{tps}`")
        lines.append("")

    lines.append("## 支持持有依据")
    for p in structured.get("supportingPoints") or []:
        lines.append(f"- **{p['title']}**：{p['detail']}")
    lines.append("")

    lines.append("## 核心风险警示")
    for p in structured.get("riskPoints") or []:
        lines.append(f"- **{p['title']}**：{p['detail']}")
    lines.append("")

    lines.append("## If-Then 执行剧本")
    for idx, pb in enumerate(structured.get("playbooks") or [], start=1):
        trig = f"（{pb['triggerPrice']}）" if pb.get("triggerPrice") else ""
        lines.append(f"{idx}. **{pb['condition']}**{trig}：{pb['action']}（{pb['sizeSuggestion']}）—— {pb['rationale']}")

    if structured.get("riskWarnings"):
        lines.append("")
        lines.append("## 风控红线")
        for w in structured["riskWarnings"]:
            lines.append(f"- ⚠ {w}")
    return "\n".join(lines)


async def run_position_ai_diagnosis_pipeline(
    llm: Any,
    scope: str,
    mode: str,
    portfolio: Dict[str, Any],
    detail: Optional[Dict[str, Any]] = None,
    user_intent: Optional[str] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> Tuple[Dict[str, Any], str]:
    """执行持仓分析 LLM 诊断流水线，返回 (structured, report_md)。"""
    symbol = detail["position"]["symbol"] if (scope == "single" and detail) else None
    side = detail["position"]["side"] if (scope == "single" and detail) else None
    ref_price = detail["position"]["markPrice"] if (scope == "single" and detail) else None
    account_remark = (
        detail["position"]["accountRemark"]
        if (scope == "single" and detail)
        else (
            portfolio["accounts"][0]["remark"]
            if len(portfolio.get("accounts") or []) == 1
            else "全部实盘账号汇总"
        )
    )

    fallback = _deterministic_fallback_structured(scope, portfolio, detail)
    context_text = (
        build_single_position_context_text(detail, portfolio["health"]["total"], user_intent=user_intent)
        if (scope == "single" and detail)
        else build_portfolio_context_text(portfolio, user_intent=user_intent)
    )

    if llm is None:
        md = render_report_markdown(scope, symbol, side, account_remark, fallback)
        return fallback, md

    risk_notes: Optional[str] = None
    if mode == "deep":
        if progress_cb:
            await progress_cb("风控官正在执行爆仓压力与漏洞专项审查...", 58)
        risk_prompt = (
            "你是资深数字资产【持仓风控审计官】。请用 200 字以内犀利指出下方持仓数据中"
            "最危险的 3 个风控隐患（裸仓/强平缓冲/相关性/资金费/逆势）及首要止损建议：\n\n"
            f"{context_text}"
        )
        try:
            risk_notes = await invoke_llm_text(llm, risk_prompt, stage_label="持仓风控预审", max_empty_retries=0)
        except Exception as exc:
            logger.warning("持仓深度诊断预审跳过，降级单轮推演: {}", exc)

    if progress_cb:
        await progress_cb("首席持仓策略师正在综合裁决并生成 If-Then 操盘剧本...", 84)

    prompt = _build_strategist_prompt(context_text, scope, symbol, risk_officer_notes=risk_notes)
    try:
        raw_text = await invoke_llm_text(llm, prompt, stage_label="持仓风控裁决", max_empty_retries=1)
        parsed = parse_json_payload(raw_text)
        structured = normalize_structured_output(parsed, fallback, reference_price=ref_price)
    except Exception as exc:
        logger.warning("持仓 AI 诊断调用失败，返回量化规则兜底结果: {}", exc)
        structured = fallback

    if progress_cb:
        await progress_cb("诊断报告定稿完成", 100)

    report_md = render_report_markdown(scope, symbol, side, account_remark, structured)
    return structured, report_md
