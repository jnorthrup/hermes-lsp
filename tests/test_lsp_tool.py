"""End-to-end tests for the ``lsp`` tool: handler → LSPService → the bundled mock language server.

No mocks of the LSP layer: a temporary HERMES_HOME configures the service to spawn
``tests/_mock_lsp_server.py`` (script ``navigation``) as a custom server, the tool runs a real
request over stdio, and the assertions read the rendered answer.

The repo is self-contained: the mock server ships here. The only outside need is a Hermes
installation (``agent.lsp``) on the interpreter, and pytest:

    PYTHONPATH=<hermes checkout> python -m pytest tests/ -q
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
MOCK_SERVER = Path(__file__).resolve().parent / "_mock_lsp_server.py"
PACKAGE = "hermes_lsp_plugin"


@pytest.fixture
def plugin():
    spec = importlib.util.spec_from_file_location(
        PACKAGE, PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(f"{PACKAGE}.navigation", None)
        sys.modules.pop(PACKAGE, None)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "pyproject.toml").write_text("")
    monkeypatch.chdir(repo)
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    (home / "config.yaml").write_text(json.dumps({"lsp": {
        "enabled": True, "install_strategy": "manual", "wait_timeout": 1.0,
        "trusted_workspaces": [str(repo)],
        # A custom server: the mock speaks LSP over stdio and claims .py ahead of the built-ins.
        "servers": {"hermes-e2e-lsp": {
            "command": [sys.executable, str(MOCK_SERVER)],
            "extensions": [".py"],
            "language_id": "python",
            "env": {"MOCK_LSP_SCRIPT": "navigation"},
        }},
    }}))
    yield repo
    from agent.lsp import shutdown_service
    shutdown_service()


def _call(plugin, **args) -> dict:
    return json.loads(plugin._handle_lsp(args))


def test_definition_end_to_end(plugin, repo):
    f = repo / "x.py"
    f.write_text("x = 1\n😀 def foo():\n    pass\n")
    out = _call(plugin, operation="go_to_definition", file_path=str(f), line=2, character=5)
    assert out["ok"], out
    assert f"{f}:2:5" in out["result"]


def test_workspace_symbols_end_to_end(plugin, repo):
    f = repo / "x.py"
    f.write_text("x = 1\n")
    out = _call(plugin, operation="workspace_symbols", file_path=str(f), query="Foo")
    assert out["ok"], out
    assert "FooResult" in out["result"]


def test_diagnostics_end_to_end(plugin, repo):
    f = repo / "x.py"
    f.write_text("x = 1\n")
    out = _call(plugin, operation="diagnostics", file_path=str(f))
    assert out["ok"], out
    assert "no diagnostics" in out["result"]


def test_unknown_operation_is_refused(plugin, repo):
    out = _call(plugin, operation="rename", file_path=str(repo / "x.py"))
    assert out["ok"] is False
    assert "unknown operation" in out["error"]


def test_missing_file_path_is_refused(plugin):
    out = _call(plugin, operation="hover")
    assert out["ok"] is False
    assert "file_path is required" in out["error"]


def test_fallback_engine_without_core_navigation(plugin, repo, monkeypatch):
    """Stock Hermes: no LSPService.navigate_sync, no LSPClient.request/document_text."""
    from agent.lsp.client import LSPClient
    from agent.lsp.manager import LSPService

    monkeypatch.delattr(LSPService, "navigate_sync", raising=False)
    monkeypatch.delattr(LSPClient, "request", raising=False)
    monkeypatch.delattr(LSPClient, "document_text", raising=False)

    f = repo / "x.py"
    f.write_text("x = 1\n😀 def foo():\n    pass\n")
    out = _call(plugin, operation="go_to_definition", file_path=str(f), line=2, character=5)
    assert out["ok"], out
    assert f"{f}:2:5" in out["result"]


def test_fallback_call_hierarchy(plugin, repo, monkeypatch):
    from agent.lsp.client import LSPClient
    from agent.lsp.manager import LSPService

    monkeypatch.delattr(LSPService, "navigate_sync", raising=False)
    monkeypatch.delattr(LSPClient, "request", raising=False)
    monkeypatch.delattr(LSPClient, "document_text", raising=False)
    f = repo / "x.py"
    f.write_text("def target():\n    pass\n\ndef caller():\n    target()\n")
    out = _call(plugin, operation="incoming_calls", file_path=str(f), line=1, character=5)
    assert out["ok"], out
    assert "callerA" in out["result"]
