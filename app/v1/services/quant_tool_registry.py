"""Reviewed query allowlist grouped by business domain. Model arguments never contain user/tenant identities."""

from __future__ import annotations

from functools import lru_cache

from app.v1.services.quant_query_service import QuantQueryService
from core.agent_runtime.tool_routing import ToolGroup, ToolRouter
from core.agent_runtime.tools import ConversationTool

TOOLSET_VERSION_FLAT = "quant-read-v1"
TOOLSET_VERSION_ROUTED = "quant-routed-v2"

ID = {"type": "string", "minLength": 1, "maxLength": 64}
SYMBOL = {"type": "string", "pattern": "^[A-Z0-9]{2,15}(-?[A-Z0-9]{2,15}){0,2}$", "maxLength": 40}
INTERVAL = {"type": "string", "enum": ["1m", "5m", "15m", "30m", "1h", "4h", "1d"]}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 30}
PAGE = {"type": "integer", "minimum": 1, "maximum": 100}
TEXT = {"type": "string", "maxLength": 80}
DATE = {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}

QUANT_TOOL_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        name="core",
        title="基础工具",
        description="北京时间等基础通用查询。",
        always_active=True,
        priority=0,
    ),
    ToolGroup(
        name="market",
        title="公开行情与技术指标",
        description="OKX 交易对、实时报价、K线、盘口、公开成交、涨跌幅榜、技术指标、多周期快照与自选。",
        keywords=(
            "行情", "价格", "报价", "现价", "k线", "kline", "盘口", "深度", "买一", "卖一",
            "涨跌", "涨幅", "跌幅", "成交额", "榜单", "大盘", "市场", "指标", "均线",
            "rsi", "macd", "kdj", "boll", "布林", "ema", "sma", "atr", "多周期", "周期",
            "自选", "交易对", "币种", "维护", "走势", "趋势", "支撑", "阻力", "orderbook",
            "ticker", "symbol", "movers", "indicator",
        ),
        patterns=(
            r"\b[A-Z0-9]{2,12}-USDT(?:-SWAP)?\b",
            r"\b(?:btc|eth|sol|bnb|xrp|doge|okb|ton|ada|avax|link|sui|pepe|usdt|spot|swap)\b",
        ),
        priority=10,
    ),
    ToolGroup(
        name="research",
        title="投研与技术报告",
        description="已有技术分析报告检索、报告详情与多源研究简报组装。",
        keywords=(
            "研报", "报告", "技术报告", "技术分析", "简报", "投研", "深度分析",
            "机会", "扫描", "report", "research", "brief",
        ),
        priority=15,
    ),
    ToolGroup(
        name="account",
        title="实盘账户、持仓与风控",
        description="绑定账户列表、美元权益与余额、实时持仓、持仓历史、挂单、止盈止损、盈亏统计与敞口风险。",
        keywords=(
            "账户", "账号", "余额", "权益", "资金", "持仓", "仓位", "多单", "空单",
            "挂单", "委托", "条件单", "止盈", "止损", "盈亏", "收益", "亏损", "手续费",
            "风险", "敞口", "集中度", "实盘", "强平", "杠杆", "保证金",
            "position", "order", "balance", "pnl", "risk", "equity", "exposure",
        ),
        priority=20,
    ),
    ToolGroup(
        name="backtest",
        title="策略回测与复盘",
        description="回测列表、详情、进度、成交记录、决策记录、权益曲线、最大回撤、多回测对比、区间K线与报告导出。",
        keywords=(
            "回测", "回撤", "最大回撤", "权益曲线", "策略表现", "对比回测", "回测对比",
            "历史成交", "导出", "csv", "胜率", "夏普", "复盘",
            "backtest", "drawdown", "sharpe", "export",
        ),
        priority=30,
    ),
    ToolGroup(
        name="paper",
        title="模拟盘账户与交易",
        description="模拟盘账户总览、模拟持仓、模拟成交与已存模拟决策。",
        keywords=(
            "模拟盘", "模拟账户", "模拟交易", "模拟持仓", "模拟成交", "模拟决策",
            "虚拟盘", "paper",
        ),
        priority=40,
    ),
    ToolGroup(
        name="trading_agent",
        title="自动交易 Agent 与策略",
        description="交易 Agent 列表、调度状态与审计、策略配置、收益表现、研究上下文与异常诊断。",
        keywords=(
            "agent", "交易agent", "交易机器人", "机器人", "自动交易", "策略配置", "调度",
            "冷却", "诊断", "运行状态", "实盘策略", "剧本", "作战", "playbook", "cio",
        ),
        priority=50,
    ),
    ToolGroup(
        name="playbook",
        title="CIO 作战室与经验复盘",
        description="交易 Agent 的最新与历史 CIO 作战剧本（战略/战术观点、资金姿态、行动计划、唤醒哨兵）、投委会指令、平仓对比复盘与长期纪律经验库。",
        keywords=(
            "playbook", "作战", "作战室", "剧本", "作战计划", "cio", "行动计划", "唤醒", "哨兵",
            "投委会", "指令", "平仓复盘", "交易复盘", "复盘报告", "经验库", "教训", "投资纪律",
            "纪律", "资金姿态", "战略", "战术", "post_mortem", "directive", "lesson",
        ),
        priority=55,
    ),
    ToolGroup(
        name="news",
        title="消息面、宏观日历与实时快讯",
        description="实时宏观经济日历（CPI/非农/FOMC等）、加密恐慌贪婪指数、多源实时联网快讯，以及用户资讯采集任务检索。",
        keywords=(
            "新闻", "资讯", "消息面", "快讯", "突发", "热点", "利好", "利空",
            "宏观", "日历", "财经日历", "cpi", "pce", "非农", "fomc", "美联储", "利率", "降息", "加息", "鲍威尔",
            "舆情", "情绪", "恐慌", "贪婪", "fgi", "采集",
            "news", "flash", "macro", "calendar", "sentiment", "fear", "greed",
        ),
        priority=60,
    ),
    ToolGroup(
        name="usage",
        title="模型用量与费用",
        description="当前用户归属的模型请求次数、Token 消耗与费用汇总。",
        keywords=(
            "token", "费用", "成本", "用量", "消耗", "账单", "花费", "llm", "模型调用",
            "cost", "usage", "billing",
        ),
        priority=70,
    ),
    ToolGroup(
        name="monitor",
        title="行情监控与告警",
        description="管理员读取自己配置的行情监控任务及提醒触发、推送结果。",
        keywords=(
            "监控", "告警", "提醒", "推送", "触发", "通知", "飞书", "webhook",
            "monitor", "alert",
        ),
        priority=80,
    ),
)


@lru_cache(maxsize=1)
def quant_tool_router() -> ToolRouter:
    return ToolRouter(QUANT_TOOL_GROUPS)


def summarize_tool_groups(tools, router: ToolRouter | None = None) -> list[dict]:
    """Summarize authorized tools by domain group for API capability discovery."""
    active_router = router or quant_tool_router()
    grouped: dict[str, list[ConversationTool]] = {}
    for tool in tools:
        grouped.setdefault(tool.group, []).append(tool)
    summary = []
    for name in active_router.ordered_group_names(set(grouped.keys())):
        meta = active_router.get_group(name)
        items = grouped[name]
        summary.append({
            "name": meta.name,
            "title": meta.title,
            "description": meta.description,
            "always_active": meta.always_active,
            "tool_count": len(items),
            "tools": [tool.name for tool in items],
        })
    return summary


def _register_public_market_tools(add):
    add("market_symbols", "搜索OKX交易对及交易规格。", {"keyword": TEXT, "inst_type": {"enum": ["SPOT", "SWAP", "FUTURES"]}, "limit": LIMIT}, group="market")
    add("market_quote", "查询最新成交报价与24小时行情；回答现在价格优先用此工具。", {"symbol": SYMBOL}, ["symbol"], group="market", always_expose=True)
    add("market_orderbook", "查询买卖盘口深度与时间。", {"symbol": SYMBOL, "depth": {"type": "integer", "enum": [5, 10, 20]}}, ["symbol"], group="market")
    add("market_recent_trades", "查询公开市场近期成交，不是个人成交。", {"symbol": SYMBOL, "limit": LIMIT}, ["symbol"], group="market")
    add("market_movers", "OKX现货USDT涨幅、跌幅或成交额榜。", {"metric": {"enum": ["gainers", "losers", "volume"]}, "limit": LIMIT}, group="market")
    add("market_overview", "查询BTC/ETH及现货市场榜单摘要。", group="market")
    add("exchange_system_status", "查询OKX维护状态。", group="market")
    add("technical_indicators", "计算均线、RSI、MACD等指标；不生成新LLM报告。", {"symbol": SYMBOL, "interval": INTERVAL}, ["symbol"], group="market")
    add("multi_timeframe_snapshot", "查询同一标的最多三个周期的技术指标。", {"symbol": SYMBOL, "intervals": {"type": "array", "items": INTERVAL, "minItems": 1, "maxItems": 3, "uniqueItems": True}}, ["symbol"], group="market")


def _register_private_market_and_research_tools(add):
    add("research_brief", "组合报价、技术指标及可选已采集资讯，供当前模型整理简报。", {"symbol": SYMBOL, "interval": INTERVAL, "news_agent_id": ID}, ["symbol"], group="research")
    add("list_favorite_symbols", "读取我的自选交易对。", {"limit": LIMIT}, group="market")
    add("list_technical_reports", "查询我已有的技术报告列表。", {"page": PAGE, "limit": LIMIT}, group="research")
    add("technical_report_detail", "读取我的已有报告，不重新生成。", {"record_id": ID}, ["record_id"], group="research")


def _register_account_tools(add):
    add("list_exchange_accounts", "查询我绑定账户的显示信息，不含密钥。", {"limit": LIMIT}, group="account", always_expose=True)
    add("account_overview", "读取我选定账户的美元权益和余额；注意环境与完整性。", {"account_id": ID, "limit": LIMIT}, ["account_id"], group="account")
    add("list_positions", "读取我选定账户的真实持仓。", {"account_id": ID, "symbol": SYMBOL, "limit": LIMIT}, ["account_id"], group="account")
    add("position_history", "读取我选定账户近期持仓历史。", {"account_id": ID, "symbol": SYMBOL, "limit": LIMIT}, ["account_id"], group="account")
    add("list_pending_orders", "查询我的普通挂单，不能撤单。", {"account_id": ID, "symbol": SYMBOL, "limit": LIMIT}, ["account_id"], group="account")
    add("list_protection_orders", "查询我的止盈止损条件委托，覆盖范围见返回说明。", {"account_id": ID, "symbol": SYMBOL, "limit": LIMIT}, ["account_id"], group="account")
    add("account_profit_summary", "我的近期已实现盈亏与手续费；无期初权益时不计算收益率。", {"from_date": DATE, "to_date": DATE, "exchange": {"enum": ["okx"]}}, group="account")
    add("account_profit_breakdown", "按标的、交易所或日期汇总我近期返回的盈亏。", {"group_by": {"enum": ["symbol", "exchange", "day"]}, "from_date": DATE, "to_date": DATE}, group="account")
    add("portfolio_risk_summary", "计算选定账户的名义敞口与集中度，不把未知值当零。", {"account_id": ID}, ["account_id"], group="account")


def _register_backtest_tools(add):
    add("backtest_detail", "读取我的回测配置、费用和统计详情。", {"backtest_id": ID}, ["backtest_id"], group="backtest")
    add("backtest_progress", "查询我的回测进度及失败状态，不重跑。", {"backtest_id": ID}, ["backtest_id"], group="backtest")
    add("backtest_trades", "分页查询我的回测成交，可按全局盈亏排序。", {"backtest_id": ID, "page": PAGE, "limit": LIMIT, "order": {"enum": ["recent", "oldest", "largest_loss", "largest_profit"]}}, ["backtest_id"], group="backtest")
    add("backtest_decisions", "读取我的回测决策及执行结果，不返回隐藏思维链。", {"backtest_id": ID, "decision_id": ID, "page": PAGE, "limit": LIMIT}, ["backtest_id"], group="backtest")
    add("backtest_equity", "读取抽样权益曲线及全量曲线回撤计算。", {"backtest_id": ID, "limit": {"type": "integer", "minimum": 5, "maximum": 100}}, ["backtest_id"], group="backtest")
    add("backtest_drawdown_analysis", "从完整已存权益曲线计算最大回撤起止与恢复时间。", {"backtest_id": ID}, ["backtest_id"], group="backtest")
    add("compare_backtests", "比较我的2至5个回测，并指出区间、资金、费用等不可比项。", {"backtest_ids": {"type": "array", "items": ID, "minItems": 2, "maxItems": 5, "uniqueItems": True}}, ["backtest_ids"], group="backtest")
    add("backtest_market_context", "读取我的回测执行区间已存K线，不读取区间之后行情。", {"backtest_id": ID, "symbol": SYMBOL, "limit": LIMIT}, ["backtest_id"], group="backtest")
    add("export_backtest_report", "取得我回测报告的受鉴权下载路径。", {"backtest_id": ID}, ["backtest_id"], group="backtest")


def _register_paper_tools(add):
    add("paper_accounts_summary", "仅读我的模拟盘总览，不自动创建账户。", {"range_name": {"enum": ["7D", "30D", "90D", "ALL"]}, "limit": LIMIT}, group="paper")
    add("paper_positions", "查询我的模拟账户持仓，与真实资金分开。", {"account_id": ID}, ["account_id"], group="paper")
    add("paper_trades", "查询我的模拟成交。", {"account_id": ID, "limit": LIMIT}, ["account_id"], group="paper")
    add("paper_decisions", "查询我的已存模拟决策，不触发新决策。", {"account_id": ID, "limit": LIMIT}, ["account_id"], group="paper")


def _register_trading_agent_tools(add):
    add("list_trading_agents", "查询我的交易Agent列表与状态。", {"limit": LIMIT}, group="trading_agent")
    add("trading_agent_status", "查询我的交易Agent调度状态及近期审计事实。", {"agent_id": ID, "limit": LIMIT}, ["agent_id"], group="trading_agent")
    add("trading_agent_strategy", "只读查询我的Agent策略配置。", {"agent_id": ID}, ["agent_id"], group="trading_agent")
    add("trading_agent_performance", "查询我的Agent收益记录和操作摘要。", {"agent_id": ID, "period": {"enum": ["1d", "7d", "30d", "90d"]}, "limit": LIMIT}, ["agent_id"], group="trading_agent")
    add("trading_agent_research_context", "只读组装我的Agent消息面及已有技术面依据，不调用额外模型。", {"agent_id": ID}, ["agent_id"], group="trading_agent")
    add("trading_agent_diagnosis", "诊断我的Agent冷却、错误及配置缺口，不启动决策或重启。", {"agent_id": ID}, ["agent_id"], group="trading_agent")


def _register_playbook_tools(add):
    add(
        "playbook_latest",
        "只读查询指定交易Agent最新一版CIO作战剧本（战略/战术观点、资金姿态与预算、行动计划、唤醒哨兵与修订摘要）。",
        {"agent_id": ID},
        ["agent_id"],
        group="playbook",
    )
    add(
        "playbook_history",
        "只读查询指定交易Agent历史作战剧本版本演进摘要（版本、触发原因、多空转向与修订说明）。",
        {"agent_id": ID, "limit": {"type": "integer", "minimum": 1, "maximum": 20}},
        ["agent_id"],
        group="playbook",
    )
    add(
        "playbook_directives",
        "只读查询指定交易Agent的投委会人工指令列表，可筛选当前生效中的指令。",
        {"agent_id": ID, "only_active": {"type": "boolean"}, "limit": LIMIT},
        ["agent_id"],
        group="playbook",
    )
    add(
        "playbook_post_mortems",
        "只读查询指定交易Agent的自动平仓对比复盘报告（计划与实际出入场价、盈亏、纪律评分与改进建议）。",
        {
            "agent_id": ID,
            "outcome": {"type": "string", "enum": ["all", "win", "loss", "breakeven"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        ["agent_id"],
        group="playbook",
    )
    add(
        "playbook_lessons",
        "只读查询指定交易Agent的长期投资纪律与经验记忆库，可按启用状态和分类过滤。",
        {
            "agent_id": ID,
            "only_enabled": {"type": "boolean"},
            "category": {"type": "string", "enum": ["all", "entry", "exit", "risk", "regime", "sizing", "psychology", "capital"]},
            "limit": LIMIT,
        },
        ["agent_id"],
        group="playbook",
    )


def _register_public_news_tools(add):
    add(
        "macro_economic_calendar",
        "查询实时宏观经济财经日历（华尔街见闻+ForexFactory，覆盖CPI/非农/FOMC/利率决议的前值、预期与公布值）。",
        {
            "lookback_hours": {"type": "integer", "minimum": 0, "maximum": 24},
            "lookahead_hours": {"type": "integer", "minimum": 1, "maximum": 168},
            "tier1_only": {"type": "boolean"},
            "limit": LIMIT,
        },
        group="news",
    )
    add(
        "market_fear_greed_index",
        "查询加密市场实时恐慌与贪婪指数（Alternative.me 0-100分值、中文评级、日变化与近7日走势）。",
        group="news",
    )
    add(
        "live_market_news",
        "实时联网抓取多源加密与全球宏观快讯（Odaily/PANews/Cointelegraph/华尔街见闻/GoogleNews），支持按币种、关键词和赛道筛选。",
        {
            "symbols": {"type": "array", "items": SYMBOL, "minItems": 1, "maxItems": 5, "uniqueItems": True},
            "keyword": TEXT,
            "sector": {"type": "string", "enum": ["all", "crypto", "macro", "etf_flow", "regulation", "onchain", "market_sentiment"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        group="news",
    )


def _register_news_and_usage_tools(add):
    add("list_news_sources", "查询我的消息面采集任务。", {"limit": LIMIT}, group="news")
    add("query_news_timeline", "查询我的已采集资讯，来源未独立核实。", {"agent_id": ID, "keyword": TEXT, "page": PAGE, "limit": LIMIT, "from_date": DATE, "to_date": DATE}, ["agent_id"], group="news")
    add("llm_usage_summary", "汇总明确归属于我的模型Token与费用，不包含未归属日志。", {"days": {"type": "integer", "minimum": 1, "maximum": 90}}, group="usage")


def _register_admin_monitor_tools(add):
    add("monitor_tasks", "管理员读取自己配置的行情监控任务。", {"limit": LIMIT}, group="monitor")
    add("monitor_events", "管理员读取自己的提醒触发与推送结果。", {"task_id": ID, "limit": LIMIT}, group="monitor")


def quant_tools(user_id, session, *, is_admin=False):
    service = QuantQueryService(user_id, session)
    tools: list[ConversationTool] = []

    def add(name, description, properties=None, required=(), *, group="market", always_expose=False, tags=()):
        tools.append(
            ConversationTool(
                name,
                description,
                {
                    "type": "object",
                    "properties": properties or {},
                    "required": list(required),
                    "additionalProperties": False,
                },
                getattr(service, name),
                version=TOOLSET_VERSION_FLAT,
                group=group,
                always_expose=always_expose,
                tags=tags,
            )
        )

    _register_public_market_tools(add)
    _register_public_news_tools(add)
    if session is None:
        # Keep the public evidence bundle independent of private collection tasks.
        return tools

    _register_private_market_and_research_tools(add)
    _register_account_tools(add)
    _register_backtest_tools(add)
    _register_paper_tools(add)
    _register_trading_agent_tools(add)
    _register_playbook_tools(add)
    _register_news_and_usage_tools(add)
    if is_admin:
        _register_admin_monitor_tools(add)
    return tools
