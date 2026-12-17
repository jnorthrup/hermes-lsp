"""``lsp`` plugin: a read-only code-intelligence tool backed by Hermes' own language servers.

One ``lsp`` tool whose ``operation`` picks the request (definition, references, hover, document /
workspace symbols, implementation, call hierarchy) plus ``diagnostics`` for a file's current
diagnostic list.  Position mapping, params and rendering live in :mod:`navigation` here.

Two engines, same contract:

* ``LSPService.navigate_sync`` when the running Hermes provides it (core patch or a future release);
* otherwise a fallback that drives the same service clients through their stable internals, so the
  plugin works on stock Hermes without a core patch.

Requires the default in-process plugin isolation (``plugins.isolation: in_process``): under host
isolation a plugin may only import the published plugin API, and ``agent.lsp`` is not part of it.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

from hermes_cli.config import load_config_readonly

from . import navigation

OPERATIONS = (*navigation.ALL_OPERATIONS, "diagnostics")

# One request's own timeout: a warm server answers in milliseconds, a cold one may index first.
REQUEST_TIMEOUT = 10.0

SCHEMA = {
    "name": "lsp",
    "description": (
        "Code intelligence from a real language server for the file's language, read-only. "
        "go_to_definition jumps to where a symbol is defined, find_references lists every use, "
        "hover shows its type and docs, document_symbols lists a file's symbols, workspace_symbols "
        "searches symbols by name, go_to_implementation finds the implementations of an interface "
        "method, incoming_calls/outgoing_calls trace the call hierarchy, and diagnostics returns the "
        "file's current errors and warnings. Prefer it over text search when you need the exact "
        "definition, all references, or type information. Needs a language server for that language "
        "(see `hermes lsp status`)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": list(OPERATIONS),
                "description": "Which code-intelligence request to run.",
            },
            "file_path": {
                "type": "string",
                "description": "Path to the file (absolute, or relative to the session's working directory).",
            },
            "line": {
                "type": "integer",
                "description": "1-based line of the symbol (default 1). Ignored by workspace_symbols and diagnostics.",
            },
            "character": {
                "type": "integer",
                "description": "1-based column of the symbol, counted in characters (default 1). Ignored by workspace_symbols and diagnostics.",
            },
            "query": {
                "type": "string",
                "description": "workspace_symbols: the symbol name (or prefix) to search for.",
            },
        },
        "required": ["operation", "file_path"],
    },
}


def _lsp_enabled() -> bool:
    """Whether the LSP subsystem is on for this profile (a disabled one never spawns a server)."""
    try:
        lsp_cfg = (load_config_readonly() or {}).get("lsp")
    except Exception:
        return True  # unreadable config: leave the tool visible, the call reports the real error
    return not (isinstance(lsp_cfg, dict) and lsp_cfg.get("enabled") is False)


def _envelope(ok: bool, **fields: Any) -> str:
    return json.dumps({"ok": ok, **fields}, ensure_ascii=False)


def _positive_int(value: Any, default: int = 1) -> int:
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return default


def _unavailable(file_path: str) -> dict:
    return {"ok": False, "error": (
        f"no language server is available for {file_path}: LSP is disabled, this language has no "
        "installed server, or the workspace is untrusted (run `hermes lsp status`)")}


def _handle_lsp(args: dict, **kwargs: Any) -> str:
    """Run one operation through the shared LSP service and return a JSON envelope."""
    try:
        from agent.lsp import get_service
    except ImportError as exc:  # host isolation: agent.lsp is not published plugin API
        return _envelope(False, error=f"the lsp tool needs plugins.isolation: in_process ({exc})")
    file_path = str(args.get("file_path") or "")
    if not file_path:
        return _envelope(False, error="file_path is required")
    operation = str(args.get("operation") or "")
    if operation not in OPERATIONS:
        return _envelope(False, error=f"unknown operation {operation!r}; expected one of {', '.join(OPERATIONS)}")
    service = get_service()
    if service is None:
        return _envelope(False, error="LSP is disabled (lsp.enabled: false) or its config could not load")
    line = _positive_int(args.get("line"))
    character = _positive_int(args.get("character"))
    query = str(args.get("query") or "")
    if operation == "diagnostics":
        if not service.enabled_for(file_path):
            return _envelope(False, error=_unavailable(file_path)["error"])
        diags = service.get_diagnostics_sync(file_path, delta=False)
        return _envelope(True, operation=operation, result=navigation.format_diagnostics(file_path, diags))
    navigate = getattr(service, "navigate_sync", None)
    if navigate is not None:
        out = navigate(file_path, operation, line=line, character=character, query=query)
    else:
        out = _navigate_fallback(service, file_path, operation, line, character, query)
    return json.dumps(out, ensure_ascii=False)


# ---- fallback engine: stock Hermes, no LSPService.navigate_sync -------------------------------


def _navigate_fallback(service, file_path: str, operation: str, line: int, character: int, query: str) -> dict:
    """Drive the service's clients directly on a Hermes without ``navigate_sync``.

    Uses only internals the diagnostics path already relies on (server lookup, client acquisition,
    the service's own event loop and wait budget); every optional helper is probed, so a core
    refactor degrades to an error envelope instead of an ImportError.
    """
    srv = service._server_for(file_path)
    if srv is None or not service.enabled_for(file_path):
        return _unavailable(file_path)
    try:
        budget = service._wait_budget(file_path)
        outer = budget + REQUEST_TIMEOUT
        return service._loop.run(
            _navigate_async(service, file_path, operation, line, character, query, srv, budget), timeout=outer)
    except Exception as exc:  # never raise into the model's tool call
        return {"ok": False, "error": f"LSP {operation} failed: {type(exc).__name__}: {exc}"}


async def _navigate_async(service, file_path: str, operation: str, line: int, character: int,
                          query: str, srv, budget: float) -> dict:
    from agent.lsp.client import file_uri
    from agent.lsp.servers import language_id_for

    client, srv = await service._client_for(file_path, srv)
    if client is None:
        return {"ok": False, "error": "no language server could be started for this file"}
    await client.open_file(file_path, language_id=language_id_for(file_path, srv))
    text = _document_text(client, file_path) or ""
    params = navigation.build_params(
        operation, uri=file_uri(file_path), text=text, line=line, character=character, query=query)
    timeout = max(REQUEST_TIMEOUT, budget)
    result = await _request(client, navigation.request_for(operation), params, timeout)
    if operation in navigation.CALL_HIERARCHY_OPERATIONS:
        result = await _call_hierarchy(client, operation, result, timeout)
    touch = getattr(service, "_touch", None)
    if touch is not None:
        touch(client)
    return {"ok": True, "operation": operation, "result": navigation.format_result(operation, result, text=text)}


async def _call_hierarchy(client, operation: str, items: Any, timeout: float) -> list:
    items = items if isinstance(items, list) else []
    if not items:
        return []
    method = "callHierarchy/incomingCalls" if operation == "incoming_calls" else "callHierarchy/outgoingCalls"
    result = await _request(client, method, {"item": items[0]}, timeout)
    return result if isinstance(result, list) else []


async def _request(client, method: str, params: Any, timeout: float) -> Any:
    """One request on a client: the public seam when present, else its documented internal."""
    request = getattr(client, "request", None)
    if request is not None:
        return await request(method, params, timeout=timeout)
    return await client._send_request_with_retry(method, params, timeout=timeout)


def _document_text(client, file_path: str) -> Optional[str]:
    """The text the client synced for the file (falls back to its per-document state)."""
    reader = getattr(client, "document_text", None)
    if reader is not None:
        return reader(file_path)
    docs = getattr(client, "_docs", None) or {}
    doc = docs.get(os.path.abspath(file_path))
    return getattr(doc, "text", None) if doc is not None else None


def register(ctx) -> None:
    ctx.register_tool(
        name="lsp", toolset="lsp", schema=SCHEMA, handler=_handle_lsp,
        check_fn=_lsp_enabled, description="Code intelligence via language servers",
        emoji="🧭",
    )
