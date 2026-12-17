"""Read-only navigation over the LSP clients: the request each operation sends and how its answer reads.

The ``lsp`` tool of this plugin calls into it (via ``LSPService.navigate_sync`` on a Hermes that
provides it, or the plugin's fallback engine).  Positions cross that boundary as 1-based
``(line, character)`` counted in Unicode code points and are converted here to the UTF-16 code units
LSP speaks; result ranges are converted back for display.  Nothing here spawns a server or keeps
state: it builds one request's params and renders its result.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Optional

from agent.lsp.client import uri_to_path

MAX_RENDERED_ITEMS = 100
MAX_LINE_CHARS = 160

#: operation -> the single JSON-RPC method it sends.
OPERATIONS = {
    "go_to_definition": "textDocument/definition",
    "find_references": "textDocument/references",
    "hover": "textDocument/hover",
    "document_symbols": "textDocument/documentSymbol",
    "workspace_symbols": "workspace/symbol",
    "go_to_implementation": "textDocument/implementation",
}
#: Operations that first resolve the symbol (``textDocument/prepareCallHierarchy``) and then ask for
#: its callers or callees.  The service runs the two requests; ``request_for`` names the first one.
CALL_HIERARCHY_OPERATIONS = ("incoming_calls", "outgoing_calls")
ALL_OPERATIONS = (*OPERATIONS, *CALL_HIERARCHY_OPERATIONS)

SYMBOL_KINDS = {
    1: "file", 2: "module", 3: "namespace", 4: "package", 5: "class", 6: "method", 7: "property",
    8: "field", 9: "constructor", 10: "enum", 11: "interface", 12: "function", 13: "variable",
    14: "constant", 15: "string", 16: "number", 17: "boolean", 18: "array", 19: "object", 20: "key",
    21: "null", 22: "enum member", 23: "struct", 24: "event", 25: "operator", 26: "type parameter",
}


def request_for(operation: str) -> str:
    """The JSON-RPC method for ``operation`` (for a call-hierarchy operation, the resolving request)."""
    if operation in CALL_HIERARCHY_OPERATIONS:
        return "textDocument/prepareCallHierarchy"
    return OPERATIONS[operation]


def position_at(text: str, line: int, character: int) -> dict[str, int]:
    """LSP ``Position`` for a 1-based ``(line, character)`` in ``text``.

    ``character`` counts Unicode code points (what a model reading the file sees); LSP counts UTF-16
    code units, so astral characters (an emoji) are two units there.  Both values are clamped to the
    file so a slightly-off request still lands inside the document.
    """
    lines = text.splitlines()
    index = min(max(int(line), 1), max(len(lines), 1)) - 1
    content = lines[index] if index < len(lines) else ""
    prefix = content[: max(int(character) - 1, 0)]
    return {"line": index, "character": len(prefix.encode("utf-16-le")) // 2}


def display_position(text: str, position: Optional[dict[str, Any]]) -> tuple[int, int]:
    """1-based ``(line, column)`` in code points for an LSP position (UTF-16 units) in ``text``."""
    position = position or {}
    lines = text.splitlines()
    line = int(position.get("line", 0) or 0)
    units = int(position.get("character", 0) or 0)
    content = lines[line] if 0 <= line < len(lines) else ""
    column, taken = 1, 0
    for ch in content:
        if taken >= units:
            break
        taken += len(ch.encode("utf-16-le")) // 2
        column += 1
    return line + 1, column


def build_params(
    operation: str, *, uri: str, text: str, line: int = 1, character: int = 1, query: str = "",
) -> dict[str, Any]:
    """The params for ``request_for(operation)``: a position for symbol lookups, a query for workspace search."""
    if operation == "workspace_symbols":
        return {"query": query or ""}
    params: dict[str, Any] = {
        "textDocument": {"uri": uri},
        "position": position_at(text, line, character),
    }
    if operation == "find_references":
        params["context"] = {"includeDeclaration": True}
    return params


def read_text(path: str) -> Optional[str]:
    """A file's text for display (``None`` when it is gone or unreadable)."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def format_result(
    operation: str, result: Any, *, text: str = "", read_text: Callable[[str], Optional[str]] = read_text,
) -> str:
    """Render one operation's LSP result as compact text (``text`` = the request file's content)."""
    if operation in {"go_to_definition", "find_references", "go_to_implementation"}:
        return _format_locations(result, read_text, empty=f"No {operation.replace('_', ' ')} result.")
    if operation == "hover":
        return _format_hover(result)
    if operation == "document_symbols":
        return _format_document_symbols(result, text)
    if operation == "workspace_symbols":
        return _format_workspace_symbols(result, read_text)
    if operation in CALL_HIERARCHY_OPERATIONS:
        return _format_call_hierarchy(operation, result, read_text)
    return _clip_json(result)


# ---- locations -------------------------------------------------------------------------------


def _location_entries(result: Any) -> list[tuple[str, dict]]:
    """``(path, range)`` for every Location / LocationLink in *result* (a bare one, or a list)."""
    if isinstance(result, dict):
        result = [result]
    if not isinstance(result, list):
        return []
    entries: list[tuple[str, dict]] = []
    for item in result:
        if not isinstance(item, dict):
            continue
        if "targetUri" in item:  # LocationLink
            uri = item.get("targetUri") or ""
            rng = item.get("targetSelectionRange") or item.get("targetRange") or {}
        else:  # Location
            uri = item.get("uri") or ""
            rng = item.get("range") or {}
        entries.append((uri_to_path(uri), rng if isinstance(rng, dict) else {}))
    return entries


def _location_line(path: str, rng: dict, read_text: Callable[[str], Optional[str]]) -> str:
    """``path:line:col  <source line>`` for one location."""
    text = read_text(path) or ""
    line, column = display_position(text, rng.get("start"))
    lines = text.splitlines()
    snippet = lines[line - 1].strip()[:MAX_LINE_CHARS] if 0 < line <= len(lines) else ""
    return f"{path}:{line}:{column}" + (f"  {snippet}" if snippet else "")


def _format_locations(result: Any, read_text: Callable[[str], Optional[str]], *, empty: str) -> str:
    entries = _location_entries(result)
    if not entries:
        return empty
    lines = [_location_line(path, rng, read_text) for path, rng in entries[:MAX_RENDERED_ITEMS]]
    if len(entries) > MAX_RENDERED_ITEMS:
        lines.append(f"… (+{len(entries) - MAX_RENDERED_ITEMS} more)")
    return "\n".join(lines)


# ---- hover / symbols -------------------------------------------------------------------------


def _hover_value(contents: Any) -> str:
    if contents is None:
        return ""
    if isinstance(contents, str):
        return contents
    if isinstance(contents, dict):
        if "value" in contents:
            return str(contents["value"])
        return _clip_json(contents)
    if isinstance(contents, list):
        return "\n\n".join(part for part in (_hover_value(c) for c in contents) if part)
    return str(contents)


def _format_hover(result: Any) -> str:
    value = _hover_value((result or {}).get("contents") if isinstance(result, dict) else result).strip()
    return value or "No hover information."


def _format_document_symbols(result: Any, text: str) -> str:
    lines = _symbol_lines(result, text, depth=0)
    if not lines:
        return "No symbols in this file."
    if len(lines) > MAX_RENDERED_ITEMS:
        lines = lines[:MAX_RENDERED_ITEMS] + [f"… (+{len(lines) - MAX_RENDERED_ITEMS} more)"]
    return "\n".join(lines)


def _symbol_lines(symbols: Any, text: str, *, depth: int) -> list[str]:
    out: list[str] = []
    for symbol in symbols or []:
        if not isinstance(symbol, dict):
            continue
        rng = symbol.get("selectionRange") or symbol.get("range") or {}
        line, column = display_position(text, rng.get("start") if isinstance(rng, dict) else None)
        kind = SYMBOL_KINDS.get(symbol.get("kind"), "symbol")
        out.append(f"{'  ' * depth}{line}:{column}  {kind} {symbol.get('name', '?')}")
        out.extend(_symbol_lines(symbol.get("children") or [], text, depth=depth + 1))
    return out


def _format_workspace_symbols(result: Any, read_text: Callable[[str], Optional[str]]) -> str:
    items = [s for s in result or [] if isinstance(s, dict)]
    if not items:
        return "No workspace symbols."
    lines: list[str] = []
    for symbol in items[:MAX_RENDERED_ITEMS]:
        location = symbol.get("location") or {}
        path = uri_to_path(location.get("uri") or "")
        rng = location.get("range") or {}
        lines.append(f"{symbol.get('name', '?')}  {_location_line(path, rng if isinstance(rng, dict) else {}, read_text)}")
    if len(items) > MAX_RENDERED_ITEMS:
        lines.append(f"… (+{len(items) - MAX_RENDERED_ITEMS} more)")
    return "\n".join(lines)


# ---- call hierarchy --------------------------------------------------------------------------


def _format_call_hierarchy(operation: str, result: Any, read_text: Callable[[str], Optional[str]]) -> str:
    calls = [c for c in result or [] if isinstance(c, dict)]
    direction = "incoming" if operation == "incoming_calls" else "outgoing"
    if not calls:
        return f"No {direction} calls."
    lines: list[str] = []
    for call in calls[:MAX_RENDERED_ITEMS]:
        item = call.get("from") if operation == "incoming_calls" else call.get("to")
        item = item if isinstance(item, dict) else {}
        path = uri_to_path(item.get("uri") or "")
        rng = item.get("selectionRange") or item.get("range") or {}
        detail = f" ({item['detail']})" if item.get("detail") else ""
        lines.append(f"{_location_line(path, rng if isinstance(rng, dict) else {}, read_text)}  {item.get('name', '?')}{detail}")
    if len(calls) > MAX_RENDERED_ITEMS:
        lines.append(f"… (+{len(calls) - MAX_RENDERED_ITEMS} more)")
    return "\n".join(lines)


# ---- diagnostics -----------------------------------------------------------------------------


def format_diagnostics(path: str, diagnostics: Any) -> str:
    """Render a file's current diagnostics (the same entries the post-write check reports)."""
    items = [d for d in diagnostics or [] if isinstance(d, dict)]
    if not items:
        return f"{path}: no diagnostics."
    lines = [f"{path}: {len(items)} diagnostic{'s' if len(items) != 1 else ''}"]
    for diag in items[:MAX_RENDERED_ITEMS]:
        start = (diag.get("range") or {}).get("start") or {}
        severity = {1: "ERROR", 2: "WARNING", 3: "INFO", 4: "HINT"}.get(diag.get("severity"), "DIAG")
        code = f" [{diag['code']}]" if diag.get("code") not in (None, "") else ""
        source = f" ({diag['source']})" if diag.get("source") else ""
        message = str(diag.get("message", "")).replace("\n", " ")[:MAX_LINE_CHARS]
        lines.append(f"  {severity} {int(start.get('line', 0)) + 1}:{int(start.get('character', 0)) + 1}  {message}{code}{source}")
    if len(items) > MAX_RENDERED_ITEMS:
        lines.append(f"  … (+{len(items) - MAX_RENDERED_ITEMS} more)")
    return "\n".join(lines)


def _clip_json(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_LINE_CHARS * 4 else text[: MAX_LINE_CHARS * 4] + "…"


__all__ = [
    "ALL_OPERATIONS",
    "CALL_HIERARCHY_OPERATIONS",
    "OPERATIONS",
    "build_params",
    "display_position",
    "format_diagnostics",
    "format_result",
    "position_at",
    "read_text",
    "request_for",
]
