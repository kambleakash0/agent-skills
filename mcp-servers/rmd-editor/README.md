# RMD Editor MCP Server

An MCP server that lets coding agents edit and run R Markdown (`.Rmd`) documents chunk by chunk, instead of treating them as flat text. Its 24 tools add, edit, move, split and merge cells, read and set chunk options and YAML frontmatter, and run chunks on a real Jupyter kernel (R through IRkernel).

## Why

- **Chunks are the unit of work.** Agents edit one chunk or prose cell, and every save is read back, so an edit that would break chunk fences or the YAML header is refused.
- **Options are data.** Chunk labels and options are read and written where knitr reads them: the header and the `#|` lines.
- **Frontmatter is structured.** Get, set and remove YAML keys without touching the rest of the header.
- **Running code is part of editing.** Run a chunk or the whole document and get the output back inline. Outputs are never written to the file, since `rmarkdown::render()` regenerates them.

## Tools

| Group | Tools |
| :--- | :--- |
| Create | `create_rmd` |
| Read and search | `list_cells`, `get_cell`, `find_in_rmd` |
| Edit cells | `add_cell`, `replace_cell_source`, `prepend_to_cell`, `append_to_cell`, `delete_cell`, `move_cell`, `split_cell`, `merge_cells` |
| Chunk options | `get_chunk_options`, `set_chunk_option`, `remove_chunk_option` |
| Frontmatter | `get_frontmatter`, `set_frontmatter_key`, `remove_frontmatter_key` |
| Run | `execute_cell`, `execute_all_cells`, `interrupt_kernel`, `restart_kernel`, `get_kernel_state`, `shutdown_kernel` |

Every tool takes an absolute `file_path`. [REFERENCE.md](./REFERENCE.md) has each tool's parameters and behavior.

## Quick start

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9.17 or newer (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. Clone this repository and note the absolute path of the folder that holds this server's `pyproject.toml`.
3. Add the server to your agent:

   ```bash
   claude mcp add rmd-editor --scope user -- uv --directory /absolute/path/to/rmd-editor run rmd-editor-mcp
   codex mcp add rmd-editor -- uv --directory /absolute/path/to/rmd-editor run rmd-editor-mcp
   ```

   For clients configured with JSON (Claude Desktop, Cursor, Windsurf, Gemini CLI's `settings.json`):

   ```json
   {
     "mcpServers": {
       "rmd-editor": {
         "command": "/absolute/path/to/uv",
         "args": ["--directory", "/absolute/path/to/rmd-editor", "run", "rmd-editor-mcp"]
       }
     }
   }
   ```

   > [!IMPORTANT]
   > Use the absolute path to `uv` (`which uv`). GUI clients don't inherit your shell's `PATH`.

The first start installs the dependencies, which takes a few seconds. For Antigravity, a setup without uv and other config file locations, see [Installation details](./REFERENCE.md#installation-details).

## Tell your agent to use it

Agents reach for their built-in file tools unless told otherwise. [`RMD-EDITOR.md`](./RMD-EDITOR.md) is a short prompt that tells them when and how to use each tool. For Claude Code:

```bash
cp /absolute/path/to/rmd-editor/RMD-EDITOR.md ~/.claude/
echo '@RMD-EDITOR.md' >> ~/.claude/CLAUDE.md
```

For other agents, paste its contents into their instruction file (`AGENTS.md`, `.cursor/rules/`, `.github/copilot-instructions.md`). Copy it again after updating the server.

## Running chunks

- Running chunks needs a Jupyter kernel for the chunk's language. For R, install IRkernel: in R, run `install.packages("IRkernel"); IRkernel::installspec()`.
- The first chunk run in a document starts its kernel and picks it by that chunk's language (`r` uses IRkernel). The kernel is kept until `shutdown_kernel`, so variables persist across calls. Later chunks run in it whatever their language.
- The kernel runs in the document's folder, so relative paths in chunks resolve there.
- Python and Julia chunks need their own kernels: `ipykernel` installed in the Python you want, then `python -m ipykernel install --user`, or IJulia in Julia.

## Development

```bash
cd /absolute/path/to/rmd-editor
uv run --locked python tests/run_all_tests.py
```

The server logs to stderr. To try tools by hand, use the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector). Troubleshooting notes are in [REFERENCE.md](./REFERENCE.md#troubleshooting).
