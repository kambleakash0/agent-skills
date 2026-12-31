# AST Code Editor MCP Server

An MCP server that lets coding agents edit code and config files by symbol name, using [tree-sitter](https://tree-sitter.github.io/) syntax trees, instead of search-and-replace or whole-file rewrites. Its 28 tools read, add, replace and delete functions, classes, parameters, imports, comments and config keys in 8 programming languages plus JSON, YAML and TOML.

## Why

- **Name the target, not the text.** An agent says `LRUCache.get` and supplies new code, so an edit can't fail on whitespace drift or a stale copy of the file.
- **Edits are checked.** Every edit is re-parsed first: one that would add a syntax error is refused and the file is left unchanged.
- **Fewer tokens.** Edits and targeted reads send only what changed or what was asked for. Geometric AGI's [benchmark](https://geometricagi.github.io/2026/04/02/ast-edits.html) found AST edits used 18x fewer output tokens than whole-file rewrites, and we estimate 40-60% fewer tokens per session overall.
- **Layout is kept.** New code is indented, spaced and sorted like its surroundings, and line endings, tabs and BOMs are preserved.

Inspired by the research of [Jack Foxabbott](https://www.linkedin.com/in/foxabbott/) and [Geometric AGI](https://geometricagi.github.io/).

## Supported languages

| Language | Extensions | Notes |
| :--- | :--- | :--- |
| Python | `.py` | Docstrings; module-level dict and list literals |
| JavaScript | `.js`, `.jsx`, `.mjs`, `.cjs` | Object and array literals, `export default`, `module.exports` |
| TypeScript | `.ts`, `.tsx`, `.mts`, `.cts` | Interfaces, enums, type aliases, namespaces |
| C | `.c`, `.h` | `.h` is parsed as C |
| C++ | `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hxx`, `.hh` | Templates, overloads, namespaces |
| Ruby | `.rb` | |
| Go | `.go` | |
| Java | `.java` | |
| JSON, YAML, TOML | `.json`, `.yaml`, `.yml`, `.toml` | Config keys; comments in YAML and TOML |

## Tools

| Group | Tools |
| :--- | :--- |
| Read and search | `list_symbols`, `read_symbol`, `read_imports`, `find_references` |
| Replace code | `replace_function`, `replace_function_body`, `replace_signature`, `replace_in_body`, `replace_docstring` |
| Add code | `add_top_level`, `add_method`, `add_field`, `insert_sibling`, `insert_in_body` |
| Delete code | `delete_symbol`, `delete_in_body` |
| Parameters | `add_parameter`, `remove_parameter` |
| Imports | `add_import`, `add_import_name`, `remove_import`, `remove_import_name` |
| Comments | `edit_leading_comment` |
| Config and literals | `add_key`, `replace_value`, `delete_key`, `append_to_array`, `remove_from_array` |

Every tool takes an absolute `file_path`. [REFERENCE.md](./REFERENCE.md) has each tool's parameters, how targets are named and per-language notes.

## Quick start

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9.17 or newer (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. Clone this repository and note the absolute path of the folder that holds this server's `pyproject.toml`.
3. Add the server to your agent:

   ```bash
   claude mcp add ast-editor --scope user -- uv --directory /absolute/path/to/ast-editor run ast-editor-mcp
   codex mcp add ast-editor -- uv --directory /absolute/path/to/ast-editor run ast-editor-mcp
   ```

   For clients configured with JSON (Claude Desktop, Cursor, Windsurf, Gemini CLI's `settings.json`):

   ```json
   {
     "mcpServers": {
       "ast-editor": {
         "command": "/absolute/path/to/uv",
         "args": ["--directory", "/absolute/path/to/ast-editor", "run", "ast-editor-mcp"]
       }
     }
   }
   ```

   > [!IMPORTANT]
   > Use the absolute path to `uv` (`which uv`). GUI clients don't inherit your shell's `PATH`.

The first start installs the dependencies, which takes a few seconds. For Antigravity, a setup without uv and other config file locations, see [Installation details](./REFERENCE.md#installation-details).

## Tell your agent to use it

Agents reach for their built-in edit tools unless told otherwise. [`AST-EDITOR.md`](./AST-EDITOR.md) is a short prompt that tells them when and how to use each tool. For Claude Code:

```bash
cp /absolute/path/to/ast-editor/AST-EDITOR.md ~/.claude/
echo '@AST-EDITOR.md' >> ~/.claude/CLAUDE.md
```

For other agents, paste its contents into their instruction file (`AGENTS.md`, `.cursor/rules/`, `.github/copilot-instructions.md`). Copy it again after updating the server.

## Development

```bash
cd /absolute/path/to/ast-editor
uv run --locked python tests/run_all_tests.py
```

The server logs to stderr. To try tools by hand, use the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector). Troubleshooting notes are in [REFERENCE.md](./REFERENCE.md#troubleshooting).
