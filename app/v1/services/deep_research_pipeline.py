#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判多智能体 LLM 推演流水线

- deep 模式：多头分析师（Bull Analyst）与空头分析师（Bear Analyst）并行对抗推演，
  再由首席策略师（Chief Strategist）综合裁决、标注关键价位并生成结构化研报。
- standard 模式：首席策略师单轮综合研判，快速产出同等完整的结构化研报。
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from loguru import logger

from app.v1.services.deep_research_data import round_price
from core.llm.base.base_llm import (
    get_last_chat_completion_diagnostics,
    get_last_reasoning_fallback,
)


VALID_BIASES = ("strong_bullish", "bullish", "neutral", "bearish", "strong_bearish")
VALID_DIMENSIONS = ("technical", "derivatives", "macro", "news")
VALID_WEIGHTS = ("high", "medium")
VALID_IMPACTS = ("bullish", "bearish", "neutral")
VALID_IMPORTANCE = ("high", "medium", "low")
VALID_NEWS_CATEGORIES = ("macro", "symbol", "sentiment", "user_note")

LLM_ERROR_PREFIXES = (
    "AI服务",
    "调用AI服务",
    "API认证",
)

BIAS_CN_MAP = {
    "strong_bullish": "强烈看多",
    "bullish": "偏多",
    "neutral": "震荡观望",
    "bearish": "偏空",
    "strong_bearish": "强烈看空",
}

ProgressCallback = Callable[[str, int], Awaitable[None]]


def extract_llm_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    content = getattr(raw, "content", None)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "\n".join(parts).strip()
    return str(raw).strip()


def is_llm_error_reply(text: str) -> bool:
    stripped = (text or "").strip()
    return any(stripped.startswith(prefix) for prefix in LLM_ERROR_PREFIXES)


def strip_thinking_blocks(text: str) -> str:
    """移除推理模型（如 DeepSeek-R1）的 <think>...</think> 思维链块。"""
    if not text:
        return ""
    return re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()


def parse_json_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    """从 LLM 输出中稳健提取 JSON 对象（容忍 code fence、前后说明文字与尾随逗号）。"""
    cleaned = strip_thinking_blocks(raw_text)
    if not cleaned:
        return None

    candidates: List[str] = [cleaned]
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    candidates.extend(fenced)

    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(cleaned[first_brace : last_brace + 1])

    for cand in candidates:
        s = cand.strip()
        if not s:
            continue
        for attempt in (s, re.sub(r",\s*([}\]])", r"\1", s)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def _format_empty_llm_error(llm: Any, stage_label: str) -> str:
    """结合最近一次响应诊断信息构造可读、可操作的空内容报错。"""
    diag = get_last_chat_completion_diagnostics(llm) or {}
    finish_reason = diag.get("finish_reason")
    reasoning_len = int(diag.get("reasoning_content_length") or 0)
    req_max = diag.get("request_max_tokens") or diag.get("request_max_completion_tokens")
    if finish_reason == "length" and reasoning_len > 0:
        limit_hint = f"（当前输出上限 {req_max}）" if req_max else ""
        return (
            f"模型思考过程耗尽输出额度导致「{stage_label}」正文为空{limit_hint}，"
            f"请在「模型管理」调大该模型的「最大输出 Token」或改用非思考模型重试"
        )
    if reasoning_len > 0:
        return (
            f"模型仅返回了思考过程而未输出正式内容（finish_reason={finish_reason or 'unknown'}），"
            f"请调大「最大输出 Token」或切换其他模型后重试"
        )
    if finish_reason:
        return f"模型返回内容为空（finish_reason={finish_reason}），请稍后重试或切换其他模型"
    return "模型返回内容为空，请检查「模型管理」配置或切换其他模型后重试"


async def invoke_llm_text(
    llm: Any,
    prompt: str,
    stage_label: str = "深度研判",
    max_empty_retries: int = 1,
) -> str:
    """调用 LLM 并内置空响应诊断与自动重试（兼容思考模型 reasoning_content 场景）。"""
    last_reasoning: Optional[str] = None
    for attempt in range(max_empty_retries + 1):
        call_prompt = (
            prompt
            if attempt == 0
            else f"{prompt}\n\n【重要】请尽量缩短思考过程，直接输出紧凑合法的 JSON 结果，不要留空。"
        )
        if hasattr(llm, "ainvoke"):
            raw = await llm.ainvoke(call_prompt)
        elif hasattr(llm, "invoke"):
            raw = llm.invoke(call_prompt)
        else:
            raw = llm(call_prompt)

        text = extract_llm_text(raw)
        if text:
            if is_llm_error_reply(text):
                raise ValueError(f"{text}（可切换其他可用模型或检查「模型管理」中的 API 额度与配置）")
            return text

        diag = get_last_chat_completion_diagnostics(llm)
        reasoning = get_last_reasoning_fallback(llm)
        if reasoning:
            last_reasoning = reasoning
        logger.warning(
            "深度研判 LLM 返回空正文 (stage={}, attempt={}/{}, model={}, diag={})",
            stage_label,
            attempt + 1,
            max_empty_retries + 1,
            getattr(llm, "model_name", "unknown"),
            diag,
        )

        # 若思考内容中已包含完整 JSON 对象，直接抢救使用
        if reasoning and parse_json_payload(reasoning):
            logger.info("深度研判从 reasoning_content 成功抢救 JSON (stage={})", stage_label)
            return reasoning

        if attempt < max_empty_retries:
            await asyncio.sleep(0.8)

    if last_reasoning and parse_json_payload(last_reasoning):
        return last_reasoning
    raise RuntimeError(_format_empty_llm_error(llm, stage_label))


def build_market_context_block(
    snapshot: Dict[str, Any],
    news_items: Sequence[Dict[str, Any]],
    custom_context: Optional[str] = None,
) -> str:
    """将多周期量化指标、衍生品数据与本地消息面压缩为结构化 Prompt 上下文。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "=== 标的基础快照 ===",
        f"- 分析基准时间: {now_str} (请严格以该时间为准评估消息时效)",
        f"- 交易对: {snapshot['symbol']} ({snapshot['instType']})",
        f"- 当前价格: {snapshot['priceAtAnalysis']} | 24h 涨跌幅: {snapshot['change24hPct']:+.2f}%",
    ]
    if snapshot.get("high24h") and snapshot.get("low24h"):
        lines.append(f"- 24h 最高 / 最低: {snapshot['high24h']} / {snapshot['low24h']}")
    lines.append(
        f"- 量化多周期共振初判: {snapshot['baseOverallBias']} (基础置信度 {snapshot['baseConfidence']}%)"
    )

    lines.append("\n=== 多周期技术共振矩阵 (1d / 4h / 1h / 15m) ===")
    extras = snapshot.get("timeframeExtras") or {}
    for tf in snapshot.get("timeframes") or []:
        code = tf["timeframe"]
        ex = extras.get(code) or {}
        lines.append(
            f"- [{code.upper()}] {tf['label']} | 偏向={tf['bias']} ({tf['trendStrength']}) | "
            f"均线={tf['emaAlignment']} (EMA20={ex.get('ema20')}, EMA50={ex.get('ema50')}, EMA200={ex.get('ema200')}) | "
            f"RSI14={tf['rsi14']} | MACD={tf['macdStatus']} | 布林={tf['bbPosition']} | "
            f"ATR%={tf['atrPct']}% | 量能={tf['volumeNote']} | 近24根区间=[{ex.get('recentLow')}, {ex.get('recentHigh')}]"
        )

    qlv = snapshot.get("quantitativeKeyLevels") or {}
    lines.extend(
        [
            "\n=== 量化关键价位锚点（请以此为基础校准，严禁编造脱离现价的虚假价位） ===",
            f"- 候选强阻力: {qlv.get('strongResistance')}",
            f"- 量化多空分水岭: {qlv.get('pivotPrice')}",
            f"- 候选强支撑: {qlv.get('strongSupport')}",
            f"- 候选观察区: {qlv.get('watchZone')} | 候选结构失效位: {qlv.get('invalidationPrice')}",
        ]
    )

    deriv = snapshot.get("derivatives")
    if deriv:
        lines.extend(
            [
                "\n=== 衍生品与资金微观情绪 ===",
                f"- 资金费率: {deriv['fundingRatePct']:+.4f}% (年化 {deriv['fundingAnnualizedPct']:.1f}%, 状态={deriv['fundingState']})",
                f"- 合约持仓量(OI): ${deriv['openInterestUsd']:,.0f} (24h 变化 {deriv['openInterestChange24hPct']:+.2f}%)",
                f"- 全网多空账户比: 多 {deriv['longAccountPct']:.1f}% / 空 {deriv['shortAccountPct']:.1f}%",
                f"- 盘口20档买盘占比: {deriv['orderbookBidPct']:.1f}% | 永续基差: {deriv['basisPct']:+.3f}%",
                f"- 量化解读: {deriv['summary']}",
            ]
        )
    else:
        lines.append("\n=== 衍生品与资金微观情绪 ===\n- 当前为现货交易对（SPOT），无永续资金费率与 OI 数据。")

    if custom_context and custom_context.strip():
        lines.extend(
            [
                "\n=== 用户手动补充的高优先级关注事件 ===",
                custom_context.strip(),
            ]
        )

    lines.append("\n=== 匹配到的本地近期有效消息面与宏观事件（仅限近 7 天，已剔除过期旧闻） ===")
    if news_items:
        for item in news_items:
            age_txt = f" / 距今{item['ageHours']:.0f}h" if item.get("ageHours") is not None else ""
            lines.append(
                f"- [id={item['id']}] ({item['category']}/{item['publishedAt'][:16]}{age_txt}) "
                f"{item['title']} | 摘要: {item['summary'][:220]}"
            )
    else:
        lines.append(
            "- 本地资讯库近 7 天暂无有效新资讯（历史过期旧闻已自动剔除）。"
            "请完全依托实时量价、多周期结构与衍生品数据研判，严禁编造或引用过时新闻。"
        )

    return "\n".join(lines)


def build_bull_analyst_prompt(context_block: str, symbol: str) -> str:
    return f"""你是顶级数字资产投研机构的【多头分析师（Bull Analyst）】。
请完全基于下方真实行情、多周期技术指标、衍生品资金情绪和消息面数据，为 **{symbol}** 提炼最有说服力、最严谨的看多逻辑与上行催化剂。
严禁编造未提供的数据或虚假新闻；若盘面整体偏弱，也请客观指出潜在的超卖反抽、支撑承接或轧空条件。

{context_block}

请严格返回如下 JSON（不要输出除 JSON 以外的任何文字）：
{{
  "bullThesis": "120字以内的看多核心主张",
  "bullArguments": [
    {{
      "title": "简明有力的看多论点标题（24字以内）",
      "detail": "引用具体周期、指标数值或资金面证据的详细论证（50-100字）",
      "dimension": "technical | derivatives | macro | news",
      "weight": "high | medium"
    }}
  ],
  "bullTrigger": "触发多头加速的明确价位与量能条件",
  "upsideTargets": "上行目标区间描述（如 98,500 ~ 102,000）"
}}"""


def build_bear_analyst_prompt(context_block: str, symbol: str) -> str:
    return f"""你是顶级数字资产投研机构的【空头分析师兼风控官（Bear & Risk Analyst）】。
请完全基于下方真实行情、多周期技术指标、衍生品资金情绪和消息面数据，为 **{symbol}** 提炼最尖锐、最客观的看空依据、拥挤度隐患与下行失效风险。
严禁编造未提供的数据或虚假新闻；若盘面整体偏强，也请指出追高盈亏比、上方阻力、超买钝化或事件窗口去杠杆风险。

{context_block}

请严格返回如下 JSON（不要输出除 JSON 以外的任何文字）：
{{
  "bearThesis": "120字以内的看空与风险核心主张",
  "bearArguments": [
    {{
      "title": "简明有力的看空/风险论点标题（24字以内）",
      "detail": "引用具体周期、指标数值或拥挤度证据的详细论证（50-100字）",
      "dimension": "technical | derivatives | macro | news",
      "weight": "high | medium"
    }}
  ],
  "invalidationWarning": "核心结构失效位与风控触发说明",
  "downsideTargets": "回撤/下跌目标区间描述"
}}"""


def build_chief_strategist_prompt(
    context_block: str,
    symbol: str,
    mode: str,
    bull_brief: Optional[Dict[str, Any]] = None,
    bear_brief: Optional[Dict[str, Any]] = None,
    compact: bool = False,
) -> str:
    debate_section = ""
    if mode == "deep" and (bull_brief or bear_brief):
        debate_section = (
            "\n=== 多空分析师对抗纪要 ===\n"
            f"【多头分析师陈述】：{json.dumps(bull_brief or {}, ensure_ascii=False)}\n"
            f"【空头分析师陈述】：{json.dumps(bear_brief or {}, ensure_ascii=False)}\n"
            "请你作为首席策略师，独立审视双方论据的证据强度，剔除牵强观点，做出公正且可执行的综合裁决。\n"
        )

    if compact:
        return f"""你是数字资产投研【首席策略师】。请基于下方真实量化数据为 **{symbol}** 直接输出紧凑、合法的单个 JSON（请保持思考极简，避免冗余废话）：

{context_block}
{debate_section}

要求：价格必须锚定真实行情；scenarios 概率之和等于 100；仅输出如下 JSON：
{{
  "overallBias": "strong_bullish | bullish | neutral | bearish | strong_bearish",
  "confidence": 75,
  "executiveSummary": "80-140字一句话总览结论",
  "horizons": [
    {{"horizon": "short", "label": "短期走势", "window": "24h ~ 72h", "bias": "bullish", "headline": "25字内定性", "coreDrivers": ["驱动1", "驱动2"], "keyWatch": "关键观察位"}},
    {{"horizon": "medium", "label": "中期波段", "window": "1 ~ 2 周", "bias": "bullish", "headline": "25字内定性", "coreDrivers": ["驱动1"], "keyWatch": "中期观察点"}},
    {{"horizon": "macro", "label": "宏观视角", "window": "1 ~ 3 个月", "bias": "neutral", "headline": "25字内定性", "coreDrivers": ["驱动1"], "keyWatch": "宏观观察点"}}
  ],
  "keyLevels": {{
    "strongResistance": [阻力1数字, 阻力2数字],
    "pivotPrice": 分水岭数字,
    "strongSupport": [支撑1数字, 支撑2数字],
    "watchZone": [观察下沿数字, 观察上沿数字],
    "invalidationPrice": 失效位数字
  }},
  "bullArguments": [{{"title": "看多标题", "detail": "简要依据", "dimension": "technical", "weight": "high"}}],
  "bearArguments": [{{"title": "看空风险标题", "detail": "简要风险", "dimension": "technical", "weight": "medium"}}],
  "scenarios": [
    {{"key": "base", "title": "基准情景", "probability": 55, "triggerCondition": "触发条件", "pathDescription": "演变路径", "targetRange": "目标区间", "invalidation": "失效条件"}},
    {{"key": "bull", "title": "乐观突破", "probability": 25, "triggerCondition": "触发条件", "pathDescription": "演变路径", "targetRange": "目标区间", "invalidation": "失效条件"}},
    {{"key": "bear", "title": "风险失效", "probability": 20, "triggerCondition": "触发条件", "pathDescription": "演变路径", "targetRange": "目标区间", "invalidation": "失效条件"}}
  ],
  "riskWarnings": ["风控警示1", "风控警示2"],
  "actionableChecklist": ["执行检查1", "执行检查2", "执行检查3"]
}}"""

    return f"""你是机构级数字资产投研团队的【首席策略师（Chief Strategist）】。
请基于下方全部真实量化数据、消息面资讯{ '与多空分析师对抗纪要' if debate_section else '' }，为 **{symbol}** 出具一份专业、克制、数据驱动的深度研判报告。

{context_block}
{debate_section}

严格遵守以下原则：
1. 所有价格、阻力、支撑、分水岭、失效位必须紧扣给定真实价格与量化锚点，严禁编造离谱价格。
2. 三个情景（base / bull / bear）的 probability 必须为正整数且之和严格等于 100。
3. 必须覆盖 short（24h ~ 72h）、medium（1 ~ 2 周）、macro（1 ~ 3 个月）三个时间维度展望。
4. reportMd 需简明精炼（约 350~600 字中文 Markdown，含「一、核心研判结论」「二、多周期技术结构拆解」「三、资金情绪与消息面验证」「四、情景推演与风控纪律」四节）。
5. 请保持思考过程简洁，严格只返回单个合法 JSON 对象，不要包含额外解释文本：

{{
  "overallBias": "strong_bullish | bullish | neutral | bearish | strong_bearish",
  "confidence": 75,
  "executiveSummary": "100-180字的一句话总览结论，涵盖大周期方向、核心驱动、关键分水岭与风控底线",
  "horizons": [
    {{
      "horizon": "short",
      "label": "短期走势",
      "window": "24h ~ 72h",
      "bias": "strong_bullish | bullish | neutral | bearish | strong_bearish",
      "headline": "30字以内的短期走势核心定性",
      "coreDrivers": ["驱动因素1", "驱动因素2"],
      "keyWatch": "最值得盯盘的关键价位或信号"
    }},
    {{
      "horizon": "medium",
      "label": "中期波段",
      "window": "1 ~ 2 周",
      "bias": "strong_bullish | bullish | neutral | bearish | strong_bearish",
      "headline": "30字以内的中期波段核心定性",
      "coreDrivers": ["驱动因素1", "驱动因素2"],
      "keyWatch": "中期核心观察指标"
    }},
    {{
      "horizon": "macro",
      "label": "宏观视角",
      "window": "1 ~ 3 个月",
      "bias": "strong_bullish | bullish | neutral | bearish | strong_bearish",
      "headline": "30字以内的宏观视角定性",
      "coreDrivers": ["驱动因素1", "驱动因素2"],
      "keyWatch": "宏观核心观察点"
    }}
  ],
  "keyLevels": {{
    "strongResistance": [阻力1数字, 阻力2数字],
    "pivotPrice": 多空分水岭数字,
    "strongSupport": [支撑1数字, 支撑2数字],
    "watchZone": [观察区下沿数字, 观察区上沿数字],
    "invalidationPrice": 结构失效位数字
  }},
  "bullArguments": [
    {{
      "title": "看多核心依据标题",
      "detail": "详细证据说明",
      "dimension": "technical | derivatives | macro | news",
      "weight": "high | medium"
    }}
  ],
  "bearArguments": [
    {{
      "title": "看空核心风险标题",
      "detail": "详细风险说明",
      "dimension": "technical | derivatives | macro | news",
      "weight": "high | medium"
    }}
  ],
  "scenarios": [
    {{
      "key": "base",
      "title": "基准情景 · 简短标题",
      "probability": 55,
      "triggerCondition": "明确触发条件",
      "pathDescription": "演变路径说明",
      "targetRange": "目标价格区间",
      "invalidation": "情景失效条件"
    }},
    {{
      "key": "bull",
      "title": "乐观情景 · 简短标题",
      "probability": 25,
      "triggerCondition": "明确触发条件",
      "pathDescription": "演变路径说明",
      "targetRange": "目标价格区间",
      "invalidation": "情景失效条件"
    }},
    {{
      "key": "bear",
      "title": "风险失效 · 简短标题",
      "probability": 20,
      "triggerCondition": "明确触发条件",
      "pathDescription": "演变路径说明",
      "targetRange": "目标价格区间",
      "invalidation": "情景失效条件"
    }}
  ],
  "riskWarnings": ["具体风控警示1", "具体风控警示2", "具体风控警示3"],
  "actionableChecklist": ["具体执行检查项1", "具体执行检查项2", "具体执行检查项3"],
  "timeframeNotes": {{
    "1d": "日线关键信号精炼解读",
    "4h": "4H关键信号精炼解读",
    "1h": "1H关键信号精炼解读",
    "15m": "15m短期触发精炼解读"
  }},
  "newsAssessments": [
    {{
      "id": "对应输入新闻的 id",
      "impact": "bullish | bearish | neutral",
      "importance": "high | medium | low",
      "category": "macro | symbol | sentiment | user_note",
      "impactNote": "一句话研判解读"
    }}
  ],
  "derivativesSummary": "若存在衍生品数据，给出一句精炼的资金情绪综合解读；否则为空字符串",
  "reportMd": "完整中文 Markdown 研报正文"
}}"""


def _coerce_bias(val: Any, fallback: str = "neutral") -> str:
    s = str(val or "").strip().lower()
    return s if s in VALID_BIASES else fallback


def _coerce_positive_float(val: Any) -> Optional[float]:
    try:
        num = float(val)
        if num > 0:
            return num
    except (TypeError, ValueError):
        pass
    return None


def _sanitize_key_levels(
    raw_levels: Any,
    fallback_levels: Dict[str, Any],
    ref_price: float,
) -> Dict[str, Any]:
    """确保所有关键价位为合法正数且处于现价合理范围内（避免模型幻觉破坏图表坐标轴）。"""
    if not isinstance(raw_levels, dict) or ref_price <= 0:
        return dict(fallback_levels)

    lo_bound = ref_price * 0.45
    hi_bound = ref_price * 1.85

    def _valid_px(v: Any) -> Optional[float]:
        px = _coerce_positive_float(v)
        if px is None or px < lo_bound or px > hi_bound:
            return None
        return round_price(px, ref_price)

    raw_res = raw_levels.get("strongResistance")
    res_list = [p for p in (_valid_px(x) for x in (raw_res if isinstance(raw_res, list) else [])) if p is not None]
    res_list = sorted(set(res_list))[:2]
    if not res_list:
        res_list = list(fallback_levels.get("strongResistance") or [])

    raw_sup = raw_levels.get("strongSupport")
    sup_list = [p for p in (_valid_px(x) for x in (raw_sup if isinstance(raw_sup, list) else [])) if p is not None]
    sup_list = sorted(set(sup_list), reverse=True)[:2]
    if not sup_list:
        sup_list = list(fallback_levels.get("strongSupport") or [])

    pivot = _valid_px(raw_levels.get("pivotPrice")) or fallback_levels.get("pivotPrice") or round_price(ref_price, ref_price)
    invalidation = _valid_px(raw_levels.get("invalidationPrice")) or fallback_levels.get("invalidationPrice")

    raw_wz = raw_levels.get("watchZone")
    watch_zone: Optional[List[float]] = None
    if isinstance(raw_wz, list) and len(raw_wz) >= 2:
        p1, p2 = _valid_px(raw_wz[0]), _valid_px(raw_wz[1])
        if p1 is not None and p2 is not None and p1 != p2:
            watch_zone = [min(p1, p2), max(p1, p2)]
    if watch_zone is None:
        fb_wz = fallback_levels.get("watchZone")
        watch_zone = list(fb_wz) if isinstance(fb_wz, list) and len(fb_wz) == 2 else None

    return {
        "strongResistance": res_list,
        "pivotPrice": pivot,
        "strongSupport": sup_list,
        "watchZone": watch_zone,
        "invalidationPrice": invalidation,
    }


def _sanitize_arguments(raw_args: Any, fallback_args: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if isinstance(raw_args, list):
        for entry in raw_args:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or "").strip()
            detail = str(entry.get("detail") or "").strip()
            if not title:
                continue
            dim = str(entry.get("dimension") or "technical").strip().lower()
            weight = str(entry.get("weight") or "medium").strip().lower()
            items.append(
                {
                    "title": title[:80],
                    "detail": (detail or title)[:400],
                    "dimension": dim if dim in VALID_DIMENSIONS else "technical",
                    "weight": weight if weight in VALID_WEIGHTS else "medium",
                }
            )
    return items[:5] if items else fallback_args


def _sanitize_scenarios(
    raw_scenarios: Any,
    fallback_scenarios: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw_scenarios, list):
        for entry in raw_scenarios:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "").strip().lower()
            if key not in ("base", "bull", "bear"):
                continue
            try:
                prob = int(round(float(entry.get("probability", 30))))
            except (TypeError, ValueError):
                prob = 30
            prob = max(5, min(85, prob))
            by_key[key] = {
                "key": key,
                "title": str(entry.get("title") or "").strip() or key,
                "probability": prob,
                "triggerCondition": str(entry.get("triggerCondition") or "").strip() or "等待关键位量价确认",
                "pathDescription": str(entry.get("pathDescription") or "").strip() or "沿关键支撑阻力阶梯演变。",
                "targetRange": str(entry.get("targetRange") or "").strip() or "-",
                "invalidation": str(entry.get("invalidation") or "").strip() or "跌破/突破关键防守位",
            }

    fallback_map = {s["key"]: s for s in fallback_scenarios}
    ordered: List[Dict[str, Any]] = []
    for k in ("base", "bull", "bear"):
        ordered.append(by_key.get(k) or dict(fallback_map[k]))

    # 归一化三情景概率使总和严格等于 100
    total = sum(s["probability"] for s in ordered)
    if total <= 0:
        ordered[0]["probability"], ordered[1]["probability"], ordered[2]["probability"] = 50, 25, 25
    elif total != 100:
        scaled = [max(5, int(round(s["probability"] * 100 / total))) for s in ordered]
        diff = 100 - sum(scaled)
        scaled[0] = max(5, scaled[0] + diff)
        for idx, val in enumerate(scaled):
            ordered[idx]["probability"] = val

    return ordered


def _sanitize_horizons(
    raw_horizons: Any,
    overall_bias: str,
    fallback_horizons: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    defaults_meta = {
        "short": ("短期走势", "24h ~ 72h"),
        "medium": ("中期波段", "1 ~ 2 周"),
        "macro": ("宏观视角", "1 ~ 3 个月"),
    }
    by_h: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw_horizons, list):
        for entry in raw_horizons:
            if not isinstance(entry, dict):
                continue
            h = str(entry.get("horizon") or "").strip().lower()
            if h not in defaults_meta:
                continue
            default_label, default_win = defaults_meta[h]
            drivers = entry.get("coreDrivers")
            clean_drivers = [str(d).strip() for d in (drivers if isinstance(drivers, list) else []) if str(d).strip()]
            by_h[h] = {
                "horizon": h,
                "label": str(entry.get("label") or default_label).strip() or default_label,
                "window": str(entry.get("window") or default_win).strip() or default_win,
                "bias": _coerce_bias(entry.get("bias"), overall_bias),
                "headline": str(entry.get("headline") or "").strip() or f"围绕关键分水岭展开{BIAS_CN_MAP.get(overall_bias, '震荡')}博弈",
                "coreDrivers": clean_drivers[:4] or ["多周期均线与量价共振"],
                "keyWatch": str(entry.get("keyWatch") or "").strip() or "重点观察关键支撑与阻力位的放量突破/跌破信号",
            }
    fb_map = {item["horizon"]: item for item in fallback_horizons}
    return [by_h.get(h) or dict(fb_map[h]) for h in ("short", "medium", "macro")]


def _build_fallback_report_bundle(
    snapshot: Dict[str, Any],
    news_items: Sequence[Dict[str, Any]],
    mode: str,
    model_name: str,
    bull_brief: Optional[Dict[str, Any]] = None,
    bear_brief: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """基于量化指标与多空纪要构造完全合规的结构化兜底结构。"""
    sym = snapshot["symbol"]
    px = snapshot["priceAtAnalysis"]
    bias = snapshot["baseOverallBias"]
    conf = snapshot["baseConfidence"]
    lv = snapshot["quantitativeKeyLevels"]
    r1 = lv["strongResistance"][0] if lv.get("strongResistance") else round_price(px * 1.03, px)
    r2 = lv["strongResistance"][-1] if lv.get("strongResistance") else round_price(px * 1.06, px)
    s1 = lv["strongSupport"][0] if lv.get("strongSupport") else round_price(px * 0.97, px)
    s2 = lv["strongSupport"][-1] if lv.get("strongSupport") else round_price(px * 0.94, px)
    pivot = lv.get("pivotPrice") or px
    inv = lv.get("invalidationPrice") or s2

    tf_map = {t["timeframe"]: t for t in snapshot.get("timeframes") or []}
    d1_bias = (tf_map.get("1d") or {}).get("bias", bias)
    h4_bias = (tf_map.get("4h") or {}).get("bias", bias)
    h1_bias = (tf_map.get("1h") or {}).get("bias", bias)

    exec_summary = (
        f"{sym} 当前报价 {px}（24h {snapshot['change24hPct']:+.2f}%），"
        f"多周期量化共振整体评级「{BIAS_CN_MAP.get(bias, '震荡观望')}」（置信度 {conf}%）。"
        f"建议重点围绕多空分水岭 {pivot} 观察方向确认，上方强阻力参考 {r1} / {r2}，"
        f"下方核心支撑参考 {s1} / {s2}，严格以 {inv} 作为结构失效防守位。"
    )

    horizons = [
        {
            "horizon": "short",
            "label": "短期走势",
            "window": "24h ~ 72h",
            "bias": h1_bias,
            "headline": f"短线围绕 {pivot} 分水岭拉锯，关注 {s1} ~ {r1} 区间破位方向",
            "coreDrivers": [
                (tf_map.get("1h") or {}).get("emaAlignment") or "1H 均线结构",
                (tf_map.get("15m") or {}).get("bbPosition") or "15m 波动收敛",
            ],
            "keyWatch": f"观察 1H 收盘能否站稳 {r1} 或回踩 {s1} 缩量企稳",
        },
        {
            "horizon": "medium",
            "label": "中期波段",
            "window": "1 ~ 2 周",
            "bias": h4_bias,
            "headline": f"4H 波段结构定调，守住 {s1} 有望向上测试 {r2}",
            "coreDrivers": [
                (tf_map.get("4h") or {}).get("macdStatus") or "4H MACD 动能",
                (snapshot.get("derivatives") or {}).get("summary", "量价结构演变")[:32],
            ],
            "keyWatch": f"跟踪 4H 均线斜率与结构失效位 {inv} 防守情况",
        },
        {
            "horizon": "macro",
            "label": "宏观视角",
            "window": "1 ~ 3 个月",
            "bias": d1_bias,
            "headline": f"日线级别维持{BIAS_CN_MAP.get(d1_bias, '震荡')}结构，等待宏观与资金面共振",
            "coreDrivers": [
                (tf_map.get("1d") or {}).get("emaAlignment") or "日线大周期均线",
                "宏观流动性与市场风险偏好变化",
            ],
            "keyWatch": "关注宏观利率预期与大周期量能是否持续放大",
        },
    ]

    bull_args = _sanitize_arguments(
        (bull_brief or {}).get("bullArguments"),
        [
            {
                "title": f"关键支撑带 {s1} ~ {s2} 具备技术承接参考",
                "detail": f"当前日线 {((tf_map.get('1d') or {}).get('emaAlignment') or '均线结构')}，若回踩 {s1} 区域出现缩量企稳，盈亏比相对占优。",
                "dimension": "technical",
                "weight": "high" if bias in ("bullish", "strong_bullish") else "medium",
            }
        ],
    )
    bear_args = _sanitize_arguments(
        (bear_brief or {}).get("bearArguments"),
        [
            {
                "title": f"上方 {r1} ~ {r2} 阻力区存在获利回吐压力",
                "detail": f"4H 级别 {(tf_map.get('4h') or {}).get('macdStatus') or '动能待进一步验证'}，未放量突破前不宜盲目追高。",
                "dimension": "technical",
                "weight": "high" if bias in ("bearish", "strong_bearish") else "medium",
            }
        ],
    )

    scenarios = [
        {
            "key": "base",
            "title": "基准情景 · 区间换手后顺大周期演变",
            "probability": 50,
            "triggerCondition": f"价格围绕 {pivot} 震荡换手且成交量保持平稳",
            "pathDescription": f"先在 {s1} ~ {r1} 之间消化短线筹码，再沿大周期主趋势尝试方向延伸。",
            "targetRange": f"{s1} ~ {r1}",
            "invalidation": f"放量跌破 {inv} 或有效突破 {r2}",
        },
        {
            "key": "bull",
            "title": "乐观突破 · 放量站稳阻力打开上行空间",
            "probability": 28 if bias in ("bullish", "strong_bullish") else 22,
            "triggerCondition": f"1H/4H 放量站稳 {r1} 上方且回踩不破",
            "pathDescription": f"趋势资金与空头回补共振，推动价格向 {r2} 一线延伸。",
            "targetRange": f"{r1} ~ {r2}",
            "invalidation": f"突破后迅速跌回 {pivot} 下方（假突破）",
        },
        {
            "key": "bear",
            "title": "风险失效 · 失守关键支撑引发回撤",
            "probability": 22 if bias in ("bullish", "strong_bullish") else 28,
            "triggerCondition": f"4H 实体有效跌破 {s1} 且伴随放量",
            "pathDescription": f"触发下方止损盘集中释放，向 {s2} 强支撑带寻找新平衡。",
            "targetRange": f"{s2} ~ {s1}",
            "invalidation": f"快速收回 {pivot} 分水岭上方",
        },
    ]

    deriv_line = (
        f"- **衍生品微观情绪**：{snapshot['derivatives']['summary']}"
        if snapshot.get("derivatives")
        else "- **现货属性**：当前标的为现货（SPOT），重点依托多周期量价与消息面研判。"
    )
    report_md = (
        f"## 一、核心研判结论\n"
        f"{exec_summary}\n\n"
        f"- **分析模式**：{'深度多空对抗（多头 + 空头 + 首席策略师）' if mode == 'deep' else '标准综合研判'}\n"
        f"- **分析模型**：{model_name}\n\n"
        f"## 二、多周期技术结构拆解\n"
        + "\n".join(
            f"- **{t['timeframe'].upper()}（{t['label']}）**：{BIAS_CN_MAP.get(t['bias'], t['bias'])}，"
            f"{t['emaAlignment']}，RSI14=`{t['rsi14']}`，MACD：{t['macdStatus']}，{t['keySignal']}"
            for t in snapshot.get("timeframes") or []
        )
        + f"\n\n## 三、衍生品资金情绪与消息面交叉验证\n"
        f"{deriv_line}\n"
        f"- **关联消息面条目**：共匹配 {len(news_items)} 条近期资讯/用户关注事件。\n\n"
        f"## 四、情景推演与执行风控纪律\n"
        f"- **强阻力位**：`{r1}` / `{r2}`\n"
        f"- **多空分水岭**：`{pivot}`\n"
        f"- **强支撑位**：`{s1}` / `{s2}`\n"
        f"- **结构失效位**：`{inv}`\n\n"
        f"> 本研报由 AI 基于实时行情与多维指标自动生成，仅供投研辅助，不构成任何投资建议，请严格控制仓位与止损。"
    )

    return {
        "overallBias": bias,
        "confidence": conf,
        "structured": {
            "executiveSummary": exec_summary,
            "horizons": horizons,
            "keyLevels": lv,
            "bullArguments": bull_args,
            "bearArguments": bear_args,
            "scenarios": scenarios,
            "riskWarnings": [
                f"关键位 {r1} 与 {s1} 附近易出现扫止损插针，避免在极端波动中重仓追单。",
                f"严格以 {inv} 作为结构失效防守线，单笔风险敞口建议控制在账户权益 1.5% 以内。",
            ],
            "actionableChecklist": [
                f"盯盘观察区：关注价格在 {pivot} 分水岭与 {s1} 支撑附近的量价反应",
                f"右侧确认：放量突破并站稳 {r1} 后再评估顺势跟进机会",
                f"硬性风控：触及 {inv} 失效位果断执行止损或减仓",
            ],
        },
        "reportMd": report_md,
    }


def merge_and_validate_strategist_output(
    parsed: Optional[Dict[str, Any]],
    snapshot: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    mode: str,
    model_name: str,
    bull_brief: Optional[Dict[str, Any]] = None,
    bear_brief: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """将首席策略师 LLM 返回的 JSON 与量化快照安全融合，保证前端契约 100% 完整。"""
    fallback = _build_fallback_report_bundle(
        snapshot=snapshot,
        news_items=news_items,
        mode=mode,
        model_name=model_name,
        bull_brief=bull_brief,
        bear_brief=bear_brief,
    )
    timeframes = [dict(t) for t in snapshot.get("timeframes") or []]
    derivatives = dict(snapshot["derivatives"]) if snapshot.get("derivatives") else None
    merged_news = [dict(n) for n in news_items]

    if not isinstance(parsed, dict):
        return {
            **fallback,
            "timeframes": timeframes,
            "derivatives": derivatives,
            "newsItems": merged_news,
        }

    overall_bias = _coerce_bias(parsed.get("overallBias"), fallback["overallBias"])
    try:
        confidence = int(round(float(parsed.get("confidence", fallback["confidence"]))))
    except (TypeError, ValueError):
        confidence = fallback["confidence"]
    confidence = max(30, min(95, confidence))

    fb_struct = fallback["structured"]
    exec_summary = str(parsed.get("executiveSummary") or "").strip() or fb_struct["executiveSummary"]
    key_levels = _sanitize_key_levels(
        parsed.get("keyLevels"),
        fb_struct["keyLevels"],
        snapshot["priceAtAnalysis"],
    )
    horizons = _sanitize_horizons(parsed.get("horizons"), overall_bias, fb_struct["horizons"])
    bull_args = _sanitize_arguments(parsed.get("bullArguments"), fb_struct["bullArguments"])
    bear_args = _sanitize_arguments(parsed.get("bearArguments"), fb_struct["bearArguments"])
    scenarios = _sanitize_scenarios(parsed.get("scenarios"), fb_struct["scenarios"])

    raw_warnings = parsed.get("riskWarnings")
    risk_warnings = [
        str(w).strip() for w in (raw_warnings if isinstance(raw_warnings, list) else []) if str(w).strip()
    ][:6] or fb_struct["riskWarnings"]

    raw_checks = parsed.get("actionableChecklist")
    checklist = [
        str(c).strip() for c in (raw_checks if isinstance(raw_checks, list) else []) if str(c).strip()
    ][:6] or fb_struct["actionableChecklist"]

    # 可选更新各周期精炼信号
    tf_notes = parsed.get("timeframeNotes")
    if isinstance(tf_notes, dict):
        for tf_item in timeframes:
            note = str(tf_notes.get(tf_item["timeframe"]) or "").strip()
            if note:
                tf_item["keySignal"] = note[:160]

    # 可选更新衍生品精炼解读
    deriv_summary = str(parsed.get("derivativesSummary") or "").strip()
    if derivatives and deriv_summary:
        derivatives["summary"] = deriv_summary[:260]

    # 可选更新新闻影响评估
    raw_assessments = parsed.get("newsAssessments")
    if isinstance(raw_assessments, list) and merged_news:
        assess_map = {
            str(a.get("id") or ""): a
            for a in raw_assessments
            if isinstance(a, dict) and a.get("id")
        }
        for news in merged_news:
            hit = assess_map.get(news["id"])
            if not hit:
                continue
            imp = str(hit.get("impact") or "").strip().lower()
            if imp in VALID_IMPACTS:
                news["impact"] = imp
            impt = str(hit.get("importance") or "").strip().lower()
            if impt in VALID_IMPORTANCE:
                news["importance"] = impt
            cat = str(hit.get("category") or "").strip().lower()
            if cat in VALID_NEWS_CATEGORIES and news["category"] != "user_note":
                news["category"] = cat
            note = str(hit.get("impactNote") or "").strip()
            if note:
                news["impactNote"] = note[:220]

    report_md = str(parsed.get("reportMd") or "").strip()
    if len(report_md) < 80:
        res_text = " / ".join(f"`{v}`" for v in key_levels.get("strongResistance") or []) or "-"
        sup_text = " / ".join(f"`{v}`" for v in key_levels.get("strongSupport") or []) or "-"
        bull_lines = "\n".join(f"- **{a['title']}**：{a['detail']}" for a in bull_args) or "- 暂无明显看多催化"
        bear_lines = "\n".join(f"- **{a['title']}**：{a['detail']}" for a in bear_args) or "- 暂无显著下行风险"
        sc_lines = "\n".join(
            f"- **{s['title']}（{s['probability']}%）**：触发条件：{s['triggerCondition']}；目标区间：`{s['targetRange']}`；失效条件：{s['invalidation']}"
            for s in scenarios
        )
        deriv_summary_line = (
            f"- **衍生品资金情绪**：{derivatives['summary']}"
            if derivatives
            else "- **现货属性**：当前标的为现货（SPOT），重点依托多周期量价与消息面结构研判。"
        )
        report_md = (
            f"## 一、核心研判结论\n"
            f"{exec_summary}\n\n"
            f"- **综合评级**：{BIAS_CN_MAP.get(overall_bias, overall_bias)}（置信度 `{confidence}%`）\n"
            f"- **分析模式**：{'深度多空对抗' if mode == 'deep' else '标准综合研判'} · 模型：{model_name}\n\n"
            f"## 二、多周期技术结构与多空论点\n"
            + "\n".join(
                f"- **{t['timeframe'].upper()}（{t['label']}）**：{BIAS_CN_MAP.get(t['bias'], t['bias'])}，"
                f"{t['emaAlignment']}，RSI14=`{t['rsi14']}`，{t['keySignal']}"
                for t in timeframes
            )
            + f"\n\n### 看多依据\n{bull_lines}\n\n### 看空与风控风险\n{bear_lines}\n\n"
            f"## 三、资金情绪与消息面交叉验证\n"
            f"{deriv_summary_line}\n"
            f"- **消息面关联**：本次研判共纳入 `{len(merged_news)}` 条近期资讯/用户补充事件。\n\n"
            f"## 四、情景推演与关键价位纪律\n"
            f"{sc_lines}\n\n"
            f"- **强阻力位**：{res_text} ｜ **多空分水岭**：`{key_levels.get('pivotPrice')}`\n"
            f"- **强支撑位**：{sup_text} ｜ **结构失效位**：`{key_levels.get('invalidationPrice') or '-'}`\n\n"
            f"> 本研报由 AI 基于实时行情与多维指标生成，仅供投研辅助，不构成任何投资建议。"
        )

    return {
        "overallBias": overall_bias,
        "confidence": confidence,
        "timeframes": timeframes,
        "derivatives": derivatives,
        "newsItems": merged_news,
        "structured": {
            "executiveSummary": exec_summary,
            "horizons": horizons,
            "keyLevels": key_levels,
            "bullArguments": bull_args,
            "bearArguments": bear_args,
            "scenarios": scenarios,
            "riskWarnings": risk_warnings,
            "actionableChecklist": checklist,
        },
        "reportMd": report_md,
    }


async def run_deep_research_llm_pipeline(
    llm: Any,
    model_name: str,
    mode: str,
    snapshot: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    custom_context: Optional[str] = None,
    on_progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """
    执行完整的多智能体深度研判 LLM 流水线。
    """
    symbol = snapshot["symbol"]
    context_block = build_market_context_block(
        snapshot=snapshot,
        news_items=news_items,
        custom_context=custom_context,
    )

    bull_brief: Optional[Dict[str, Any]] = None
    bear_brief: Optional[Dict[str, Any]] = None

    if mode == "deep":
        if on_progress:
            await on_progress("多头分析师 vs 空头分析师并行对抗推演中...", 76)

        bull_prompt = build_bull_analyst_prompt(context_block, symbol)
        bear_prompt = build_bear_analyst_prompt(context_block, symbol)

        bull_res, bear_res = await asyncio.gather(
            invoke_llm_text(llm, bull_prompt, stage_label="多头分析师", max_empty_retries=1),
            invoke_llm_text(llm, bear_prompt, stage_label="空头分析师", max_empty_retries=1),
            return_exceptions=True,
        )
        if isinstance(bull_res, Exception):
            logger.warning("深度研判多头分析师降级跳过 (symbol={}): {}", symbol, bull_res)
        else:
            bull_brief = parse_json_payload(bull_res) or {
                "bullThesis": strip_thinking_blocks(bull_res)[:400]
            }

        if isinstance(bear_res, Exception):
            logger.warning("深度研判空头分析师降级跳过 (symbol={}): {}", symbol, bear_res)
        else:
            bear_brief = parse_json_payload(bear_res) or {
                "bearThesis": strip_thinking_blocks(bear_res)[:400]
            }

    if on_progress:
        await on_progress("首席策略师正在综合裁决、标注关键价位并定稿...", 90)

    chief_prompt = build_chief_strategist_prompt(
        context_block=context_block,
        symbol=symbol,
        mode=mode,
        bull_brief=bull_brief,
        bear_brief=bear_brief,
        compact=False,
    )
    try:
        chief_raw = await invoke_llm_text(
            llm,
            chief_prompt,
            stage_label="首席策略师",
            max_empty_retries=1,
        )
    except RuntimeError as exc:
        # 首次（完整格式）若因思考/输出长度限制返回为空，自动降级为紧凑 JSON 协议重试一次
        logger.warning("首席策略师完整协议返回为空，启用紧凑协议重试 (symbol={}): {}", symbol, exc)
        compact_prompt = build_chief_strategist_prompt(
            context_block=context_block,
            symbol=symbol,
            mode=mode,
            bull_brief=bull_brief,
            bear_brief=bear_brief,
            compact=True,
        )
        chief_raw = await invoke_llm_text(
            llm,
            compact_prompt,
            stage_label="首席策略师(紧凑模式)",
            max_empty_retries=0,
        )
    parsed = parse_json_payload(chief_raw)
    if not parsed:
        logger.warning("深度研判首席策略师返回非标准 JSON，已启用结构化兜底融合 (symbol={})", symbol)
        fallback_bundle = merge_and_validate_strategist_output(
            parsed=None,
            snapshot=snapshot,
            news_items=news_items,
            mode=mode,
            model_name=model_name,
            bull_brief=bull_brief,
            bear_brief=bear_brief,
        )
        clean_md = strip_thinking_blocks(chief_raw)
        if len(clean_md) >= 120:
            fallback_bundle["reportMd"] = clean_md
        return fallback_bundle

    return merge_and_validate_strategist_output(
        parsed=parsed,
        snapshot=snapshot,
        news_items=news_items,
        mode=mode,
        model_name=model_name,
        bull_brief=bull_brief,
        bear_brief=bear_brief,
    )
