"""Expose registered capabilities to models without trusting model authorization."""
import concurrent.futures
import inspect
import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("JARVIS.AgentTools")

_TYPES = {
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "list": "array",
    "dict": "object",
}

# Desktop/browser/terminal multi-step tools need longer timeouts.
# Standard tools keep 15 s; desktop computer-use tools get 90 s.
_DESKTOP_TOOL_NAMES = {
    "inspect_screen", "monitor_screen", "focus_window",
    "desktop_click", "desktop_type", "desktop_hotkey", "desktop_scroll",
    "browser_ui_action", "run_safe_terminal_task",
    "computer_execute", "computer_move_mouse", "computer_click",
    "computer_type", "computer_press_key", "computer_scroll",
    "browser_open", "computer_select_option",
}
_DESKTOP_TOOL_TIMEOUT = 90.0
_DEFAULT_TOOL_TIMEOUT = 30.0

# Tools that accept an on_progress callback for live step streaming
_PROGRESS_AWARE_TOOLS = {"browser_ui_action", "run_safe_terminal_task"}


def available_tools(
    role: str = "admin",
    query: Optional[str] = None,
    max_tools: Optional[int] = None,
    provider_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Return role-filtered tool schemas.
    When querying smaller local models (e.g. Ollama), tools can be relevance-ranked
    to prevent swamping the small model's context window.
    """
    from tools.registry import tool_registry
    from tools.identity.permission_manager import permission_manager

    candidates = []
    for entry in tool_registry.list_tools():
        if not permission_manager.check_tool_permission(entry["name"], user_role=role)[0]:
            continue
        candidates.append(entry)

    # Local models (e.g. Ollama) have limited context; avoid swamping with 90+ tool schemas
    is_local_provider = bool(provider_name and ("ollama" in provider_name.lower() or "local" in provider_name.lower()))
    effective_max = max_tools or (16 if (is_local_provider and query) else None)

    if effective_max and query and len(candidates) > effective_max:
        query_words = set(re.findall(r"\w+", query.lower()))
        def relevance_score(entry: Dict[str, Any]) -> float:
            name_words = set(re.findall(r"\w+", entry["name"].lower()))
            desc_words = set(re.findall(r"\w+", entry["description"].lower()))
            # Essential baseline tools receive baseline weighting
            baseline = 1.0 if entry["name"] in ("calculate", "get_system_status", "read_file", "search_files", "web_search", "run_command") else 0.0
            overlap = len(query_words & name_words) * 3.0 + len(query_words & desc_words) * 1.0
            return baseline + overlap

        candidates = sorted(candidates, key=relevance_score, reverse=True)[:effective_max]

    result = []
    for entry in candidates:
        definition = tool_registry.get_tool(entry["name"])
        signature = inspect.signature(definition["execute"])
        properties = {}
        for name, kind in entry["schema"].items():
            if name == "confirmed":
                continue
            kind = _TYPES.get(kind, kind)
            properties[name] = {} if kind == "any" else {"type": kind}
            if kind == "array":
                properties[name]["items"] = {}
        required = [
            name
            for name, param in signature.parameters.items()
            if name in properties and param.default is inspect.Parameter.empty
        ]
        result.append({
            "name": entry["name"],
            "description": entry["description"],
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        })
    return result


def execute_agent_tool(
    name: str,
    arguments: Any,
    advertised: Any,
    role: str,
    timeout: Optional[float] = None,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> str:
    """
    Fail closed: no legacy fallback, invented tools, or model-supplied approval.

    Desktop/browser/terminal tools get a generous 90 s timeout to handle
    multi-step GUI workflows (e.g. YouTube account switching) without
    interrupting the SSE stream.

    on_progress is forwarded to progress-aware tools so live step feedback
    ([Step 1/3] Capturing screen...) is emitted into the SSE stream instead
    of being silently dropped.
    """
    from tools.registry import tool_registry
    from tools.identity.permission_manager import permission_manager

    if not isinstance(name, str) or name not in advertised:
        return json.dumps({"error": "Tool is not available for this request"})
    if not isinstance(arguments, dict):
        return json.dumps({"error": "Tool arguments must be an object"})
    definition = tool_registry.get_tool(name)
    if not definition or set(arguments) - (set(definition["schema"]) - {"confirmed"}):
        return json.dumps({"error": "Unknown or authorization-related tool arguments"})
    allowed, reason = permission_manager.check_tool_permission(name, user_role=role)
    if not allowed:
        return json.dumps({"error": reason})

    # Pick an appropriate timeout based on tool category
    if timeout is None:
        timeout = _DESKTOP_TOOL_TIMEOUT if name in _DESKTOP_TOOL_NAMES else _DEFAULT_TOOL_TIMEOUT

    # Inject on_progress for tools that support it
    exec_kwargs: Dict[str, Any] = {"confirmed": False}
    if on_progress is not None and name in _PROGRESS_AWARE_TOOLS:
        exec_kwargs["on_progress"] = on_progress

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(tool_registry.execute_tool, name, arguments, **exec_kwargs)
            res = future.result(timeout=timeout)
        return json.dumps(res, default=str)
    except concurrent.futures.TimeoutError:
        logger.warning("Tool '%s' timed out after %.0fs", name, timeout)
        return json.dumps({"error": f"Tool '{name}' execution timed out after {timeout:.0f}s. "
                                    f"The action may have partially completed on the desktop. "
                                    f"Use inspect_screen to verify the current state."})
    except PermissionError as pe:
        return json.dumps({"error": f"Permission denied: {pe}"})
    except Exception as exc:
        logger.warning("Tool '%s' raised: %s", name, exc)
        return json.dumps({"error": "Tool execution failed; no fallback was attempted"})
