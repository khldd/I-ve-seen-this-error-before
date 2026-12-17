# Connecting MCP clients to steb

The steb MCP server speaks MCP over **stdio**. Start command (from anywhere):

```bash
uv run --directory /path/to/I-ve-seen-this-error-before steb-mcp
```

It loads the embedding and reranker models before it starts serving (first start downloads them;
later starts take ~10–25 s on a laptop CPU). It uses the same `STEB_HOME` / `.env` settings as
the CLI. Set `STEB_HOME` in the client's `env` block to point at a specific memory.

## Tools

| Tool | What it does |
|---|---|
| `search_past_errors(error_text, k, project, language, library, status, packages, mode)` | Your own past errors, ranked, with fixes (commit, diff excerpt, note, URL) and citations |
| `search_knowledge_base(error_text, k, language, library, packages, mode)` | Stack Overflow / GitHub issue solutions |
| `get_fix(record_id)` | One record with all fixes, diffs and occurrences |
| `record_error(error_text, command, cwd, project, exit_code)` | Remember an error (deduplicated) |
| `link_fix(record_id, commit, note, url, cwd)` | Attach a fix, mark resolved |
| `list_recent_errors(limit, status, project)` | Recent records |
| `ask_steb(error_text, packages)` | The LangGraph agent: cited answer or abstention |

## Claude Code

```bash
claude mcp add steb -- uv run --directory /path/to/I-ve-seen-this-error-before steb-mcp
```

Or a project-scoped `.mcp.json`:

```json
{
  "mcpServers": {
    "steb": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/I-ve-seen-this-error-before", "steb-mcp"]
    }
  }
}
```

The server's instructions tell the agent to call `search_past_errors` with the full error output
before trying to fix a failing command.

**Start-up timeout.** The server loads PyTorch and two models *before* it answers the MCP
handshake (~20 s on a laptop CPU, more on a cold start). Claude Code gives up after 30 s by
default and reports `connection timed out`. Start Claude Code with a longer timeout:

```powershell
$env:MCP_TIMEOUT = "120000"; claude
```

(bash: `MCP_TIMEOUT=120000 claude`). Loading the models in a background thread after the
handshake would avoid this, but on Windows it deadlocks (see `docs/decisions.md`).

## Claude Desktop

Add the same `steb` entry under `mcpServers` in `claude_desktop_config.json`
(Windows: `%APPDATA%\Claude\claude_desktop_config.json`, macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`), then restart the app.

## VS Code

In `.vscode/mcp.json`:

```json
{
  "servers": {
    "steb": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--directory", "/path/to/I-ve-seen-this-error-before", "steb-mcp"]
    }
  }
}
```

## Demo client

```bash
uv run python -m steb.mcp_client          # fresh temporary memory
uv run python -m steb.mcp_client --home ~/.steb
```

It records a real failing script, links a fix, then searches a *variant* of the error (different
path, line numbers, stdlib location) and asks the agent. The variant is an exact fingerprint
match and the answer cites `record #1` with the fix note.

## Troubleshooting

- **The server hangs on Windows on the first search.** Fixed in `server.warm_up()`: native
  libraries are now imported before stdin is read. If you add a tool that imports a new heavy
  library lazily, import it in `warm_up()` as well.
- **Nothing on stdout but MCP messages.** Logs and model-loading output go to stderr; never
  `print()` in tool code.
