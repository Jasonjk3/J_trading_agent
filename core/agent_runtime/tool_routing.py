"""Deterministic tool grouping and progressive disclosure router for conversation runtimes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import AbstractSet, Any, Iterable, Mapping, Sequence

ACTIVATE_TOOL_GROUPS_NAME = "activate_tool_groups"


@dataclass(frozen=True)
class ToolGroup:
    """Declarative domain group metadata used for deterministic pre-routing and discovery."""

    name: str
    title: str
    description: str
    keywords: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    always_active: bool = False
    priority: int = 100


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


class ToolRouter:
    """Zero-latency deterministic domain router with progressive catalog formatting."""

    def __init__(self, groups: Iterable[ToolGroup]):
        self._groups: dict[str, ToolGroup] = {}
        self._compiled_patterns: dict[str, tuple[re.Pattern[str], ...]] = {}
        self._lower_keywords: dict[str, tuple[str, ...]] = {}
        for group in groups:
            if group.name in self._groups:
                raise ValueError(f"duplicate tool group: {group.name}")
            self._groups[group.name] = group
            self._lower_keywords[group.name] = tuple(kw.lower() for kw in group.keywords if kw)
            self._compiled_patterns[group.name] = tuple(
                re.compile(pattern, re.IGNORECASE) for pattern in group.patterns if pattern
            )

    @property
    def groups(self) -> tuple[ToolGroup, ...]:
        return tuple(self._groups.values())

    def get_group(self, name: str) -> ToolGroup:
        group = self._groups.get(name)
        if group is not None:
            return group
        return ToolGroup(name=name, title=name, description=f"{name} 工具组", priority=999)

    def ordered_group_names(self, available_groups: AbstractSet[str]) -> tuple[str, ...]:
        return tuple(sorted(available_groups, key=lambda n: (self.get_group(n).priority, n)))

    def _score_text(self, group_name: str, text: str) -> int:
        if not text:
            return 0
        lowered = text.lower()
        hits = 0
        for kw in self._lower_keywords.get(group_name, ()):
            if kw in lowered:
                hits += 1
        for pattern in self._compiled_patterns.get(group_name, ()):
            if pattern.search(text):
                hits += 1
        return hits

    def route(
        self,
        message: str,
        history: Sequence[Any] = (),
        available_groups: AbstractSet[str] | None = None,
        *,
        max_groups: int = 3,
        history_user_turns: int = 2,
    ) -> tuple[str, ...]:
        """Select initial active groups deterministically from current message and recent user history."""
        if max_groups < 1:
            raise ValueError("max_groups must be at least 1")
        pool = set(self._groups.keys()) if available_groups is None else set(available_groups)
        always = [name for name in self.ordered_group_names(pool) if self.get_group(name).always_active]
        candidates = [name for name in self.ordered_group_names(pool) if name not in always]

        recent_user_texts: list[str] = []
        if history and history_user_turns > 0:
            for item in reversed(history):
                role = getattr(item, "role", None) if not isinstance(item, dict) else item.get("role")
                if role == "user":
                    raw = getattr(item, "content", "") if not isinstance(item, dict) else item.get("content", "")
                    text = _extract_text(raw)
                    if text:
                        recent_user_texts.append(text)
                    if len(recent_user_texts) >= history_user_turns:
                        break

        scored: list[tuple[int, int, str]] = []
        for name in candidates:
            current_hits = self._score_text(name, message)
            history_hits = sum(self._score_text(name, text) for text in recent_user_texts)
            # Current message signals dominate; recent user turns preserve follow-up continuity.
            score = min(current_hits, 5) * 10 + min(history_hits, 3) * 3
            if score > 0:
                group = self.get_group(name)
                scored.append((-score, group.priority, name))

        scored.sort()
        selected = [name for _, _, name in scored[:max_groups]]
        return tuple(self.ordered_group_names(set(always) | set(selected)))

    def build_activate_tool_schema(
        self,
        tools_by_group: Mapping[str, Sequence[Any]],
        active_groups: AbstractSet[str],
    ) -> tuple[str, dict[str, Any]] | None:
        """Build description and JSON schema for the runtime progressive-disclosure meta-tool."""
        authorized_groups = self.ordered_group_names(set(tools_by_group.keys()))
        inactive_groups = [name for name in authorized_groups if name not in active_groups]
        if not inactive_groups:
            return None

        lines = [
            "按业务分组按需加载尚未展开的系统工具。仅在当前已暴露的工具无法满足需求时调用。",
            "可加载分组：",
        ]
        for name in inactive_groups:
            group = self.get_group(name)
            tool_names = ", ".join(tool.name for tool in tools_by_group.get(name, ()))
            lines.append(f"- {name}（{group.title}）：{group.description} [工具: {tool_names}]")

        description = "\n".join(lines)
        parameters = {
            "type": "object",
            "properties": {
                "groups": {
                    "type": "array",
                    "description": "要加载的工具分组名称列表。",
                    "items": {"type": "string", "enum": list(authorized_groups)},
                    "minItems": 1,
                    "maxItems": min(4, len(authorized_groups)),
                    "uniqueItems": True,
                }
            },
            "required": ["groups"],
            "additionalProperties": False,
        }
        return description, parameters
