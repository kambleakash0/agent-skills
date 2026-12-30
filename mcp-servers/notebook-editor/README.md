# Notebook Editor MCP Server

An MCP server that lets coding agents edit and run Jupyter notebooks (`.ipynb`) cell by cell, instead of rewriting notebook JSON. Its 23 tools add, edit, move, split and merge cells, manage outputs and metadata, and execute code on a real Jupyter kernel (Python built in; R, Julia or any other installed kernel).

## Why

- **Cells are the unit of work.** Agents edit one cell, not a JSON blob, so the notebook stays valid and diffs stay small.
- **Outputs are managed data.** Read, clear and reset outputs and execution counts with dedicated tools.
- **Running code is part of editing.** Execute a cell or the whole notebook and get its outputs back, saved in the file.
- **Built on the standard libraries:** [`nbformat`](https://nbformat.readthedocs.io/) for notebook I/O and [`jupyter_client`](https://jupyter-client.readthedocs.io/) for kernels.

## Tools

| Group | Tools |
| :--- | :--- |
| Create | `create_notebook` |
| Read and search | `list_cells`, `get_cell`, `find_in_notebook`, `list_notebook_symbols` (Python only) |
| Edit cells | `add_cell`, `replace_cell_source`, `prepend_to_cell`, `append_to_cell`, `delete_cell`, `move_cell`, `split_cell`, `merge_cells` |
| Outputs and metadata | `get_outputs`, `clear_outputs`, `clear_execution_counts`, `set_cell_metadata` |
| Run | `execute_cell`, `execute_all_cells`, `interrupt_kernel`, `restart_kernel`, `get_kernel_state`, `shutdown_kernel` |

Every tool takes an absolute `file_path`. [REFERENCE.md](./REFERENCE.md) has each tool's parameters and behavior.

## Quick start

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9.17 or newer (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. Clone this repository and note the absolute path of the folder that holds this server's `pyproject.toml`.
3. Add the server to your agent:

   ```bash
   claude mcp add notebook-editor --scope user -- uv --directory /absolute/path/to/notebook-editor run notebook-editor-mcp
   codex mcp add notebook-editor -- uv --directory /absolute/path/to/notebook-editor run notebook-editor-mcp
   ```

   For clients configured with JSON (Claude Desktop, Cursor, Windsurf, Gemini CLI's `settings.json`):

   ```json
   {
     "mcpServers": {
       "notebook-editor": {
         "command": "/absolute/path/to/uv",
         "args": ["--directory", "/absolute/path/to/notebook-editor", "run", "notebook-editor-mcp"]
       }
     }
   }
   ```

   > [!IMPORTANT]
   > Use the absolute path to `uv` (`which uv`). GUI clients don't inherit your shell's `PATH`.

The first start installs the dependencies, which takes a few seconds. For Antigravity, a setup without uv and other config file locations, see [Installation details](./REFERENCE.md#installation-details).

## Tell your agent to use it

Agents reach for their built-in file tools unless told otherwise. [`NOTEBOOK-EDITOR.md`](./NOTEBOOK-EDITOR.md) is a short prompt that tells them when and how to use each tool. For Claude Code:

```bash
cp /absolute/path/to/notebook-editor/NOTEBOOK-EDITOR.md ~/.claude/
echo '@NOTEBOOK-EDITOR.md' >> ~/.claude/CLAUDE.md
```

For other agents, paste its contents into their instruction file (`AGENTS.md`, `.cursor/rules/`, `.github/copilot-instructions.md`). Copy it again after updating the server.

## Kernels

- A notebook runs on the kernel its `metadata.kernelspec.name` names, started on the first run and kept until `shutdown_kernel`. Variables persist across calls.
- The kernel runs in the notebook's folder, so relative paths resolve as they do in Jupyter.
- The built-in `python3` kernel uses the server's own environment, so it can't import your packages. To use your project's environment, run these with that environment's Python, then create notebooks with `kernel_name="<name>"`:

  ```bash
  python -m pip install ipykernel
  python -m ipykernel install --user --name <name>
  ```

## Development

```bash
cd /absolute/path/to/notebook-editor
uv run --locked python tests/run_all_tests.py
```

The server logs to stderr. To try tools by hand, use the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector). Troubleshooting notes are in [REFERENCE.md](./REFERENCE.md#troubleshooting).
