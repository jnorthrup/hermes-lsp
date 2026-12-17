# lsp

Claude Code-style code intelligence for Hermes, as one read-only `lsp` tool backed by the
language servers Hermes already manages for post-write diagnostics.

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

`line` and `character` are 1-based; `character` counts characters (Unicode code points), and
the tool converts to the UTF-16 units LSP uses on the wire.

## Requirements

- `lsp.enabled: true` (the default) and a language server for the file's language:
  `hermes lsp status` shows what is installed, `hermes lsp install <id>` installs one.
- The file must live in a git workspace (the same gate post-write diagnostics use), and the
  workspace must be trusted (`lsp.trusted_workspaces`) unless the server is untrusted-safe.
- `plugins.isolation: in_process` (the default). Under host isolation a plugin may only use
  the published plugin API, and `agent.lsp` is not part of it; the tool then answers with an
  error explaining this instead of registering a broken capability.

## Examples

- "Where is `build_subprocess_env` defined? Use the lsp tool."
- "Find every reference to `LSPService.navigate_sync`."
- "What type is `self._clients`? Hover it with lsp."
- "List the symbols in gateway/run.py, then jump to the definition of the handler."

## Notes

- Shares the LSP subsystem's clients, idle reaper, trust gate and broken-set with the
  post-write diagnostic check; a server that failed earlier is retried per
  `lsp.broken_retry_seconds` (or `hermes lsp restart`).
- `workspace/symbol` support varies by server; call hierarchy needs a server that
  implements it (rust-analyzer, clangd, gopls do).
