"""End-to-end tests for the ``lsp`` tool: handler → LSPService → a mock language server.

No mocks of the LSP layer: a temporary HERMES_HOME configures the service to spawn
``tests/agent/lsp/_mock_lsp_server.py`` (script ``navigation``) as pyright, the tool runs a real
request over stdio, and the assertions read the rendered answer.

Run from a Hermes checkout (needs the repo on sys.path for the mock server and agent.lsp):

    scripts/run_tests.sh ../../hermes-plugins/lsp/tests/test_lsp_tool.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent


def _mock_server() -> Path:
    """The checkout's mock language server (HERMES_CHECKOUT, or any sys.path entry holding it)."""
    roots = [Path(os.environ.get("HERMES_CHECKOUT", ""))] + [Path(p) for p in sys.path if p]
    for root in roots:
        candidate = root / "tests/agent/lsp/_mock_lsp_server.py"
        if candidate.is_file():
            return candidate
    pytest.skip("needs a Hermes checkout on sys.path (tests/agent/lsp/_mock_lsp_server.py)")


@pytest.fixture
def plugin():
    spec = importlib.util.spec_from_file_location("lsp_plugin", PLUGIN_DIR / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
            "command": [sys.executable, str(_mock_server())],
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
