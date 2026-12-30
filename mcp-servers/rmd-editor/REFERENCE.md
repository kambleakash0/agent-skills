# RMD Editor MCP Server: reference

Details behind the [README](./README.md). Every tool takes an absolute `file_path`, and all but `create_rmd` need the `.rmd` file to exist. The extension check ignores case, so `.Rmd` works. Cell indices count from 0, and `-1` means the last cell.

## Tools

| Tool | Parameters | Behavior |
| :--- | :--- | :--- |
| `create_rmd` | `title=""`, `author=""`, `output_format="html_document"`, `overwrite=False` | Writes a document with minimal YAML frontmatter; an empty value leaves its key out. The folder must exist; an existing file is kept unless `overwrite=True`. |
| `list_cells` | | Each cell's index, type, language, label, line count and preview. |
| `get_cell` | `index` | The cell's source. |
| `find_in_rmd` | `pattern` | Case-sensitive literal substring search (not a regex); matches come back as `cell[i] line N: text`. |
| `add_cell` | `index`, `source=""`, `cell_type="code"` | `code` (an R chunk) or `markdown`; `index=-1` appends. |
| `replace_cell_source` | `index`, `new_source` | Replaces the whole text. A chunk keeps its header line; its `#|` lines are part of the text. |
| `prepend_to_cell`, `append_to_cell` | `index`, `source` | Adds lines at the top or bottom; in a chunk, `prepend_to_cell` goes below the `#|` lines. |
| `delete_cell` | `index` | Removes the cell. |
| `move_cell` | `from_index`, `to_index` | `to_index` is the cell's index after the move. |
| `split_cell` | `index`, `line_offset` | The cell keeps its first `line_offset` lines; the rest go to a new cell after it. A new chunk keeps the language, not the label or options. A markdown cell's halves merge back on save. |
| `merge_cells` | `start_index`, `end_index` | Joins consecutive cells of one type (chunks: one language). Keeps the first chunk's header and label and every chunk's options. A blank line between chunks is a markdown cell: delete it first. |
| `get_chunk_options` | `index` | The chunk's language, label and each option once, as knitr reads it. Chunks only. |
| `set_chunk_option` | `index`, `key`, `value` | Sets one option, or the label with `key="label"`. The value is R code on one line. Chunks only. |
| `remove_chunk_option` | `index`, `key` | Removes the option wherever it is written; `key="label"` clears the label. |
| `get_frontmatter` | | The YAML header as text; an invalid header comes back raw, after a note on what is wrong. |
| `set_frontmatter_key` | `key`, `value` | Sets one top-level key. The value is parsed as YAML (`42` is an int, `"42"` a string). |
| `remove_frontmatter_key` | `key` | Removes the key and its indented lines. |
| `execute_cell` | `index`, `timeout=60` | Runs a code chunk and returns its outputs inline; an error includes the traceback. |
| `execute_all_cells` | `timeout=60` (per chunk), `stop_on_error=True` | Runs every non-empty chunk in order; returns a transcript. |
| `interrupt_kernel` | | Stops the running chunk. |
| `restart_kernel` | | Restarts the kernel; in-memory state is lost. |
| `get_kernel_state` | | `not started`, `alive` or `dead`. |
| `shutdown_kernel` | | Shuts the kernel down. |

## How the server reads a document

- **Cells.** A document is an optional YAML header, then cells: code chunks, and the prose between them as markdown cells. Adjacent prose is one cell, so two markdown cells next to each other merge on save.
- **Chunks are the ones knitr finds.** A chunk opens at a header such as ` ```{r label, echo=FALSE} ` and closes at a line with the same fence; one nothing closes runs to the end of the file. Plain fences without braces (` ```python `) stay prose.
- **Chunk text** leaves off the line break before the closing fence: write `x <- 1`, not `x <- 1\n`, which leaves a blank line.
- **Labels and options.** knitr reads them from the header and from the option lines at the top of the chunk body: `#|` for `r`, `python` and most engines, `--|` for `sql`, `//|` for `Rcpp` and `js`. Each option is listed once, as knitr merges the header and `#|` copies. `set_chunk_option` writes where knitr reads the key, and removes other copies. A new dashed knitr key (`fig-width`) goes in the header as `fig.width`, or in a new `#|` line when the chunk has `#|` lines; other keys that aren't R names (`code-fold`) need `#|` lines. Quote values holding a comma, `#` or `=` as R strings (`"a, b"`).
- **Frontmatter edits** change only the target key's lines; comments, quoting, tags such as `!r` and key order stay. A new key goes last. A header that is a YAML list, a flow mapping (`{title: x}`) or indented can't be edited key by key.
- **Every save is read back first.** If an edit would change how the cells or the header read (a fence or chunk header in chunk text, a chunk opening in prose, a new `---` header, an option line after other lines), the tool refuses with the reason and the file is left unchanged.
- **Languages.** Chunks in any engine parse and round-trip, but no tool creates a non-R chunk or changes a chunk's language: edit that header line yourself.
- **Files.** Line endings (CRLF too) and a UTF-8 byte order mark are kept. Pass text with `\n`.

## Kernels

- One kernel per document path, started by the first execute call and kept for the server's lifetime, so state carries across calls. It runs in the document's folder.
- The first chunk run picks the kernel by its language: `r` uses `ir` (IRkernel), `python` uses `python3`, `julia` uses the installed IJulia kernel (`julia`, `julia-1` or the newest `julia-X.Y`), and any other language is used as the kernelspec name. Later chunks run in that kernel whatever their language. To switch language, call `shutdown_kernel` first (the state is lost).
- A chunk still running at `timeout` is interrupted, and the kernel keeps its state. If the chunk ignores the interrupt, the error says the kernel is still busy: call `restart_kernel`.
- Calls on one document run one chunk at a time. `restart_kernel` and `shutdown_kernel` kill a running chunk instead of waiting for it.
- Outputs are never saved to the file; to keep them, render with `rmarkdown::render()`.
- `python3` needs `ipykernel` registered in your user Jupyter folder (`python -m ipykernel install --user`); the server doesn't ship one. Julia needs IJulia (`using Pkg; Pkg.add("IJulia")`).

## Installation details

- **uv version.** `pyproject.toml` sets a 7-day dependency cooldown (`exclude-newer = "7 days"`), which needs uv 0.9.17 or newer. Older uv ignores it and rewrites `uv.lock`; after upgrading, restore it with `git checkout HEAD -- uv.lock`.
- **Antigravity** reads `~/.gemini/config/mcp_config.json` and runs `uvx`, which ignores `uv.lock`, so pass the cooldown yourself:

  ```json
  {
    "mcpServers": {
      "rmd-editor": {
        "command": "/absolute/path/to/uvx",
        "args": ["--exclude-newer", "7 days", "--from", "/absolute/path/to/rmd-editor", "rmd-editor-mcp"]
      }
    }
  }
  ```

- **Without uv** (Python 3.10 or newer): in the server folder run `python3 -m venv .venv && .venv/bin/pip install .` (with pip 26.1 or newer, add `--uploaded-prior-to P7D` for the cooldown). Then configure `"command": "/absolute/path/to/rmd-editor/.venv/bin/python"` with `"args": ["-m", "rmd_editor.server"]`.
- **Config files.** Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows). Cursor: `~/.cursor/mcp.json` or `.cursor/mcp.json`. Gemini CLI: `~/.gemini/settings.json` or `.gemini/settings.json`. Windsurf: Agent panel, MCP Servers, View raw config.

## Troubleshooting

- **`No such kernel named <name>`:** install that Jupyter kernel (see [Running chunks](./README.md#running-chunks)). To list the kernels the server finds, run `uv --directory /absolute/path/to/rmd-editor run jupyter kernelspec list`.
- **"Kernel failed to start":** the kernel's runtime didn't launch or wasn't ready within 30 seconds. Fix the runtime and run again; nothing is left running.
- **"Execution timed out":** the chunk was interrupted; pass a larger `timeout`.
- **"Kernel is not running" from `interrupt_kernel`:** the kernel exited (`get_kernel_state` says `dead`). The next execute call starts a new one.
- **"File is not a .rmd document":** rename `.qmd`, `.md` and other files to `.Rmd`. For notebooks, use `notebook-editor`, or convert with [jupytext](https://jupytext.readthedocs.io/).
- **Logs** go to stderr. Claude Desktop keeps them in `~/Library/Logs/Claude/mcp*.log` (macOS) or `%APPDATA%\Claude\logs\mcp*.log` (Windows).
