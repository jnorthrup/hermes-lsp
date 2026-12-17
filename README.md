# hermes-lsp

Claude Code-style code intelligence for Hermes, as one read-only `lsp` tool backed by the language
servers Hermes already manages for post-write diagnostics.

| operation | what it returns |
|---|---|
| `go_to_definition` | where the symbol under `line:character` is defined |
| `find_references` | every use of it, declarations included |
| `hover` | its type, signature and docs |
| `document_symbols` | the file's symbols (hierarchical) |
| `workspace_symbols` | symbols matching `query` across the workspace |
| `go_to_implementation` | implementations of an interface/abstract method |
| `incoming_calls` / `outgoing_calls` | call hierarchy of the symbol |
| `diagnostics` | the file's current errors and warnings |

`line` and `character` are 1-based; `character` counts characters (Unicode code points), and the
tool converts to the UTF-16 units LSP uses on the wire.

## Install

```bash
hermes plugins install jnorthrup/hermes-lsp --enable
```

Then make sure a language server exists for the languages you ask about:

```bash
hermes lsp status
hermes lsp install pyright   # or ty, gopls, rust-analyzer, clangd, ...
```

The file must live in a git workspace (the same gate post-write diagnostics use), and the workspace
must be trusted (`lsp.trusted_workspaces`) unless the server is untrusted-safe. The plugin needs the
default in-process plugin isolation (`plugins.isolation: in_process`); under host isolation a plugin
may only use the published plugin API, and `agent.lsp` is not part of it.

## No core patch needed

The plugin carries its own navigation layer (`navigation.py`: position mapping, request params,
result rendering) and has two engines with the same contract:

- `LSPService.navigate_sync` when the running Hermes provides it;
- otherwise a fallback that drives the same LSP clients through their established internals
  (server lookup, client acquisition, the service's own event loop and wait budget), so it works on
  stock Hermes.

Every optional helper is probed, so a future core refactor degrades to an error envelope instead of
an ImportError.

## Examples

- "Where is `build_subprocess_env` defined? Use the lsp tool."
- "Find every reference to `LSPService.navigate_sync`."
- "What type is `self._clients`? Hover it with lsp."
- "List the symbols in gateway/run.py, then jump to the definition of the handler."

## Tests

The repo is self-contained (the mock language server ships in `tests/`); the interpreter needs
pytest and a Hermes installation on `PYTHONPATH`:

```bash
cd tests
PYTHONPATH=$HOME/.hermes/hermes-agent python -m pytest . -q
```

Run pytest from `tests/`: the plugin root is a Python package (`__init__.py`), and pytest imports a
rootdir's `__init__.py` as a bare package when the root itself is the rootdir.

## Notes

- Shares the LSP subsystem's clients, idle reaper, trust gate and broken-set with the post-write
  diagnostic check; a server that failed earlier is retried per `lsp.broken_retry_seconds` (or
  `hermes lsp restart`).
- `workspace/symbol` support varies by server; call hierarchy needs a server that implements it
  (rust-analyzer, clangd, gopls do).
- MIT licensed.
