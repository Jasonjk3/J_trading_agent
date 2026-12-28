"""Explicit read-only tool registry and authoritative execution gateway."""

import asyncio
import hashlib
import inspect
import json
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from uuid import uuid4

from jsonschema import Draft202012Validator

from core.agent_runtime.llm_contracts import ToolDefinition
from core.agent_runtime.redaction import ToolRedactor
from core.agent_runtime.tool_routing import ACTIVATE_TOOL_GROUPS_NAME, ToolRouter


@dataclass(frozen=True)
class ConversationTool:
    name: str
    description: str
    parameters: dict[str, Any]
    callback: Callable[..., Awaitable[dict[str, Any]]]
    version: str = "1"
    side_effect: str = "none"
    group: str = "core"
    always_expose: bool = False
    tags: tuple[str, ...] = ()

    def definition(self):
        return ToolDefinition(self.name, self.description, self.parameters)


class ToolGateway:
    def __init__(
        self,
        tools,
        context,
        *,
        timeout_seconds=15,
        max_output_bytes=32768,
        router: ToolRouter | None = None,
        initial_groups=None,
        enable_routing: bool = False,
    ):
        self.tools = {}
        self.context = context
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.redactor = ToolRedactor()
        self.audit: list[dict[str, Any]] = []
        for tool in tools:
            if tool.name == ACTIVATE_TOOL_GROUPS_NAME:
                raise ValueError("reserved conversation tool: " + tool.name)
            if tool.name in self.tools:
                raise ValueError("duplicate conversation tool: " + tool.name)
            Draft202012Validator.check_schema(tool.parameters)
            self.tools[tool.name] = tool

        self.router = router or ToolRouter(())
        self.routing_enabled = bool(enable_routing)
        self._authorized_by_group = self._build_authorized_by_group()
        self.authorized_tool_count = sum(len(items) for items in self._authorized_by_group.values())
        if self.routing_enabled:
            authorized_groups = set(self._authorized_by_group.keys())
            seeded = set(initial_groups or ()) & authorized_groups
            for name in authorized_groups:
                if self.router.get_group(name).always_active or all(
                    t.always_expose for t in self._authorized_by_group[name]
                ):
                    seeded.add(name)
            self.initial_groups = self.router.ordered_group_names(seeded)
            self.active_groups: set[str] = set(self.initial_groups)
        else:
            self.initial_groups = self.router.ordered_group_names(set(self._authorized_by_group.keys()))
            self.active_groups = set(self.initial_groups)

    def _build_authorized_by_group(self) -> dict[str, list[ConversationTool]]:
        grouped: dict[str, list[ConversationTool]] = {}
        for name, tool in self.tools.items():
            if self._allowed_regular(name):
                grouped.setdefault(tool.group, []).append(tool)
        return grouped

    def _allowed_regular(self, name):
        tool = self.tools.get(name)
        return bool(tool and tool.side_effect == "none" and
                    name in self.context.principal.allowed_tools and self.context.principal.user_id)

    def _allowed(self, name):
        if name == ACTIVATE_TOOL_GROUPS_NAME:
            return bool(self.routing_enabled and self.context.principal.user_id and self._authorized_by_group)
        return self._allowed_regular(name)

    def tool_version(self, name):
        if name == ACTIVATE_TOOL_GROUPS_NAME:
            return "routing-v1"
        tool = self.tools.get(name)
        return tool.version if tool is not None else None

    def _meta_tool_spec(self):
        if not self._allowed(ACTIVATE_TOOL_GROUPS_NAME):
            return None
        return self.router.build_activate_tool_schema(self._authorized_by_group, self.active_groups)

    def _meta_tool_validation_schema(self):
        authorized_groups = list(self.router.ordered_group_names(set(self._authorized_by_group.keys())))
        return {
            "type": "object",
            "properties": {
                "groups": {
                    "type": "array",
                    "items": {"type": "string", "enum": authorized_groups},
                    "minItems": 1,
                    "maxItems": max(1, min(4, len(authorized_groups))),
                    "uniqueItems": True,
                }
            },
            "required": ["groups"],
            "additionalProperties": False,
        }

    def definitions(self):
        if not self.routing_enabled:
            return [tool.definition() for name, tool in self.tools.items() if self._allowed_regular(name)]
        visible = [
            tool.definition()
            for name, tool in self.tools.items()
            if self._allowed_regular(name) and (tool.always_expose or tool.group in self.active_groups)
        ]
        spec = self._meta_tool_spec()
        if spec is not None:
            description, parameters = spec
            visible.append(ToolDefinition(ACTIVATE_TOOL_GROUPS_NAME, description, parameters))
        return visible

    def routing_snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.routing_enabled,
            "initial_groups": list(self.initial_groups),
            "active_groups": list(self.router.ordered_group_names(self.active_groups)),
            "authorized_groups": list(self.router.ordered_group_names(set(self._authorized_by_group.keys()))),
            "authorized_tools": self.authorized_tool_count,
            "exposed_tools": len(self.definitions()),
        }

    async def _execute_activate_tool_groups(self, groups: list[str]) -> dict[str, Any]:
        authorized = set(self._authorized_by_group.keys())
        newly_activated: list[str] = []
        already_active: list[str] = []
        unlocked_tools: list[dict[str, str]] = []
        for group_name in groups:
            if group_name not in authorized:
                raise PermissionError("工具分组不可访问")
            if group_name in self.active_groups:
                already_active.append(group_name)
                continue
            self.active_groups.add(group_name)
            newly_activated.append(group_name)
            for tool in self._authorized_by_group.get(group_name, ()):
                unlocked_tools.append({
                    "name": tool.name,
                    "group": tool.group,
                    "description": tool.description,
                })
        remaining = [
            name for name in self.router.ordered_group_names(authorized)
            if name not in self.active_groups
        ]
        return {
            "activated_groups": newly_activated,
            "already_active_groups": already_active,
            "tools": unlocked_tools,
            "remaining_groups": remaining,
        }

    def reconcile_replayed_result(self, call, output, failed):
        """Reapply deterministic routing state transitions when replaying cached tool checkpoints."""
        if not self.routing_enabled or failed:
            return
        if call.name == ACTIVATE_TOOL_GROUPS_NAME and isinstance(output, dict):
            for group_name in output.get("activated_groups") or ():
                if group_name in self._authorized_by_group:
                    self.active_groups.add(group_name)
        elif call.name in self.tools and self._allowed_regular(call.name):
            self.active_groups.add(self.tools[call.name].group)

    async def execute(self, call, action_id):
        started = time.monotonic()
        entry = {
            "invocation_id": uuid4().hex, "action_id": action_id,
            "trace_id": self.context.trace_id, "tool": call.name,
            "agent_id": self.context.agent_id, "session_id": self.context.session_id,
            "user_id": self.context.principal.user_id,
            "tenant_id": self.context.principal.tenant_id,
            "input": self.redactor.view(call.arguments).value,
        }
        version = self.tool_version(call.name)
        if version is not None:
            entry["tool_version"] = version
        code = None
        output = {}
        failed = False
        try:
            # Recheck at execution, even if the model invents a call that was
            # absent from the advertised definitions.
            if not self._allowed(call.name):
                code = "TOOL_NOT_ALLOWED"
            elif call.argument_error or not isinstance(call.arguments, dict):
                code = "TOOL_INVALID_ARGUMENTS"
            elif call.name == ACTIVATE_TOOL_GROUPS_NAME:
                if any(Draft202012Validator(self._meta_tool_validation_schema()).iter_errors(call.arguments)):
                    code = "TOOL_INVALID_ARGUMENTS"
                else:
                    output = await self._execute_activate_tool_groups(**call.arguments)
            else:
                tool = self.tools[call.name]
                if any(Draft202012Validator(tool.parameters).iter_errors(call.arguments)):
                    code = "TOOL_INVALID_ARGUMENTS"
                elif not inspect.iscoroutinefunction(tool.callback):
                    # Thread timeouts cannot stop a blocking function or its side
                    # effects. Only reviewed async callbacks belong in this phase.
                    code = "TOOL_ASYNC_REQUIRED"
                else:
                    output = await asyncio.wait_for(tool.callback(**call.arguments), self.timeout_seconds)
                    if not isinstance(output, dict):
                        code = "TOOL_INVALID_RESULT"
                    elif len(json.dumps(output, ensure_ascii=False, default=str).encode("utf-8")) > self.max_output_bytes:
                        code = "TOOL_OUTPUT_TOO_LARGE"
                    elif output.get("success") is False:
                        code = "TOOL_REPORTED_FAILURE"
                    elif self.routing_enabled:
                        self.active_groups.add(tool.group)
        except asyncio.CancelledError:
            entry["status"] = "cancelled"
            raise
        except asyncio.TimeoutError:
            code = "TOOL_TIMEOUT"
        except PermissionError:
            code = "TOOL_ACCESS_DENIED"
        except Exception:
            code = "TOOL_FAILED"  # Never propagate a tool's raw exception.
        finally:
            if entry.get("status") == "cancelled":
                self._append_audit(entry, started)
        if code:
            output, failed = {"error_code": code, "error": "工具调用未完成"}, True
        else:
            output = self.redactor.view(json.loads(json.dumps(output, ensure_ascii=False, default=str))).value
        entry.update(status="failed" if failed else "succeeded", error_code=code,
                     output=self.redactor.view(output).value)
        self._append_audit(entry, started)
        return output, failed

    def _append_audit(self, entry, started):
        entry["duration_ms"] = int((time.monotonic() - started) * 1000)
        entry["previous_hash"] = self.audit[-1]["hash"] if self.audit else ""
        entry["hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True, default=str).encode()).hexdigest()
        self.audit.append(entry)
