#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""根据模型管理记录构造 LLM 实例。"""
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.model_management_crud import get_api_config_by_id, get_model_by_id
from core.llm.base.base_llm import BaseLLM, set_llm_supported_tools, set_llm_thinking_resolver
from core.llm.llm_factory import ApiType, LLMFactory


MODEL_TOOL_WEB_SEARCH = "web_search"
MODEL_TOOL_READ_URL = "read_url"
MODEL_TOOL_FUNCTION_CALLING = "function_calling"
MODEL_TOOL_VISION = "vision"
MODEL_TOOL_JSON_MODE = "json_mode"

THINKING_EFFORT_VALUES = ("auto", "off", "minimal", "low", "medium", "high", "xhigh")
THINKING_PROTOCOL_VALUES = (
    "auto",
    "openai_effort",
    "deepseek_thinking",
    "dashscope_thinking",
    "anthropic_thinking",
)
DEFAULT_MAX_OUTPUT_TOKENS = 32768
DEFAULT_THINKING_BUDGET_BY_EFFORT: Dict[str, int] = {
    "minimal": 512,
    "low": 1024,
    "medium": 4096,
    "high": 16384,
    "xhigh": 32768,
}
_THINKING_BODY_KEYS = ("reasoning_effort", "thinking", "enable_thinking", "thinking_budget")


def detect_thinking_protocol(model: Any, api_config: Any) -> str:
    """根据模型配置与 API 配置推断思考控制协议方言。"""
    configured = str(getattr(model, "thinking_protocol", None) or "auto").strip().lower()
    if configured in THINKING_PROTOCOL_VALUES and configured != "auto":
        return configured

    hints = " ".join(
        str(x or "").lower()
        for x in (
            getattr(api_config, "api_type", None),
            getattr(api_config, "provider", None),
            getattr(api_config, "api_url", None),
            getattr(model, "provider", None),
            getattr(model, "model_id", None),
        )
    )
    if any(k in hints for k in ("dashscope", "aliyuncs", "qwen")):
        return "dashscope_thinking"
    if any(k in hints for k in ("anthropic", "claude")):
        return "anthropic_thinking"
    if any(k in hints for k in ("deepseek", "volces", "ark.", "doubao", "bigmodel", "zhipu", "glm")):
        return "deepseek_thinking"
    return "openai_effort"


def build_thinking_params(
    model: Any,
    api_config: Any,
    *,
    effort_override: Optional[str] = None,
    budget_override: Optional[int] = None,
) -> Dict[str, Any]:
    """将模型管理的统一思考配置转换为对应协议的 extra_body 字典。"""
    supports_thinking = bool(getattr(model, "supports_thinking", False))
    if not supports_thinking and effort_override is None and budget_override is None:
        return {}

    raw_effort = effort_override if effort_override is not None else getattr(model, "thinking_effort", None)
    effort = str(raw_effort or "auto").strip().lower()
    if effort == "none":
        effort = "off"
    if effort not in THINKING_EFFORT_VALUES:
        effort = "auto"

    raw_budget = budget_override if budget_override is not None else getattr(model, "thinking_budget_tokens", None)
    budget: Optional[int] = None
    if raw_budget is not None:
        try:
            parsed_budget = int(raw_budget)
            if parsed_budget > 0:
                budget = parsed_budget
        except (TypeError, ValueError):
            budget = None

    if effort == "auto" and budget is None:
        return {}

    protocol = detect_thinking_protocol(model, api_config)

    if protocol == "openai_effort":
        if effort == "off":
            return {"reasoning_effort": "none"}
        if effort in ("minimal", "low", "medium", "high", "xhigh"):
            return {"reasoning_effort": effort}
        return {}

    if protocol == "deepseek_thinking":
        if effort == "off":
            return {"thinking": {"type": "disabled"}}
        return {"thinking": {"type": "enabled"}}

    if protocol == "dashscope_thinking":
        if effort == "off":
            return {"enable_thinking": False}
        resolved_budget = budget if budget is not None else DEFAULT_THINKING_BUDGET_BY_EFFORT.get(effort)
        params: Dict[str, Any] = {"enable_thinking": True}
        if resolved_budget is not None:
            params["thinking_budget"] = resolved_budget
        return params

    if protocol == "anthropic_thinking":
        if effort == "off":
            return {"thinking": {"type": "disabled"}}
        resolved_budget = budget if budget is not None else DEFAULT_THINKING_BUDGET_BY_EFFORT.get(effort, 4096)
        return {"thinking": {"type": "enabled", "budget_tokens": max(1024, resolved_budget)}}

    return {}


def merge_thinking_into_extra_body(
    extra_body: Dict[str, Any],
    model: Any,
    api_config: Any,
    *,
    effort_override: Optional[str] = None,
    budget_override: Optional[int] = None,
) -> Dict[str, Any]:
    """把思考配置合并到 extra_body；未显式覆盖时不覆盖用户 custom_params 中手动声明的思考参数。"""
    has_manual_thinking = any(k in extra_body for k in _THINKING_BODY_KEYS)
    if has_manual_thinking and effort_override is None and budget_override is None:
        return {}
    params = build_thinking_params(
        model,
        api_config,
        effort_override=effort_override,
        budget_override=budget_override,
    )
    if params:
        if effort_override is not None or budget_override is not None:
            for k in _THINKING_BODY_KEYS:
                extra_body.pop(k, None)
        extra_body.update(params)
    return params


def _detect_web_tool_dialect(model: Any, api_config: Any) -> str:
    """根据 API 配置与模型标识推断对话内嵌联网工具的协议方言。"""
    hints = " ".join(
        str(x or "").lower()
        for x in (
            getattr(api_config, "api_type", None),
            getattr(api_config, "provider", None),
            getattr(api_config, "api_url", None),
            getattr(model, "provider", None),
            getattr(model, "model_id", None),
        )
    )
    if "deepseek" in hints:
        return "deepseek"
    if any(k in hints for k in ("dashscope", "aliyuncs", "qwen")):
        return "dashscope"
    if any(k in hints for k in ("bigmodel", "zhipu", "glm")):
        return "zhipu"
    return "openai_compatible"


def merge_builtin_web_tools_into_extra_body(
    extra_body: Dict[str, Any],
    model: Any,
    api_config: Any,
    *,
    enable_web_search: bool = False,
    enable_read_url: bool = False,
) -> List[str]:
    """根据模型声明的 supported_tools 自动把对话内嵌联网工具合并到 extra_body。

    不覆盖用户在 custom_params / extra_params 中手动声明的同名工具。
    返回本次生效的联网/网页工具标识列表。
    """
    active_tools: List[str] = []
    if not enable_web_search and not enable_read_url:
        return active_tools

    supported = {str(t).strip().lower() for t in (getattr(model, "supported_tools", None) or []) if t}
    existing_tools = extra_body.get("tools")
    existing_tool_types = {
        str(item.get("type") or "").strip().lower()
        for item in (existing_tools if isinstance(existing_tools, list) else [])
        if isinstance(item, dict)
    }

    # 记录用户已在 custom_params / extra_params 手动配置的联网参数
    for t in existing_tool_types:
        if "search" in t or "read_url" in t:
            active_tools.append(t)
    if extra_body.get("enable_search"):
        active_tools.append("enable_search")

    dialect = _detect_web_tool_dialect(model, api_config)
    tools_to_add: List[Dict[str, Any]] = []

    if dialect == "deepseek":
        if (
            enable_web_search
            and MODEL_TOOL_WEB_SEARCH in supported
            and "deepseek_web_search" not in existing_tool_types
            and not any("search" in t for t in existing_tool_types)
        ):
            tools_to_add.append({"type": "deepseek_web_search"})
            active_tools.append("deepseek_web_search")
        if (
            enable_read_url
            and MODEL_TOOL_READ_URL in supported
            and "deepseek_read_url" not in existing_tool_types
        ):
            tools_to_add.append({"type": "deepseek_read_url"})
            active_tools.append("deepseek_read_url")
    elif dialect == "dashscope":
        if enable_web_search and MODEL_TOOL_WEB_SEARCH in supported and "enable_search" not in extra_body:
            extra_body["enable_search"] = True
            active_tools.append("enable_search")
    elif dialect == "zhipu":
        if (
            enable_web_search
            and MODEL_TOOL_WEB_SEARCH in supported
            and not any("search" in t for t in existing_tool_types)
        ):
            tools_to_add.append({"type": "web_search", "web_search": {"enable": True}})
            active_tools.append("web_search")
    else:
        if (
            enable_web_search
            and MODEL_TOOL_WEB_SEARCH in supported
            and not any("search" in t for t in existing_tool_types)
            and not extra_body.get("enable_search")
        ):
            tools_to_add.append({"type": "web_search"})
            active_tools.append("web_search")

    if tools_to_add:
        merged_tools = list(existing_tools) if isinstance(existing_tools, list) else []
        merged_tools.extend(tools_to_add)
        extra_body["tools"] = merged_tools

    return active_tools


def _map_api_type(api_type_raw: Optional[str]) -> str:
    if not api_type_raw:
        return ApiType.GENERIC
    x = str(api_type_raw).strip().lower()
    if x in ("openai", "open_ai"):
        return ApiType.OPENAI
    if x == "deepseek":
        return ApiType.DEEPSEEK
    return ApiType.GENERIC


def resolve_decision_llm_model_id(
    strategy_config: Optional[Dict[str, Any]],
    agent_llm_model_id: Optional[int] = None,
) -> Optional[int]:
    """策略配置优先，其次 Agent 表上的 llm_model_id。"""
    cfg = strategy_config or {}
    mid = cfg.get("decisionLlmModelId")
    if mid is not None:
        try:
            return int(mid)
        except (TypeError, ValueError):
            pass
    if agent_llm_model_id is not None:
        return int(agent_llm_model_id)
    return None


def resolve_executor_llm_model_id(
    strategy_config: Optional[Dict[str, Any]],
    agent_llm_model_id: Optional[int] = None,
) -> Optional[int]:
    """解析辅助执行小脑模型 ID：优先 strategy_config.executorLlmModelId，未配置时回退主计划模型。"""
    cfg = strategy_config or {}
    mid = cfg.get("executorLlmModelId")
    if mid is not None and str(mid).strip() != "":
        try:
            val = int(mid)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return resolve_decision_llm_model_id(cfg, agent_llm_model_id)


def resolve_decision_llm_temperature(strategy_config: Optional[Dict[str, Any]], default: float = 0.3) -> float:
    cfg = strategy_config or {}
    temp = cfg.get("decisionLlmTemperature")
    if temp is not None:
        try:
            return float(temp)
        except (TypeError, ValueError):
            pass
    llm_cfg = cfg.get("llm") or {}
    temp = llm_cfg.get("temperature")
    if temp is not None:
        try:
            return float(temp)
        except (TypeError, ValueError):
            pass
    return default


async def build_llm_from_managed_model(
    session: AsyncSession,
    llm_model_id: int,
    temperature: float = 0.3,
    *,
    enable_web_search: bool = False,
    enable_read_url: bool = False,
    thinking_effort: Optional[str] = None,
    thinking_budget_tokens: Optional[int] = None,
    timeout: Optional[float] = None,
    max_output_tokens_override: Optional[int] = None,
) -> Tuple[Optional[BaseLLM], Optional[str], Optional[str]]:
    """
    根据模型管理记录构造 LLM。

    Returns:
        (llm, error_message, model_display_name)
    """
    model = await get_model_by_id(session, llm_model_id)
    if not model:
        return None, f"未找到模型 id={llm_model_id}", None
    if not model.api_config_id:
        return None, "模型未绑定 API 配置", None

    cfg = await get_api_config_by_id(session, model.api_config_id)
    if not cfg or not (cfg.api_key or "").strip():
        return None, "API 配置缺失或 Key 为空", None

    api_type = _map_api_type(cfg.api_type)
    extra_headers = dict(cfg.extra_headers) if cfg.extra_headers else None
    extra_body: Dict[str, Any] = {}
    if cfg.extra_params:
        extra_body.update(dict(cfg.extra_params))
    if model.custom_params:
        extra_body.update(dict(model.custom_params))
    injected_thinking = merge_thinking_into_extra_body(
        extra_body,
        model,
        cfg,
        effort_override=thinking_effort,
        budget_override=thinking_budget_tokens,
    )
    if enable_web_search or enable_read_url:
        merge_builtin_web_tools_into_extra_body(
            extra_body,
            model,
            cfg,
            enable_web_search=enable_web_search,
            enable_read_url=enable_read_url,
        )

    raw_supports_temp = getattr(model, "supports_temperature", None)
    send_temperature = True if raw_supports_temp is None else bool(raw_supports_temp)
    # Anthropic 协议开启 thinking 时不接受非 1 的 temperature，自动省略 temperature
    if (
        detect_thinking_protocol(model, cfg) == "anthropic_thinking"
        and isinstance(extra_body.get("thinking"), dict)
        and extra_body["thinking"].get("type") == "enabled"
    ):
        send_temperature = False

    if (extra_body or not send_temperature) and api_type in (ApiType.OPENAI, ApiType.DEEPSEEK):
        logger.debug("模型含 extra 参数或禁用 temperature，改用 generic 客户端")
        api_type = ApiType.GENERIC

    display_name = (model.name or "").strip() or model.model_id
    configured_output_tokens = getattr(model, "max_output_tokens", None)
    output_tokens = (
        max_output_tokens_override
        or configured_output_tokens
        or model.max_tokens
        or DEFAULT_MAX_OUTPUT_TOKENS
    )
    configured_timeout = getattr(model, "timeout_seconds", None)
    resolved_timeout = timeout if timeout is not None else configured_timeout
    logger.info(
        "决策 LLM 构造参数: "
        f"model={model.model_id}, max_output_tokens={output_tokens}, "
        f"configured_output_tokens={configured_output_tokens}, "
        f"context_limit={model.max_tokens}, "
        f"use_max_completion_tokens={bool(model.use_max_completion_tokens)}, "
        f"send_temperature={send_temperature}, "
        f"timeout={resolved_timeout or 'default'}, "
        f"thinking={injected_thinking or 'default'}"
    )
    create_kwargs: Dict[str, Any] = {
        "model_name": model.model_id,
        "api_key": cfg.api_key.strip(),
        "api_type": api_type,
        "api_url": cfg.api_url,
        "temperature": float(temperature),
        "send_temperature": send_temperature,
        "max_tokens": output_tokens,
        "use_max_completion_tokens": bool(model.use_max_completion_tokens),
        "extra_headers": extra_headers,
        "extra_body": extra_body if extra_body else None,
    }
    if resolved_timeout is not None:
        create_kwargs["timeout"] = float(resolved_timeout)
    llm = LLMFactory.create_llm_direct(**create_kwargs)
    if not llm:
        return None, "LLMFactory 创建失败", None
    declared_tools = [str(t).strip() for t in (getattr(model, "supported_tools", None) or []) if t]
    declared_tags = {str(t).strip().lower() for t in (getattr(model, "tags", None) or []) if t}
    # 兼容用户在模型管理中通过能力勾选 vision 或通过标签标记「视觉/识图/多模态」
    if (
        MODEL_TOOL_VISION not in {t.lower() for t in declared_tools}
        and declared_tags.intersection({"vision", "视觉", "识图", "多模态", "看图"})
    ):
        declared_tools.append(MODEL_TOOL_VISION)
    set_llm_supported_tools(llm, declared_tools)

    # 绑定单次调用的思考程度覆写解析器，支持 chat_complete(..., thinking_effort="low")
    model_snapshot = model
    cfg_snapshot = cfg
    set_llm_thinking_resolver(
        llm,
        lambda *, thinking_effort=None, thinking_budget_tokens=None: build_thinking_params(
            model_snapshot,
            cfg_snapshot,
            effort_override=thinking_effort,
            budget_override=thinking_budget_tokens,
        ),
    )
    return llm, None, display_name


def build_llm_from_env_config(strategy_config: Optional[Dict[str, Any]], temperature: Optional[float] = None) -> Optional[BaseLLM]:
    """【已废弃】曾用 strategy_config.llm + 环境变量兜底构造 LLM。

    模型统一走数据库（模型管理），此函数保留仅为兼容旧的导入语句，
    调用时直接返回 None，不再从环境变量读取 key。
    """
    logger.warning("build_llm_from_env_config 已废弃：模型请通过『模型管理』配置（DB 为唯一来源）")
    return None


async def resolve_default_llm(
    session: AsyncSession,
    temperature: float = 0.7,
) -> Tuple[Optional[BaseLLM], Optional[str], Optional[str]]:
    """解析数据库中的默认模型并构造 LLM。

    这是 Agent 未显式绑定模型时**唯一**的来源：
    只读 `model_compare_model.is_default = 1 且 is_active = 1` 的那条记录，
    不存在任何环境变量/本地兜底模型。

    Returns:
        (llm, error_message, model_display_name)
    """
    from app.v1.crud.model_management_crud import get_default_model

    model = await get_default_model(session)
    if not model:
        return None, "模型管理中没有默认模型（请在「模型管理」里把某个模型设为默认）", None

    return await build_llm_from_managed_model(session, model.id, temperature)


async def build_decision_llm(
    session: AsyncSession,
    strategy_config: Optional[Dict[str, Any]],
    agent_llm_model_id: Optional[int] = None,
    temperature: Optional[float] = None,
) -> Tuple[Optional[BaseLLM], Optional[int], Optional[str]]:
    """
    为交易决策 Agent 构造 LLM。

    优先级：策略 decisionLlmModelId → Agent.llm_model_id。
    两者都没有时直接返回错误，不再回退到环境变量里的模型。
    """
    cfg = strategy_config or {}
    temp = temperature if temperature is not None else resolve_decision_llm_temperature(cfg)
    model_id = resolve_decision_llm_model_id(cfg, agent_llm_model_id)

    if model_id is not None:
        llm, err, name = await build_llm_from_managed_model(session, model_id, temp)
        if llm:
            logger.info(
                f"决策 LLM 已使用模型管理: llm_model_id={model_id}, "
                f"display_name={name}, temperature={temp}"
            )
            return llm, model_id, name
        logger.warning(f"决策 LLM 模型管理加载失败(id={model_id}): {err}")
        return None, model_id, None

    logger.error(
        "决策 LLM 未配置：请在策略里选择 decisionLlmModelId，"
        "或给交易 Agent 绑定 llm_model_id（模型统一来自「模型管理」，不再使用环境变量兜底）"
    )
    return None, None, None


async def build_playbook_llm_pair(
    session: AsyncSession,
    strategy_config: Optional[Dict[str, Any]],
    agent_llm_model_id: Optional[int] = None,
    temperature: Optional[float] = None,
) -> Tuple[Optional[BaseLLM], Optional[BaseLLM], Dict[str, Any]]:
    """
    为双脑 CIO Playbook 引擎构造 (planner_llm, executor_llm, meta)：
    - planner_llm：主计划大脑（顶级模型，来自 decisionLlmModelId / agent.llm_model_id），专注 4H+ 高价值大波段主计划；
    - executor_llm：辅助执行小脑（如 DeepSeek，来自 executorLlmModelId），专注低延迟触价终审/防守/复盘；
      若未单独配置 executorLlmModelId 或与主脑 ID 相同，则直接复用 planner_llm（100% 向下兼容）。
    """
    cfg = strategy_config or {}
    temp = temperature if temperature is not None else resolve_decision_llm_temperature(cfg)
    planner_llm, planner_id, planner_name = await build_decision_llm(
        session,
        cfg,
        agent_llm_model_id=agent_llm_model_id,
        temperature=temp,
    )
    exec_id_cfg = resolve_executor_llm_model_id(cfg, agent_llm_model_id)

    executor_llm = planner_llm
    executor_id = planner_id
    executor_name = planner_name
    if exec_id_cfg is not None and exec_id_cfg != planner_id:
        built_exec, err, built_name = await build_llm_from_managed_model(session, exec_id_cfg, temp)
        if built_exec is not None:
            executor_llm = built_exec
            executor_id = exec_id_cfg
            executor_name = built_name
            logger.info(
                f"双脑路由已启用: planner=({planner_id}:{planner_name}), "
                f"executor=({executor_id}:{executor_name}), temperature={temp}"
            )
        else:
            logger.warning(
                f"辅助执行模型加载失败(id={exec_id_cfg}): {err}，自动回退复用主计划模型({planner_id}:{planner_name})"
            )

    meta = {
        "planner_model_id": planner_id,
        "planner_model_name": planner_name,
        "executor_model_id": executor_id,
        "executor_model_name": executor_name,
        "dual_brain": bool(planner_id is not None and executor_id is not None and planner_id != executor_id),
    }
    return planner_llm, executor_llm, meta
