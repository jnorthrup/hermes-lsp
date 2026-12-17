"""``lsp`` plugin: a read-only code-intelligence tool backed by Hermes' own language servers.

The protocol work (position mapping, one request per operation, result rendering) lives in
``agent.lsp.navigation`` and runs through the same ``LSPService`` clients, trust gate and broken-set
as post-write diagnostics.  This module is the model-facing surface: one ``lsp`` tool whose
``operation`` picks the request, plus ``diagnostics`` for a file's current full diagnostic list.

Requires the default in-process plugin isolation (``plugins.isolation: in_process``): under host
isolation a plugin may only import the published plugin API, and ``agent.lsp`` is not part of it.
"""
from __future__ import annotations

import json
from typing import Any

from hermes_cli.config import load_config_readonly

OPERATIONS = (
    "go_to_definition", "find_references", "hover", "document_symbols", "workspace_symbols",
    "go_to_implementation", "incoming_calls", "outgoing_calls", "diagnostics",
)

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


def _handle_lsp(args: dict, **kwargs: Any) -> str:
    """Run one operation through the shared LSP service and return a JSON envelope."""
    try:
        from agent.lsp import get_service, navigation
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
    if operation == "diagnostics":
        if not service.enabled_for(file_path):
            return _envelope(False, error=(
                f"no language server is available for {file_path}: LSP is disabled, this language has no "
                "installed server, or the workspace is untrusted (run `hermes lsp status`)"))
        return _envelope(True, operation=operation,
                         result=navigation.format_diagnostics(file_path, service.get_diagnostics_sync(file_path, delta=False)))
    return json.dumps(service.navigate_sync(
        file_path, operation,
        line=_positive_int(args.get("line")),
        character=_positive_int(args.get("character")),
        query=str(args.get("query") or ""),
    ), ensure_ascii=False)


def register(ctx) -> None:
    ctx.register_tool(
        name="lsp", toolset="lsp", schema=SCHEMA, handler=_handle_lsp,
        check_fn=_lsp_enabled, description="Code intelligence via language servers",
        emoji="🧭",
    )
