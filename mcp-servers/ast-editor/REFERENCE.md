# AST Code Editor MCP Server: reference

Details behind the [README](./README.md). Every tool takes an absolute `file_path` to an existing file, plus the parameters below.

## Tools

| Tool | Parameters | Behavior |
| :--- | :--- | :--- |
| `list_symbols` | | Outline of the file, one `<kind> <name> (line N)` per symbol. The name is the target to pass to other tools. Config files list key paths with kinds (`object`, `array` with its item count, `key`), at most 300 lines; a repeated key is listed once, array elements (`profiles.0`) are not listed, and `replace_value` refuses a TOML table. A YAML file's outline covers its first document only; the other tools also reach keys in later documents (a key in several resolves to the first). |
| `read_symbol` | `target`, `depth="full"` | Source of one symbol. `depth` is `full`, `interface` (a class's members as signatures) or `signature`. A config key returns its value (`full` only). A TOML path naming a `[table]`, `[[array]]` or a parent that only subtable headers spell (`a` for `[a.b]`) returns those tables' text from their headers. |
| `read_imports` | | The file's import and include statements; in JS/TS also its `export ... from` re-exports. |
| `find_references` | `target` | Every line using the identifier. A text match with no scope analysis, so unrelated same-named identifiers appear too. |
| `replace_function` | `target`, `content` | Replaces a whole definition, with its decorators, `export` or C++ `template <...>` header. Takes `read_symbol`'s text back as is. Not for config files. |
| `replace_function_body` | `target`, `content` | Replaces the body; the signature stays. |
| `replace_signature` | `target`, `new_signature` | Replaces everything before the body. Decorators and annotations stay unless the new signature has its own. |
| `replace_in_body` | `target`, `old_snippet`, `new_snippet` | Replaces a snippet inside one function body. The snippet must match exactly one place; `new_snippet=""` deletes it. |
| `delete_in_body` | `target`, `snippet` | Deletes a snippet inside a function body, matched the same way. |
| `insert_in_body` | `target`, `new_snippet`, `at` or `after` or `before` | Inserts at the `"top"` or `"bottom"` of a body, or next to an anchor snippet. Give exactly one of the three. |
| `add_top_level` | `content`, `position="bottom"` | Adds code at the end of the file, or after the imports and preamble with `"top"`. |
| `add_method` | `class_target`, `content` | Adds a method after the class's last member, indented like the others. |
| `add_field` | `class_target`, `content` | Adds a field before the class's first member. |
| `insert_sibling` | `target`, `content`, `position` | Adds code `"before"` or `"after"` a symbol. `"before"` goes above its comment and decorators. |
| `delete_symbol` | `target`, `include_leading_comments=True` | Deletes a symbol, its decorators and, by default, the comment above it. Not for config files. |
| `add_parameter` | `target`, `parameter`, `position="end"` | Adds a parameter at `"end"` or `"start"`. Rest and variadic parameters stay last. |
| `remove_parameter` | `target`, `parameter_name` | Removes a parameter by name. |
| `add_import` | `import_text` | Adds a whole import line into the group it belongs with, at its sorted place. Skips duplicates. A JS/TS `export ... from` line goes after the file's last re-export, not into the imports. |
| `add_import_name` | `module`, `name` | Adds one name to an existing `from m import ...` (Python) or `import { ... } from "m"` or `export { ... } from "m"` (JS/TS); when a module has both, the import is the one extended. |
| `remove_import` | `import_text` | Removes the import statement whose text matches, multi-line ones included. A line that isn't an import is refused. |
| `remove_import_name` | `module`, `name` | Removes one name from a named import (JS/TS: or re-export, the import first); the line goes with its last name. |
| `edit_leading_comment` | `target`, `op`, `comment=""` | `op` is `add`, `replace` or `remove`. `comment` includes its markers (`# ...`, `/** ... */`). `add` is refused if a comment exists. `target` may be an entry of a JS/TS object literal (`CONFIG.port`, `default.name`, `module.exports.a.b`) or of a module-level Python dict (`CONFIG."db".host`); an entry that shares its line is refused. |
| `replace_docstring` | `target`, `new_docstring` | Python only. Sets a function, class or (with `target=""`) module docstring. Pass the string literal with its quotes. |
| `add_key` | `parent_target`, `key`, `value` | Adds a key to an object, mapping, table or dict; `parent_target=""` is a config file's root. An existing key is refused. |
| `replace_value` | `target`, `content` | Replaces a key's value (or an array element's, `list.0`). In source files it also replaces the value of a variable, constant, field or macro. |
| `delete_key` | `target` | Deletes a key and its value, or an array element by its index (`profiles.0`; `remove_from_array` matches its text). A TOML table goes with its subtables (see the TOML notes below). |
| `append_to_array` | `target`, `value` | Appends to a list, array or sequence, keeping its layout. JS/TS: an array literal (a module-level const/let/var, or an object key path such as `CONFIG.list`; `export default [...]` is `default`). In Python only a module-level or class-level list's own name works (`ITEMS`), not a list inside a dict. |
| `remove_from_array` | `target`, `value_match` | Removes the first element whose source text equals `value_match` (quote style counts). Also JS/TS array literals, as for `append_to_array`. |

## Targets

Run `list_symbols` first: every name it prints is a target, and names are case-sensitive.

- **Nesting:** `name`, `Class.method`, `A.B.m`. Fields and variables are targets too.
- **Nested functions (Python, JS/TS):** a function nested in a function, method or `const` has the dotted name of its scopes (`process.save`, `A.m.inner`, `Form.submit`, `layer.loadInstanceState`), and `list_symbols` lists it so (`function process.save (line 2)`), at any depth, but not local variables. It lists the functions declared directly in a function body: a `const` bound to a call (`const handle = useCallback(() => {...}, [])`) and a function in an `if`, `try` or loop block are addressable (`Form.handle`) but not listed. A bare name that no top-level symbol has and several nested functions share is refused with their dotted names; one match still resolves.
- **Overloads (C, C++, Java):** the parameter types, `A.m(int, String)`, or `A.m()` for none. A bare overloaded name is refused with the targets to use. A C++ definition outside its class is `A::f`. A method that shares a field's name is `A.x()`; the plain name is the field.
- **Same name, several kinds:** a struct, union, enum or class, or a TypeScript `type` or `interface`, that shares its name with another symbol takes its keyword: `struct stat`, `type User`. In a dotted path the keyword comes first (`type N.User`).
- **JS and TS:** `export function add` is `add`; an anonymous default export (`export default function () {}`, `export default () => {...}`, `export default class {}`) is `default`; `const f = (x) => {...}` is function `f`. A `const` that a call initializes (`const layer = Layer.effect(Tag, Effect.gen(function* () {...}))`, `memo(function Home() {...})`, `forwardRef((props, ref) => {...})`) stays a constant for `read_symbol` and the signature tools, but `replace_in_body`, `delete_in_body`, `insert_in_body` and `replace_function_body` use the body of the one function among the call's arguments (nested calls and the callee chain included); a call with none or several functions is refused: name a closure in it (`layer.loadInstanceState`) or use `replace_function`.
- **Go:** a method is addressed by its receiver, `Cache.Get`.
- **Config keys:** the path from the top of the file, one key per segment: `project.version`. Put a key that contains dots in double quotes: `"editor.fontSize"`, `a."b.c".d` (TOML also accepts single quotes). Keys inside YAML flow mappings and TOML inline tables are part of the path, a TOML table is named by its header (`tool.uv`), and an array element is named by its index, `-1` for the last: `profiles.0.name`. A not-found error names the part that failed and lists the keys there.
- **Python and JS/TS literals:** `CONFIG.timeout` for a module-level JS/TS object, nested keys continuing the path (`CONFIG.server.port`). A Python dict's string keys are quoted: `CONFIG."timeout"`, `CONFIG."server"."port"`. In JS/TS the same paths reach arrays for `append_to_array` and `remove_from_array` (`CONFIG.list`), and the value may carry `as const`, `satisfies T` or parentheses. `export default {...}` or `[...]` is `default` (`default.port`) and CommonJS `module.exports = {...}` or `[...]` is `module.exports` (`module.exports.theme.extend`); a real variable named `module` wins. `list_symbols` does not print `default` or `module.exports` for these (only an anonymous default function or class). A config wrapped in a call (`export default defineConfig({...})`, `module.exports = merge(a, {...})`) is not a target and is refused: use your normal edit tool, or `replace_value` on `default` or `module.exports` to replace it whole.
- **Values** (`content`, `value`) are source text in the file's syntax: `'"2.0.0"'` for a string, `42` for a number.

## Safety nets

- **Errors.** A refused or failed call comes back as an MCP error (`isError`), and its message says why.
- **Argument names.** Common wrong names (`new_source` or `code` for `content`, `path` for `file_path`, `import_line` for `import_text`) are read as the right parameter, and the result says so. An unknown or missing argument is refused, with the tool's parameters listed, before anything runs.
- **Syntax check.** Before writing, the result is re-parsed. An edit that adds a syntax error is refused with its line and column, and the file is unchanged. Files that already had errors aren't guarded; JSON trailing commas don't count as errors. In YAML, an edit that would repeat a key in a mapping is refused too, and a TOML result must also pass Python's own TOML parser (3.11 and newer). Python is checked by the interpreter's own parser. Valid code in syntax the grammar doesn't know (very new features, macro-heavy C and C++) can be refused: make that edit with your normal tool.
- **Line endings and BOM.** CRLF and LF files keep theirs (a mixed file keeps each untouched line's own), a missing final newline stays missing, and a UTF-8 BOM stays.
- **Encoding.** Only UTF-8 files are edited. UTF-16, UTF-32, Latin-1 and files with NUL bytes are refused, unchanged.
- **Indentation.** New code is indented like its surroundings, in tabs where the file uses tabs. A multi-line value is indented to its key's depth with the file's tabs or spaces; in YAML it goes on the lines below the key.

## Languages

- **Python:** decorators belong to the symbol. `@overload` stubs and their implementation are one symbol; a redefined name is listed again and targets the first. Module variables are `variable`, class attributes `field`.
- **JavaScript and TypeScript:** `export` is part of the symbol, so keep it in `replace_function` content; a `replace_signature` signature may repeat an exported symbol's `export` (or `export default`) or leave it out. In a function with an expression body (`(x) => x * 2`), `replace_in_body` and `delete_in_body` edit inside the expression; the other body tools refuse it: use `replace_function`. TypeScript overload signatures are one symbol with their implementation, interfaces count as classes for `add_method` and `add_field`, `.tsx` is parsed with JSX, and `.mts` and `.cts` are parsed as `.ts`. A call like `f<typeof import("a")>()` is parsed through a workaround for a grammar bug; the file is never changed by it.
- **C and C++:** `.h` is parsed as C: use `.hpp`, `.hxx` or `.hh` for C++ headers. A struct, union, enum or C++ class ends with `;`, which `read_symbol` shows and `replace_function` content should keep. A `template <...>` header is part of its symbol. A definition is listed, not its prototype.
- **Ruby:** `require`, `require_relative`, `load` and `autoload` count as imports. A Sorbet `sig` above a method is part of it. An endless method (`def f = x`) has an expression for a body: only `replace_in_body` and `delete_in_body` edit inside it.
- **Go:** `add_method` puts the method after the struct at top level, not inside it. `add_field` takes the literal field text (`"\tversion int"`), and `var f = func() {...}` is a function. Ruby's `add_field` also takes literal text, such as `attr_accessor :capacity`.
- **Java:** annotations travel with their method. Constructors, enum members and fields are targets.
- **JSON, YAML, TOML:** `add_key` quotes a key only where the format needs it, and for TOML a dot separates the parts of a dotted key. Inline objects, inline tables and flow mappings stay inline. A JSON file with trailing commas keeps them. A YAML `replace_value` keeps the old value's `&anchor` and `!tag` unless the new value has its own. YAML and TOML comments can be edited with `edit_leading_comment`. **TOML tables:** `read_symbol` reads a table from its header through its last line, subtables included (`desktop` reads `[desktop]` and `[desktop.sub]`); `delete_key` removes a table the same way, with the comment lines directly above its header (a comment after a blank line stays) and those right under its last key (a commented-out key), its subtables, and a parent that exists only through its subtables (`mcp_servers` when only `[mcp_servers.x]` exists), and keeps the blank lines tidy. Dotted keys elsewhere that define the same table make `delete_key` refuse it. An `[[items]]` element is addressed by its index, `items.0` or `items.-1` for the last: `delete_key` removes that element with the subtables below it, and `replace_value`, `delete_key` and `add_key` reach its keys (`items.1.name`); `delete_key` on `items` removes every element, and an index out of range is refused with the number of elements. `add_key` to a parent that exists only through its subtables writes an inline-table value as a new `[parent.key]` table after the last subtable, and any other value in a new `[parent]` table before the first one.

## Installation details

- **uv version.** `pyproject.toml` sets a 7-day dependency cooldown (`exclude-newer = "7 days"`), which needs uv 0.9.17 or newer. Older uv ignores it and rewrites `uv.lock`; after upgrading, restore it with `git checkout HEAD -- uv.lock`.
- **Antigravity** reads `~/.gemini/config/mcp_config.json` and runs `uvx`, which ignores `uv.lock`, so pass the cooldown yourself:

  ```json
  {
    "mcpServers": {
      "ast-editor": {
        "command": "/absolute/path/to/uvx",
        "args": ["--exclude-newer", "7 days", "--from", "/absolute/path/to/ast-editor", "ast-editor-mcp"]
      }
    }
  }
  ```

- **Without uv** (Python 3.10 or newer): in the server folder run `python3 -m venv .venv && .venv/bin/pip install .` (with pip 26.1 or newer, add `--uploaded-prior-to P7D` for the cooldown). Then configure `"command": "/absolute/path/to/ast-editor/.venv/bin/python"` with `"args": ["-m", "ast_editor.server"]`.
- **Config files.** Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows). Cursor: `~/.cursor/mcp.json` or `.cursor/mcp.json`. Gemini CLI: `~/.gemini/settings.json` or `.gemini/settings.json`. Windsurf: Agent panel, MCP Servers, View raw config.

## Troubleshooting

- **"Edit refused: the result would have a syntax error at line N, column M":** fix the content you passed. If it is valid code the parser doesn't support, use your normal edit tool.
- **"Target ... not found":** run `list_symbols` and copy the name exactly (case matters). For overloads and same-named symbols see [Targets](#targets).
- **"is not UTF-8 text":** convert the file to UTF-8, or edit it with your normal tool.
- **"file_path must be an absolute path":** pass the full path.
- **An edit adding C++ syntax to a `.h` file is refused:** the file is parsed as C. Rename it `.hpp`.
- **"command not found" or the server never starts in a GUI client:** use the absolute path to `uv` (`which uv`).
- **`invalid value '7 days'` from `uvx`:** upgrade uv to 0.9.17 or newer.
- **Logs** go to stderr. Claude Desktop keeps them in `~/Library/Logs/Claude/mcp*.log` (macOS) or `%APPDATA%\Claude\logs\mcp*.log` (Windows).
