"""精简交易决策入口（专用于确定性规则策略模式）。

旧版 trader v1（TraderAgent / TraderOrchestrator / TraderToolGateway）已物理移除；
AI 自主交易模式统一由 ``trader.playbook.PlaybookCoordinator`` 驱动。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

from decision.rule_engine import RuleDecisionEngine, resolve_rule_params
from decision.types import resolve_decision_mode


class TradingDecisionAgent:
    """确定性规则策略决策器（兼容实盘调度、模拟盘与回测入口）。"""

    def __init__(
        self,
        agent_id: str = "trading_decision_agent",
        agent_name: str = "交易决策Agent",
        llm: Any = None,
        strategy_config: Optional[Dict[str, Any]] = None,
        state_store: Any = None,
        event_store: Any = None,
        **_: Any,
    ) -> None:
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.llm = llm
        self.strategy_config: Dict[str, Any] = dict(strategy_config or {})
        self.decision_mode = resolve_decision_mode(self.strategy_config)
        self.state_store = state_store
        self.event_store = event_store

    async def make_decision(
        self,
        snapshot: Any,
        account: Any,
        risk_manager: Any = None,
        analysis_context: Optional[Dict[str, Any]] = None,
        decision_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        mode = decision_mode or self.decision_mode
        if mode == "rule":
            decision = await RuleDecisionEngine(self.strategy_config).evaluate(
                snapshot, account, analysis_context
            )
            self._attach_rule_protection(decision, snapshot)
            decision["decision_mode"] = "rule"
            return decision
        return {
            "action": "hold",
            "symbol": None,
            "quantity": 0,
            "confidence": 0.0,
            "reason": "旧版非 Playbook 交易员引擎已下线，AI 模式请使用 CIO 计划驱动引擎（Playbook）",
            "signals": ["legacy_trader_v1_retired"],
            "decision_mode": mode,
        }

    def _attach_rule_protection(self, decision: Dict[str, Any], snapshot: Any) -> None:
        action = str(decision.get("action") or "")
        if action not in {"open_long", "open_short", "add_long", "add_short"}:
            return
        symbol = str(decision.get("symbol") or "")
        price = Decimal(str((getattr(snapshot, "prices", {}) or {}).get(symbol) or 0))
        if price <= 0:
            return
        params = resolve_rule_params(self.strategy_config)
        signals = [str(item).lower() for item in decision.get("signals") or []]
        is_range = any("range" in item or "boll" in item for item in signals)
        stop_pct = Decimal(str(params["range_stop_loss" if is_range else "trend_stop_loss"])) / 100
        take_pct = Decimal(str(params["range_take_profit" if is_range else "trend_take_profit"])) / 100
        is_long = action.endswith("_long")
        stop = price * (Decimal("1") - stop_pct if is_long else Decimal("1") + stop_pct)
        take = price * (Decimal("1") + take_pct if is_long else Decimal("1") - take_pct)
        decision["stop_loss_price"] = float(stop)
        decision["take_profit_price"] = float(take)
        decision["trade_plan"] = {
            "thesis": decision.get("reason") or "rule strategy entry",
            "invalidation": "protective stop reached",
            "stop_loss_price": float(stop),
            "take_profit_price": float(take),
        }


TraderAgent = TradingDecisionAgent

__all__ = ["TradingDecisionAgent", "TraderAgent"]
