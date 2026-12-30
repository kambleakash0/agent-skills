# Notebook Editor MCP Server: reference

Details behind the [README](./README.md). Every tool takes an absolute `file_path`, and all but `create_notebook` need the `.ipynb` file to exist. Cell indices count from 0.

## Tools

| Tool | Parameters | Behavior |
| :--- | :--- | :--- |
| `create_notebook` | `kernel_name="python3"`, `kernel_display_name=""`, `language="python"`, `overwrite=False` | Writes an empty notebook with a valid kernelspec. The folder must exist; an existing file is kept unless `overwrite=True`. |
| `list_cells` | | Each cell's index, type, line count, execution count and preview. |
| `get_cell` | `index` | The cell's source. |
| `find_in_notebook` | `pattern` | Case-sensitive substring search; matches come back as `cell[i] line N (type)`, N counting from 1. |
| `list_notebook_symbols` | | Python functions, classes, methods, imports and top-level assignments, with cell and line (from 1). Python notebooks only. |
| `add_cell` | `index`, `source=""`, `cell_type="code"` | `code`, `markdown` or `raw`; `index=-1` appends. |
| `replace_cell_source` | `index`, `new_source` | Replaces the whole source. |
| `prepend_to_cell`, `append_to_cell` | `index`, `source` | Adds lines at the top or bottom. |
| `delete_cell` | `index` | Removes the cell. |
| `move_cell` | `from_index`, `to_index` | Moves the cell. |
| `split_cell` | `index`, `line_offset` | The cell keeps its first `line_offset` lines (from 0); a new cell of the same type gets the rest. |
| `merge_cells` | `start_index`, `end_index` | Joins consecutive cells of one type. |
| `get_outputs` | `index` | A code cell's stored outputs as text, ANSI colors removed. |
| `clear_outputs` | `index=-1` | Clears the outputs and execution count of one code cell, or of all. |
| `clear_execution_counts` | | Resets the numbering; outputs stay. |
| `set_cell_metadata` | `index`, `key`, `value` | `value` is parsed as JSON, or stored as a string if it isn't JSON. |
| `execute_cell` | `index`, `timeout=60` | Runs a code cell, saves its outputs and returns them. |
| `execute_all_cells` | `timeout=60` (per cell), `stop_on_error=True` | Runs every non-empty code cell in order and returns the counts. |
| `interrupt_kernel` | | Stops the running cell. |
| `restart_kernel` | | Restarts the kernel; in-memory state is lost, outputs in the file stay. |
| `get_kernel_state` | | `not started`, `alive` or `dead`. |
| `shutdown_kernel` | | Shuts the kernel down. |

Changing a code cell's source (replace, prepend, append, split, merge) clears its outputs.

## Kernels

- One kernel per notebook, started on the first run and kept for the server's lifetime, so state carries across calls. It is the kernel named by `metadata.kernelspec.name` (`python3` if there is none), and it runs in the notebook's folder.
- A cell still running at `timeout` is interrupted, and the kernel keeps its state. If the cell ignores the interrupt, the error says the kernel is still busy: call `restart_kernel`.
- Calls on one notebook run one cell at a time. `restart_kernel` and `shutdown_kernel` kill a running cell instead of waiting for it.
- Outputs are written into the notebook as it is when the cell finishes, so edits made while it ran are kept. After a timeout or a kernel crash, `execute_all_cells` saves no outputs from that run.
- The built-in `python3` is the server's own `ipykernel`, and Jupyter finds it before your user-level kernels, so registering your environment as `python3` doesn't replace it. Register it under another name (see the README). For an existing notebook, change its kernelspec and call `shutdown_kernel`.

## Installation details

- **uv version.** `pyproject.toml` sets a 7-day dependency cooldown (`exclude-newer = "7 days"`), which needs uv 0.9.17 or newer. Older uv ignores it and rewrites `uv.lock`; after upgrading, restore it with `git checkout HEAD -- uv.lock`.
- **Antigravity** reads `~/.gemini/config/mcp_config.json` and runs `uvx`, which ignores `uv.lock`, so pass the cooldown yourself:

  ```json
  {
    "mcpServers": {
      "notebook-editor": {
        "command": "/absolute/path/to/uvx",
        "args": ["--exclude-newer", "7 days", "--from", "/absolute/path/to/notebook-editor", "notebook-editor-mcp"]
      }
    }
  }
  ```

- **Without uv** (Python 3.10 or newer): in the server folder run `python3 -m venv .venv && .venv/bin/pip install .` (with pip 26.1 or newer, add `--uploaded-prior-to P7D` for the cooldown). Then configure `"command": "/absolute/path/to/notebook-editor/.venv/bin/python"` with `"args": ["-m", "notebook_editor.server"]`.
- **Config files.** Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows). Cursor: `~/.cursor/mcp.json` or `.cursor/mcp.json`. Gemini CLI: `~/.gemini/settings.json` or `.gemini/settings.json`. Windsurf: Agent panel, MCP Servers, View raw config.

## Troubleshooting

- **`No such kernel named <name>`:** install that Jupyter kernel, such as IRkernel for R.
- **`ModuleNotFoundError` in a `python3` notebook:** use a kernel registered from your environment (see [Kernels](#kernels)).
- **"Kernel failed to start":** the kernel's runtime didn't launch or wasn't ready within 30 seconds. Fix the runtime and run again; nothing is left running.
- **"Execution timed out":** the cell was interrupted; pass a larger `timeout`.
- **"File is not a .ipynb notebook":** convert other formats with [jupytext](https://jupytext.readthedocs.io/).
- **Logs** go to stderr. Claude Desktop keeps them in `~/Library/Logs/Claude/mcp*.log` (macOS) or `%APPDATA%\Claude\logs\mcp*.log` (Windows).
