import importlib
import json
import os
import re
from collections.abc import Callable, Iterator, Sequence
from typing import NamedTuple

from tree_sitter import Language, Node, Parser

C_EXTS = (".c", ".h")
CPP_EXTS = (".cpp", ".cc", ".cxx", ".hpp", ".hxx", ".hh")

RUBY_EXTS = (".rb",)
GO_EXTS = (".go",)
# TypeScript files: .mts and .cts (ES module and CommonJS TypeScript) are
# parsed as .ts. Only .tsx has JSX.
TS_EXTS = (".ts", ".tsx", ".mts", ".cts")
JS_EXTS = (".js", ".jsx", ".mjs", ".cjs", *TS_EXTS)

# The anonymous value of `export default function () {}` / `export default
# () => {}` / `export default class {}`, named `default`, counts as this kind
# of declaration.
DEFAULT_EXPORT_KINDS = {
    "function_expression": "function_declaration",
    "arrow_function": "arrow_function",
    "class": "class_declaration",
}

# Values that make a JS/TS `const`/`let`/`var` a function in all but name
# (`const f = () => {}`), which list_symbols lists and the tools target as
# functions; "function" is older grammars' name for function_expression.
JS_FUNCTION_VALUES = (
    "arrow_function",
    "function_expression",
    "function",
    "generator_function",
)

# The C/C++ tags and TS type-only declarations, which a target names with
# their keyword in front (`struct stat`, `type User`) when another
# declaration of their scope, a function, variable or typedef, or a TS
# value, shares their name (TreeSitterParser.select).
_C_TAG_KEYWORDS = {
    "struct_specifier": "struct",
    "union_specifier": "union",
    "enum_specifier": "enum",
    "class_specifier": "class",
}
_TS_TYPE_KEYWORDS = {
    "type_alias_declaration": "type",
    "interface_declaration": "interface",
}

# The C++ method qualifiers that tell overloads with the same parameter
# types apart (`int &get(int);`, `int get(int) const;`), which a target may
# write after its parameter types.
_CPP_METHOD_QUALIFIERS = ("type_qualifier", "ref_qualifier")
_QUALIFIERS_AT_END = re.compile(r"\)((?:\s*(?:\bconst\b|\bvolatile\b|&&|&))+)\s*$")

# The C++ and TS namespace nodes: a namespace is one container with the
# other blocks of its name in its scope and, in TS, with the class, function
# or enum of its name (merged_containers).
NAMESPACES = ("namespace_definition", "internal_module", "module")

# The C/C++ class, struct, union and enum nodes.
C_TYPE_SPECIFIERS = (
    "class_specifier",
    "struct_specifier",
    "union_specifier",
    "enum_specifier",
)

# The C/C++ nodes that name what a declarator declares: a variable, field,
# function or typedef name, a namespace, a destructor (`~A`) or operator
# (`operator==`, the conversion `operator bool`).
_C_NAMES = (
    "identifier",
    "field_identifier",
    "type_identifier",
    "namespace_identifier",
    "destructor_name",
    "operator_name",
    "operator_cast",
)

# The nodes between a declaration and the scope it declares its name in
# (see TreeSitterParser._scope): C preprocessor conditionals, `extern "C"`,
# C++ templates, the C/C++ declarations around a struct (`struct S {...}
# s;`, `typedef struct N {...} N;`) and the TS `export` and `declare`.
_SCOPE_WRAPPERS = (
    "preproc_if",
    "preproc_ifdef",
    "preproc_else",
    "preproc_elif",
    "preproc_elifdef",
    "linkage_specification",
    "template_declaration",
    "declaration",
    "field_declaration",
    "type_definition",
    "export_statement",
    "ambient_declaration",
)

# The JS/TS functions and methods, which a name they share with data (a
# class field, a `var`) targets (TreeSitterParser.select).
_JS_FUNCTIONS = (
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
    "function_signature",
    "method_signature",
    "abstract_method_signature",
)

# The nodes that scope_path names the scopes of nested functions by, and the
# functions among them (_FUNCTION_SCOPES); the expressions that wrap one
# (TreeSitterParser.unwrapped); the JS/TS function declarations (nested ones are
# looked for among them).
_NAMED_SCOPES = (
    "function_definition",
    "class_definition",
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
    "class_declaration",
    "abstract_class_declaration",
    "internal_module",
    "module",
)
_FUNCTION_SCOPES = (
    "function_definition",
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
)
_FUNCTION_DECLARATIONS = (
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
)
_EXPRESSION_WRAPPERS = (
    "await_expression",
    "as_expression",
    "satisfies_expression",
    "parenthesized_expression",
    "non_null_expression",
)

# The names of a C++ class or namespace declared with its scope (`struct
# A::B {...}`, `namespace a::b {}`), which name it by their last part too
# (TreeSitterParser.declared_name).
_QUALIFIED_NAMES = ("qualified_identifier", "nested_namespace_specifier")


def c_name(text: str) -> str:
    """A C++ destructor or operator name as list_symbols shows it and a
    target may write it: with the spaces between words only, so `~ A` is
    `~A`, `operator ==` is `operator==`, `operator new []` is `operator
    new[]` and `operator const char *` is `operator const char*`."""
    return re.sub(r" (?=\W)|(?<=\W) ", "", " ".join(text.split()))


def parameter_key(text: str) -> str:
    """A parameter type as an overload is matched by it: one space between
    words and none around other characters, so that `const A &`, `const
    A&` and `const A& ` are one type, as are `std::map<int, int>` and
    `std::map<int,int>`, or `String ...` and `String...`."""
    return re.sub(r"\s*([^\w\s])\s*", r"\1", " ".join(text.split()))


_C_INTEGER_WORDS = {"signed", "unsigned", "short", "long", "int", "char"}


def c_parameter_key(text: str) -> str:
    """
    A C/C++ parameter type as an overload is matched by it: parameter_key,
    with the spellings of one type made one, so that a prototype and a
    definition that write it differently declare one function:
      - without a `const` or `volatile` on the parameter itself (`const int`
        and `int`, `char *const` and `char *`), which is no part of its
        type, and with one on what it points to written first (`char const
        *` is `const char *`);
      - an integer type by its shortest name (`unsigned int` is `unsigned`
        and `long long int` is `long long`, `signed` and `signed int` are
        `int`; `signed char` stays);
      - an array as the pointer it is (`int[]` and `int[3]` are `int *`,
        `char *[]` is `char **`, `int[2][3]` is `int (*)[3]`);
      - a class, struct, union or enum without its keyword (`struct S *` is
        `S *`), and a type without `typename`.
    """
    key = re.sub(
        r"\b(?:struct|class|union|enum|typename) (?=[\w:])", "", parameter_key(text)
    )
    depth, cut = 0, len(key)
    for i, char in enumerate(key):
        if char == "<":
            depth += 1
        elif char == ">":
            depth = max(depth - 1, 0)
        elif depth == 0 and char in "*&([":
            cut = i
            break
    specifiers, declarator = key[:cut].strip(), key[cut:]
    words = split_top_level(specifiers, " ", "<>")
    qualifiers = [w for w in ("const", "volatile") if w in words]
    base = [w for w in words if w not in ("const", "volatile")]
    if base and set(base) <= _C_INTEGER_WORDS:
        sign = "unsigned " if "unsigned" in base else ""
        if "char" in base:
            base = [("signed " if "signed" in base else sign) + "char"]
        elif "short" in base:
            base = [sign + "short"]
        elif "long" in base:
            base = [sign + " ".join(["long"] * base.count("long"))]
        else:
            base = [sign.strip() or "int"]
    array = re.fullmatch(r"([*&]*)\[[^\]]*\]((?:\[[^\]]*\])*)", declarator)
    if array is not None:
        declarator = array.group(1) + (
            "(*)" + array.group(2) if array.group(2) else "*"
        )
    # A qualifier after the last `*` is the parameter's own.
    declarator = re.sub(r"(?<=\*)(?: ?(?:const|volatile))+$", "", declarator)
    if not declarator:
        qualifiers = []
    return " ".join(qualifiers + base) + declarator


def parameter_display(text: str) -> str:
    """A parameter type as list_symbols and refusals show it: as written
    without the parameter's name, one space between words, and none
    inside brackets or before a comma or bracket (`int b[]` is `int[]`,
    `int (*cb)(int)` is `int (*)(int)`)."""
    return re.sub(r"\s+(?=[\[\]),>])|(?<=[(<\[])\s+", "", " ".join(text.split()))


def split_top_level(text: str, separator: str, brackets: str = "()<>[]") -> list[str]:
    """`text` split at each `separator` that no pair of `brackets` (opening
    and closing characters in turn) holds."""
    opening, closing = brackets[0::2], brackets[1::2]
    parts, depth, start = [], 0, 0
    for i, char in enumerate(text):
        if char in opening:
            depth += 1
        elif char in closing:
            depth = max(depth - 1, 0)
        elif char == separator and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def split_cpp_name(name: str) -> tuple[str, ...]:
    """The names of a C++ qualified name: ('A', 'B', 'f') for `A::B::f`, a
    destructor or operator last as c_name writes it (('A', 'operator
    std::string') for `A::operator std::string`), and template arguments
    kept whole (('S<std::vector<U>>',) for a partial specialization)."""
    mark = re.search(r"(?:^|::)\s*(?=operator\b|~)", name)
    head, tail = (name[: mark.start()], name[mark.end() :]) if mark else (name, "")
    parts = split_top_level(head.replace("::", "\0"), "\0", "<>")
    names = [part.replace("\0", "::").strip() for part in parts if part.strip()]
    if tail.strip():
        names.append(c_name(tail))
    return tuple(names) or (name.strip(),)


def split_member_path(path: str) -> list[str]:
    """A JS/TS target's dotted path split into its parts, a dot inside a
    quoted or computed member name not splitting it: "E.'a.b'" is ['E',
    "'a.b'"] and 'E.[Symbol.iterator]' is ['E', '[Symbol.iterator]']."""
    parts, start, quote, depth, i = [], 0, None, 0, 0
    while i < len(path):
        char = path[i]
        if quote is not None:
            if char == "\\":
                i += 1
            elif char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth = max(depth - 1, 0)
        elif char == "." and depth == 0:
            parts.append(path[start:i])
            start = i + 1
        i += 1
    parts.append(path[start:])
    return parts


class Target(NamedTuple):
    """
    A source-file target as TreeSitterParser.parse_target reads it:
      - text: the target as written, for messages;
      - keyword: the `struct`, `union`, `enum` or C++ `class`, or TS `type`
        or `interface`, written before it (`struct stat`), or None;
      - parts: its dotted path, the last part without its parameter types;
      - names: the last part's names, split at C++ `::` (('A', 'g') for
        `A::g`);
      - params: the parameter types written in parentheses after it, as
        parameter_key writes them (c_parameter_key in C and C++; () for `f()`
        and C's `f(void)`), or None;
      - qualifiers: the C++ method qualifiers written after those (`const`,
        `&&`), or None.
    """

    text: str
    keyword: str | None
    parts: list[str]
    names: tuple[str, ...]
    params: tuple[str, ...] | None
    qualifiers: str | None


class Candidate(NamedTuple):
    """
    A declaration of a target's name in its scope, as
    TreeSitterParser.select weighs it (see TreeSitterParser.candidate):
      - node: the node find_node_by_name returns for it;
      - names: its qualified name (('A', 'g') for a C++ `int A::g()`);
      - keyword: the keyword of a C/C++ tag (`struct`) or of a TS type alias
        or interface (`type`, `interface`), else None;
      - unit: the typedef or declaration a C/C++ tag is the type of
        (`typedef struct N {...} N;`), else None;
      - function: whether it is a C, C++ or Java function, method or
        constructor;
      - params: a function's parameter types as parameter_display shows
        them, else None;
      - key: the same as parameter_key writes them (c_parameter_key in C
        and C++), else None;
      - qualifiers: a C++ method's qualifiers (`const`), else '';
      - rank: its TreeSitterParser.definition_rank.
    """

    node: Node
    names: tuple[str, ...]
    keyword: str | None
    unit: Node | None
    function: bool
    params: tuple[str, ...] | None
    key: tuple[str, ...] | None
    qualifiers: str
    rank: int


class ApplierError(Exception):
    """An edit or lookup the tools refuse, with a message for the caller.
    Defined here so that find_node_by_name can refuse an ambiguous target;
    ast_editor.applier, whose edits raise it, imports it from here."""


# The UTF-8 byte order mark, which TreeSitterParser takes off the text and
# the Applier writes back, and the marks of the encodings the tools cannot
# read (UTF-32 first, as its little-endian mark starts with UTF-16's).
UTF8_BOM = b"\xef\xbb\xbf"
_OTHER_BOMS = (
    (b"\xff\xfe\x00\x00", "UTF-32"),
    (b"\x00\x00\xfe\xff", "UTF-32"),
    (b"\xff\xfe", "UTF-16"),
    (b"\xfe\xff", "UTF-16"),
)


def _not_utf8_text(raw: bytes) -> str | None:
    """What a file that is not UTF-8 text is, said after its name ("is
    UTF-16 text (it starts with a UTF-16 byte order mark)"), when its bytes
    show it before they are decoded; None otherwise. UTF-8 text has no NUL
    bytes. UTF-16 and UTF-32 text without a byte order mark does: in each
    code unit of an ASCII character, at the same positions of the units,
    so that the bytes decode in one of those encodings. A file with NUL
    bytes laid out otherwise is not text."""
    encoding = next((name for mark, name in _OTHER_BOMS if raw.startswith(mark)), None)
    if encoding:
        return f"is {encoding} text (it starts with a {encoding} byte order mark)"
    nul = raw.find(b"\0")
    if nul == -1:
        return None
    candidates = (
        [("UTF-32", "utf-32-le"), ("UTF-32", "utf-32-be")] if len(raw) % 4 == 0 else []
    )
    # Most code units of source text are ASCII, so at least a quarter of
    # the UTF-16 units have a NUL, nearly all of them in one byte.
    odd, even = raw[1::2].count(0), raw[0::2].count(0)
    if (
        len(raw) % 2 == 0
        and max(odd, even) * 8 >= len(raw)
        and min(odd, even) * 4 <= max(odd, even)
    ):
        candidates.append(("UTF-16", "utf-16-le" if odd > even else "utf-16-be"))
    for name, codec in candidates:
        try:
            text = raw.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\0" not in text:
            return f"looks like {name} text without a byte order mark"
    line = raw.count(b"\n", 0, nul) + 1
    return f"is not text (it has a NUL byte on line {line})"


def detect_newline(data: bytes) -> str:
    """Return the file's line-ending style: "\\r\\n" when most of its line
    breaks are CRLF, otherwise "\\n" (also for files with no line breaks)."""
    crlf = data.count(b"\r\n")
    return "\r\n" if crlf * 2 > data.count(b"\n") else "\n"


def first_syntax_error(root: Node) -> Node | None:
    """Return the first ERROR or MISSING node under root in document order,
    or None if the tree parsed cleanly. Iterative, so deeply nested trees
    cannot hit the recursion limit."""
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            return node
        if node.has_error:
            stack.extend(reversed(node.children))
    return None


# A JSON string, or the `+` of a number's exponent (6.02E+23).
_JSON_STRING_OR_EXPONENT_PLUS = re.compile(
    rb'"(?:[^"\\\n]|\\.)*"|(?<=[0-9][eE])\+(?=[0-9])'
)


def mask_json_exponents(data: bytes) -> bytes:
    """Return JSON source with each `+` that signs a number's exponent
    turned into `0`. tree-sitter-json has no `+` in its number rule, so it
    parses 6.02E+23 as the number 6.02 followed by an ERROR node, and an
    edit to that value would change only the 6.02. 6.02E023 is the same
    length, so a tree built from the masked copy has every node where it is
    in the real source (node text is always read from the real bytes), and
    its number nodes cover the whole token. Strings are left alone."""

    def keep_strings(match: re.Match[bytes]) -> bytes:
        return b"0" if match.group(0) == b"+" else match.group(0)

    return _JSON_STRING_OR_EXPONENT_PLUS.sub(keep_strings, data)


# The tokens json_trailing_comma_offsets tells apart: a string, a line
# comment, the start of a block comment, whitespace, a comma, a closing
# bracket, and any other text. It reads the source once, left to right.
_JSON_TOKEN_OR_TRAILING_COMMA = re.compile(
    rb'(?P<string>"(?:[^"\\\n]|\\.)*")'
    rb"|(?P<line>//[^\n]*)"
    rb"|(?P<open>/\*)"
    rb"|(?P<space>\s+)"
    rb"|(?P<comma>,)"
    rb"|(?P<close>[}\]])"
    rb'|(?P<other>[^\s"/,}\]]+|.)',
    re.DOTALL,
)


# What a string that is never closed would span: to the end of its line.
_JSON_UNCLOSED_STRING = re.compile(rb'"(?:[^"\\\n]|\\.)*', re.DOTALL)


def json_trailing_comma_offsets(data: bytes) -> list[int]:
    """The byte offsets of the trailing commas (a comma after the last entry
    of an object or array, as JSONC allows) in JSON source. Commas inside
    strings and comments are no trailing commas. The source is read once, so
    the time is linear in its size whatever it holds."""
    offsets: list[int] = []
    pending = None  # the last `,` that only whitespace and comments follow so far
    unclosed = False  # a `/*` was found with no `*/` after it, so none has one
    match = _JSON_TOKEN_OR_TRAILING_COMMA.match
    pos, size = 0, len(data)
    skip_quotes = 0  # a `"` before this offset starts no string (see below)
    while pos < size:
        if pos < skip_quotes and data[pos] == 0x22:
            pending = None
            pos += 1
            continue
        m = match(data, pos)
        # Always a match: the last alternative takes any one character.
        assert m is not None
        if m.lastgroup == "other" and data[pos] == 0x22:
            # A `"` that no string follows: no later `"` before the end of
            # its line starts one either (each is escaped, or the line would
            # have closed the first), so they are not tried again.
            unclosed_string = _JSON_UNCLOSED_STRING.match(data, pos)
            # Always a match: data[pos] is a `"`.
            assert unclosed_string is not None
            skip_quotes = unclosed_string.end()
        pos = m.end()
        kind = m.lastgroup
        if kind == "comma":
            pending = m.start()
        elif kind == "close":
            if pending is not None:
                offsets.append(pending)
                pending = None
        elif kind == "open":
            # A block comment runs to the first `*/`. One that is never
            # closed is no comment (the comma before it is no trailing one),
            # and, as nothing later closes it either, it is looked for once.
            end = -1 if unclosed else data.find(b"*/", pos)
            if end == -1:
                unclosed = True
                pending = None
            else:
                pos = end + 2
        elif kind in ("string", "other"):
            pending = None
    return offsets


def mask_json_trailing_commas(data: bytes) -> bytes:
    """Return JSON source with each trailing comma turned into a space.
    tree-sitter-json rejects the comma that JSONC allows after the last
    entry of an object or array and parses the whole container as an ERROR
    node, so the edit guard would treat the file as already broken. A space
    is the same length, so a tree built from the masked copy has every node
    where it is in the real source (node text is always read from the real
    bytes). Strings and comments are left alone."""
    offsets = json_trailing_comma_offsets(data)
    if not offsets:
        return data
    masked = bytearray(data)
    for offset in offsets:
        masked[offset] = 0x20
    return bytes(masked)


# An import("...") type that is, or starts, the first type argument of a call
# (`f<typeof import("a")>()`, `f<import("a").B>()`, `f<(typeof import("a"))>()`):
# group 1 is the import("...") text. The string is on one line, and only
# blanks and tabs are inside the match, so that masking it keeps every line
# break where it is. Each repeat ends at its own delimiter (`(`, `import`),
# so a long line of `<`, `(` or blanks is read in linear time. The string
# has no backslash, `*/` or `${`: masking those would change where a comment
# or a template substitution that holds this text ends. A hit whose type
# argument list is followed by a template (a tagged template, f<T>`x`) is
# left alone: the grammar reads that only with the real text.
_TS_IMPORT_TYPE_ARGUMENT = re.compile(
    rb"<\s*(?:\(\s*)*(?:typeof\s+)?"
    rb"(import[ \t]*\([ \t]*"
    rb"(?:\"(?:(?!\*/|\$\{)[^\"\\\n])*\"|'(?:(?!\*/|\$\{)[^'\\\n])*')"
    rb"[ \t]*\))"
    rb"(?![\s.\w\[\]()]*>\s*`)"
)


def mask_ts_import_type_arguments(data: bytes) -> bytes:
    """Return TypeScript source with each import("...") that starts the first
    type argument of a call turned into underscores, one per byte. The
    grammar (tree-sitter-typescript 0.23.2, upstream issue #367) reads
    f<typeof import("a")>() as the comparison f < import("a") > (), a syntax
    error, while an identifier there gives the call. It is as long as the
    original, so a tree built from the masked copy has every node where it is
    in the real source (node text is always read from the real bytes). Delete
    this once a release of the grammar fixes that issue."""
    return _TS_IMPORT_TYPE_ARGUMENT.sub(
        lambda m: (
            data[m.start() : m.start(1)]
            + b"_" * len(m.group(1))
            + data[m.end(1) : m.end()]
        ),
        data,
    )


# A backslash escape in a double-quoted key or path segment: \uXXXX,
# \UXXXXXXXX, \xHH or a single character.
_KEY_ESCAPE = re.compile(
    r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|x([0-9A-Fa-f]{2})|(.))", re.DOTALL
)
_KEY_SIMPLE_ESCAPES = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    '"': '"',
    "\\": "\\",
    "/": "/",
}


def decode_quoted_key(text: str) -> str:
    """
    The name a quoted key or path segment spells. A double-quoted one is
    read as a JSON string or, failing that, with the escapes TOML basic
    strings add (\\UXXXXXXXX, \\xHH, \\e); an unknown escape stays as
    written. A single-quoted one (a TOML literal string) is the text
    between its quotes.
    """
    if text[:1] == "'":
        return text[1:-1]
    try:
        name = json.loads(text)
    except ValueError:
        name = None
    if isinstance(name, str):
        return name

    def unescape(match: re.Match[str]) -> str:
        code = match.group(1) or match.group(2) or match.group(3)
        if code is None:
            return _KEY_SIMPLE_ESCAPES.get(match.group(4), match.group(0))
        try:
            return chr(int(code, 16))
        except ValueError:  # beyond U+10FFFF
            return match.group(0)

    return _KEY_ESCAPE.sub(unescape, text[1:-1])


def _closing_quote(text: str, start: int) -> int:
    """Index of the quote that closes the one at text[start], or -1. Inside
    double quotes a backslash escapes the next character; single quotes
    have no escapes."""
    quote = text[start]
    i = start + 1
    while i < len(text):
        if text[i] == "\\" and quote == '"':
            i += 2
            continue
        if text[i] == quote:
            return i
        i += 1
    return -1


def split_config_path(
    path: str, quotes: str = '"', strip: bool = False, raw: bool = False
) -> list[str]:
    """
    The key names a JSON, YAML or TOML target path spells, one per segment.
    Dots separate the segments, and a segment wrapped in one of `quotes`
    (double quotes; for TOML also single quotes) is one name taken
    literally, dots included: '"editor.fontSize"' is the single key
    editor.fontSize and 'a."b.c".d' the keys a, b.c and d. Spaces and tabs
    around a quoted segment are ignored and its escapes resolved
    (decode_quoted_key). Any other segment is taken as written (with
    `strip`, without spaces and tabs around it), as is one whose closing
    quote is missing or followed by something other than a dot. With
    `raw`, quoted segments are returned as written, quotes included.
    """
    names: list[str] = []
    i = 0
    while True:
        j = i
        while j < len(path) and path[j] in " \t":
            j += 1
        if j < len(path) and path[j] in quotes:
            end = _closing_quote(path, j)
            k = end + 1
            while 0 < k < len(path) and path[k] in " \t":
                k += 1
            if end != -1 and (k == len(path) or path[k] == "."):
                segment = path[j : end + 1]
                names.append(segment if raw else decode_quoted_key(segment))
                if k == len(path):
                    return names
                i = k + 1
                continue
        dot = path.find(".", i)
        segment = path[i:] if dot == -1 else path[i:dot]
        names.append(segment.strip(" \t") if strip else segment)
        if dot == -1:
            return names
        i = dot + 1


def toml_key_names(text: str) -> list[str]:
    """The names a TOML key (`a."b.c"`, `'x y'`, `a . b`) or a TOML target
    path spells: the two share one syntax (split_config_path with double
    and single quotes, spaces around dots ignored)."""
    return split_config_path(text, "\"'", strip=True)


# A path segment that addresses an array element: an integer, negative to
# count from the end (-1 is the last element), written without leading zeros.
_ARRAY_INDEX = re.compile(r"0|-?[1-9][0-9]*")

# Most keys a not-found message lists before it counts the rest.
_KEYS_SHOWN = 20


def config_segments(
    path: str, quotes: str = '"', strip: bool = False
) -> list[tuple[str, int | None]]:
    """
    The segments of a JSON, YAML or TOML target path (split_config_path) as
    (name, index): index is the integer an unquoted segment such as '0' or
    '-1' spells, which addresses an element when the value it follows is an
    array, else None. A quoted segment ('"0"') is always a key, and on an
    object, mapping or table so is an integer one.
    """
    names = split_config_path(path, quotes, strip)
    raw = split_config_path(path, quotes, strip, raw=True)
    return [
        (name, int(name) if name == text and _ARRAY_INDEX.fullmatch(name) else None)
        for name, text in zip(names, raw)
    ]


def config_name(name: str) -> str:
    """A key as a target path segment writes it (quote_config_segment), for
    the keys a not-found message lists."""
    return quote_config_segment(name)


def array_item(items: list[Node], index: int) -> Node | None:
    """The element of a list at an index that counts from the end when
    negative, or None when it is out of range."""
    return items[index] if -len(items) <= index < len(items) else None


def _count_items(count: int) -> str:
    """'1 item', '2 items'."""
    return f"{count} item" + ("" if count == 1 else "s")


def quote_config_segment(name: str) -> str:
    """One key name as a segment of a JSON, YAML or TOML target path: the
    name itself, or in double quotes (escapes written as JSON does) when
    split_config_path would not read it back as that one name: an empty
    name, one with a dot, one that starts with a quote or has spaces or tabs
    around it, or one with a character that does not print."""
    if (
        name == ""
        or "." in name
        or name[0] in "\"'"
        or name != name.strip(" \t")
        or not name.isprintable()
    ):
        return json.dumps(name, ensure_ascii=False)
    return name


class ConfigEntry(NamedTuple):
    """
    A line of list_symbols for a config file (TreeSitterParser.config_entries):
      - kind: "object", "array" or "key";
      - path: the key path as a target spells it, '' for a top-level array
        (and for every entry while the walk is counting);
      - line: its 1-based line;
      - detail: what follows the line in the output (', 3 items'), or '';
      - parent: the path of the object that holds it, '' at the top level.
    """

    kind: str
    path: str
    line: int
    detail: str
    parent: str


class ConfigWalk:
    """The state a list_symbols consumer shares with a config walker (the
    config_entries generators): once `counting` is set, the walker leaves
    paths and details out of the entries it yields, as only their number
    is wanted."""

    def __init__(self) -> None:
        self.counting = False


def _join_config_path(parent: str, segment: str) -> str:
    return f"{parent}.{segment}" if parent else segment


def _count_label(count: int, noun: str) -> str:
    return f", {count} {noun}" if count == 1 else f", {count} {noun}s"


def _language(package: str, function: str = "language") -> Language:
    """The tree-sitter Language of a grammar package, imported on first use:
    a server that never opens a Ruby file never loads tree_sitter_ruby."""
    factory: Callable[[], object] = getattr(importlib.import_module(package), function)
    return Language(factory())


class TreeSitterParser:
    def __init__(self, filepath: str):
        self.filepath = filepath
        _, self.ext = os.path.splitext(filepath)

        # Each grammar package is imported when the first file of its
        # language is opened (_language).
        if self.ext == ".py":
            self.language = _language("tree_sitter_python")
        elif self.ext in (".js", ".jsx", ".mjs", ".cjs"):
            self.language = _language("tree_sitter_javascript")
        elif self.ext == ".tsx":
            # The plain TypeScript grammar rejects JSX, which would make
            # the save-time syntax check refuse valid .tsx edits.
            self.language = _language("tree_sitter_typescript", "language_tsx")
        elif self.ext in TS_EXTS:
            self.language = _language("tree_sitter_typescript", "language_typescript")
        elif self.ext == ".json":
            self.language = _language("tree_sitter_json")
        elif self.ext in (".yml", ".yaml"):
            self.language = _language("tree_sitter_yaml")
        elif self.ext == ".toml":
            self.language = _language("tree_sitter_toml")
        elif self.ext in C_EXTS:
            # Default .h files to C. Use .hpp/.hxx/.hh for C++ headers.
            self.language = _language("tree_sitter_c")
        elif self.ext in CPP_EXTS:
            self.language = _language("tree_sitter_cpp")
        elif self.ext in RUBY_EXTS:
            self.language = _language("tree_sitter_ruby")
        elif self.ext in GO_EXTS:
            self.language = _language("tree_sitter_go")
        elif self.ext == ".java":
            self.language = _language("tree_sitter_java")
        else:
            raise ValueError(f"Unsupported file extension: {self.ext}")

        self.parser = Parser(self.language)

        with open(filepath, "rb") as f:
            raw = f.read()
        # A UTF-8 byte order mark is not text: tree-sitter would read it as
        # code, Python accepts it only as the very first character, and new
        # lines above the first one would move it into the file. It is taken
        # off here, so that node positions, lines and the syntax check start
        # after it, and the Applier writes it back first (`bom`).
        self.bom = raw.startswith(UTF8_BOM)
        if self.bom:
            raw = raw[len(UTF8_BOM) :]
        # Everything works on LF text internally (node positions, caller
        # snippets, inserted code); the Applier writes the file back with
        # its own `newline` style.
        self.newline = detect_newline(raw)
        # The line break of each line when the file mixes CRLF and LF ones
        # (None when it has one kind): the lines an edit leaves alone keep
        # theirs (Applier._write_text).
        crlf = raw.count(b"\r\n")
        self.line_breaks = None
        if crlf and crlf != raw.count(b"\n"):
            self.line_breaks = [
                "\r\n" if line.endswith(b"\r") else "\n"
                for line in raw.split(b"\n")[:-1]
            ]
        self.source_bytes = raw.replace(b"\r\n", b"\n")
        # A last line without a line break is read as if it had one, so that
        # code added after it starts a line of its own; the Applier leaves
        # the break off again when it writes the file (`final_newline`). An
        # empty file has no last line, and gets one from an edit.
        self.final_newline = not raw or raw.endswith(b"\n")
        if not self.final_newline:
            self.source_bytes += b"\n"
        what = _not_utf8_text(raw)
        try:
            if what is None:
                self.source_code = self.source_bytes.decode("utf-8")
        except UnicodeDecodeError as e:
            what = f"is not UTF-8 text ({e})"
        if what is not None:
            raise ValueError(
                f"{filepath} {what}; ast-editor reads and writes UTF-8 files only. "
                "Convert it to UTF-8, or make this edit with your normal edit tool."
            )
        # A JSON file that has a trailing comma (JSONC) is parsed with those
        # commas masked; one without keeps refusing them, as strict JSON does.
        self.json_trailing_commas = self.ext == ".json" and bool(
            json_trailing_comma_offsets(self.source_bytes)
        )
        self.tree = self.parse(self.source_bytes)

    def parse(self, data: bytes):
        """Parse LF source with this file's grammar: the file itself, or an
        edited version of it for the save-time syntax check. JSON is parsed
        from a copy with its exponent signs masked (mask_json_exponents) and,
        when the file itself has trailing commas (json_trailing_commas), its
        trailing commas (mask_json_trailing_commas). A TypeScript file that
        has a syntax error is parsed again with the import("...") type
        arguments of calls masked (mask_ts_import_type_arguments) and that
        tree is used: it is the one without the false error, and the one with
        the real error where there is one."""
        if self.ext == ".json":
            data = mask_json_exponents(data)
            if self.json_trailing_commas:
                data = mask_json_trailing_commas(data)
        tree = self.parser.parse(data)
        if self.ext in TS_EXTS and tree.root_node.has_error and b"import" in data:
            masked = mask_ts_import_type_arguments(data)
            if masked != data:
                return self.parser.parse(masked)
        return tree

    def target_types(self) -> tuple[list[str], list[str], list[str]]:
        """The node types that a source-file target finds in this language,
        as (containers, functions, other symbols): the parts of a dotted
        target before the last are containers, the last is any of them.
        Empty lists for config files."""
        ext = self.ext
        if ext == ".py":
            return (
                ["class_definition"],
                ["function_definition", "decorated_definition"],
                ["expression_statement"],
            )
        if ext in TS_EXTS:
            return (
                [
                    "class_declaration",
                    "abstract_class_declaration",
                    "interface_declaration",
                    "internal_module",
                    "module",
                ],
                [
                    "function_declaration",
                    "generator_function_declaration",
                    "function_signature",
                    "method_definition",
                    "abstract_method_signature",
                    "arrow_function",
                    "variable_declaration",
                ],
                [
                    "variable_declaration",
                    "lexical_declaration",
                    "enum_declaration",
                    "type_alias_declaration",
                    "public_field_definition",
                ],
            )
        if ext in JS_EXTS:
            return (
                ["class_declaration"],
                [
                    "function_declaration",
                    "generator_function_declaration",
                    "method_definition",
                    "arrow_function",
                    "variable_declaration",
                    "lexical_declaration",
                ],
                ["variable_declaration", "lexical_declaration", "field_definition"],
            )
        if ext in C_EXTS:
            # A typedef of a struct holds its fields (`P.x` of `typedef
            # struct {...} P;`).
            return (
                [
                    "struct_specifier",
                    "union_specifier",
                    "enum_specifier",
                    "type_definition",
                ],
                ["function_definition"],
                [
                    "declaration",
                    "field_declaration",
                    "preproc_def",
                    "preproc_function_def",
                ],
            )
        if ext in CPP_EXTS:
            return (
                [
                    "class_specifier",
                    "struct_specifier",
                    "union_specifier",
                    "enum_specifier",
                    "namespace_definition",
                    "type_definition",
                ],
                ["function_definition"],
                [
                    "declaration",
                    "field_declaration",
                    "alias_declaration",
                    "preproc_def",
                    "preproc_function_def",
                ],
            )
        if ext in RUBY_EXTS:
            return ["class", "module"], ["method", "singleton_method"], ["assignment"]
        if ext in GO_EXTS:
            return (
                ["type_spec"],
                ["function_declaration", "method_declaration"],
                ["const_spec", "var_spec", "type_alias"],
            )
        if ext == ".java":
            return (
                [
                    "class_declaration",
                    "interface_declaration",
                    "enum_declaration",
                    "record_declaration",
                ],
                ["method_declaration", "constructor_declaration"],
                ["field_declaration", "constant_declaration"],
            )
        return [], [], []

    def parse_target(self, target: str) -> Target:
        """
        A source-file target read into its parts (see Target). It may start
        with a keyword, which names a tag or type that shares its name with
        another symbol of its scope: `struct`, `union` or `enum` in C and
        C++, `class` in C++, `type` or `interface` in TS; with a dotted path
        the keyword goes in front of it all, and names the last part's kind
        (`type N.User`, `struct outer.inner`). The path is split at its
        dots, in C, C++ and Java at those outside parentheses
        (`A.m(java.util.List)`), in JS and TS at those outside quotes and
        brackets (`E.'a.b'`, `E.[Symbol.iterator]`, split_member_path). In C, C++ and Java the last part may end
        with parameter types in parentheses, `m(int, String)` (`m()` for
        none, which C's `f(void)` also is), and in C++ with the method
        qualifiers after them (`get(int) const`); the parentheses of
        `operator()` are part of its name, so `A.operator()(int)` gives it
        parameter types (c_parameter_key in C and C++). In C and C++ the
        last part's name may be qualified (`A::B::f`, `A::~A`).
        """
        text = target
        c_family = self.ext in C_EXTS + CPP_EXTS
        keywords: tuple[str, ...] = ()
        if c_family:
            keywords = ("struct", "union", "enum") + (
                ("class",) if self.ext in CPP_EXTS else ()
            )
        elif self.ext in TS_EXTS:
            keywords = ("type", "interface")
        keyword = None
        head = target.split(None, 1)
        if len(head) == 2 and head[0] in keywords:
            keyword, target = head[0], head[1].strip()
        typed = c_family or self.ext == ".java"
        if typed:
            parts = split_top_level(target, ".", "()")
        elif self.ext in JS_EXTS:
            parts = split_member_path(target)
        else:
            parts = target.split(".")
        last, params, qualifiers = parts[-1], None, None
        if typed:
            rest, written = last.rstrip(), None
            mark = _QUALIFIERS_AT_END.search(rest) if self.ext in CPP_EXTS else None
            if mark is not None:
                written = " ".join(re.findall(r"const|volatile|&&|&", mark.group(1)))
                rest = rest[: mark.start() + 1]
            opening = self._opening_paren(rest)
            if opening is not None and not (
                c_family and re.search(r"\boperator\s*$", rest[:opening])
            ):
                key = c_parameter_key if c_family else parameter_key
                types = [key(t) for t in split_top_level(rest[opening + 1 : -1], ",")]
                if types == [""] or (c_family and types == ["void"]):
                    types = []
                last, params, qualifiers = (
                    rest[:opening].rstrip(),
                    tuple(types),
                    written,
                )
        parts[-1] = last
        names = split_cpp_name(last) if c_family else (last,)
        return Target(text, keyword, parts, names, params, qualifiers)

    @staticmethod
    def _opening_paren(text: str) -> int | None:
        """The index of the `(` that the `)` ending `text` closes, or None."""
        if not text.endswith(")"):
            return None
        depth = 0
        for i in range(len(text) - 1, -1, -1):
            if text[i] == ")":
                depth += 1
            elif text[i] == "(":
                depth -= 1
                if depth == 0:
                    return i
        return None

    def target_leaf(self, target: str) -> str:
        """The name that a source-file target's last part declares, without
        its keyword, parameter types and C++ qualification: `m` of
        `A.m(int)`, `stat` of `struct stat`, `g` of `A::g`."""
        return self.parse_target(target).names[-1]

    def find_node_by_name(self, target_name: str) -> Node | None:
        """
        Locates an AST node by its semantic name.
        Supports dotted paths:
          - Class.method: descend into class body.
          - Go: Struct.Method (via receiver), or Var.Field for func_literals
            stored in composite-literal fields (`cmd.RunE`).
          - JS/TS: Var.Field for arrow_function / function_expression values
            of object-literal properties (`app.handler`).
          - Python and JS/TS: function.nested for a function nested in a
            function, method or `const` (`process.save`, `A.m.inner`,
            `layer.loadInstanceState`), searched when no class path finds
            the target (_search_tree_dotted). A bare name that several
            nested functions share, and no symbol of the top level, is
            refused (_refuse_nested_ambiguity).
        JS/TS exported declarations are found by their own names (the
        declaration inside the export statement is returned); an anonymous
        `export default function/class` is named `default`. Generator
        functions, TS abstract classes and their abstract methods, enums,
        type aliases, namespaces and functions declared without a body
        (`declare function f(): void;`) are found like other declarations,
        a `const`/`let`/`var` by the name it declares (the whole
        declaration is returned; js_bound_function gets the function bound
        to it), and a class field by its name (`A.x`, `A.#y`).
        C/C++ variables, fields, typedefs, `using` aliases, macros, function
        prototypes and methods declared in their class are found as well,
        by every name a declaration declares (`b` of `int a, *b;`, the whole
        declaration being returned), destructors as `~A` and operators as
        c_name writes them (`operator==`, `operator bool`), and a C++
        definition outside its class by its qualified name (`A::g`,
        `A::B::f`) or the end of it (`g`, `B::f`); so are Java fields and Go
        type aliases and every name of a Go `var`/`const` spec.
        The last part of a C, C++ or Java target may name a function by its
        parameter types (`A.m(int, String)`, `A::A()`, C++ `A.get(int)
        const`), and a C/C++ or TS target may start with a keyword that
        names a tag or type sharing its name with another symbol (`struct
        stat`, `type User`), see parse_target. Of the declarations of the
        name in its scope, select picks the target: a definition rather
        than its forward declaration, prototype, `extern` declaration, TS
        overload signature or Python @overload stub, and refuses a name
        that C++ or Java overloads with an ApplierError naming each
        overload's target.
        In JSON, YAML and TOML files the target is a key path followed from
        the top level, a segment in double quotes (in TOML also single
        quotes) being one key with any dots in it (split_config_path), and
        the key's value node is returned (see _search_json_dotted,
        find_yaml_pair and toml_pair); a YAML key with no value has none.
        """
        if self.ext == ".json":
            return self._search_json_dotted(self.tree.root_node, target_name)
        if self.ext in (".yml", ".yaml"):
            return self._search_yaml_dotted(self.tree.root_node, target_name)
        if self.ext == ".toml":
            return self._search_toml_dotted(self.tree.root_node, target_name)
        class_types, func_types, var_types = self.target_types()
        if not class_types:
            return None
        target = self.parse_target(target_name)
        if target.keyword is None and target.params is None and len(target.parts) == 2:
            first, second = target.parts
            if self.ext in JS_EXTS:
                # A closure in an object literal (`app.handler`).
                closure = self._find_js_closure_by_var(first, second)
                if closure is not None:
                    return closure
            elif self.ext in GO_EXTS:
                # A receiver-based method (Cache.Get), or a func_literal
                # stored in a composite-literal field (stdioCmd.RunE).
                found = self._find_go_method_by_receiver(first, second)
                if found is None:
                    found = self._find_go_closure_in_var(first, second)
                if found is not None:
                    return found
        node = self._search_tree_dotted(
            self.tree.root_node,
            target,
            class_types,
            class_types + func_types + var_types,
            functions=True,
        )
        if (
            node is not None
            and len(target.parts) == 1
            and target.keyword is None
            and target.params is None
        ):
            self._refuse_nested_ambiguity(node, target.names[-1])
        return node

    def find_container(self, target_name: str) -> Node | None:
        """
        The class, struct, interface, namespace or module that add_method and
        add_field add to for `target_name`, or None: the target found among
        the containers of its scope only (the first of target_types), so
        that a name a struct shares with a function or variable (`struct
        stat` and `int stat(...)`, a TS interface and a function of its
        name) is the struct. A C/C++ typedef of a struct declared apart
        (`typedef struct Node Node;`) gives that struct (`struct Node`).
        """
        class_types = self.target_types()[0]
        if not class_types:
            return None
        root = self.tree.root_node
        target = self.parse_target(target_name)
        node = self._search_tree_dotted(root, target, class_types, class_types)
        spec = (
            node.child_by_field_name("type")
            if node is not None and node.type == "type_definition"
            else None
        )
        tag = (
            spec.child_by_field_name("name")
            if spec is not None and spec.type in _C_TAG_KEYWORDS
            else None
        )
        if (
            tag is not None
            and spec is not None
            and spec.child_by_field_name("body") is None
        ):
            name = self.node_text(tag)
            keyword = _C_TAG_KEYWORDS[spec.type]
            tagged = target._replace(
                keyword=keyword, parts=target.parts[:-1] + [name], names=(name,)
            )
            node = (
                self._search_tree_dotted(root, tagged, class_types, class_types) or node
            )
        return node

    def _search_tree_dotted(
        self,
        root: Node,
        target: Target,
        class_types: list[str],
        types: list[str],
        functions: bool = False,
    ) -> Node | None:
        """
        The node for the dotted `target` under `root`: each part but the last
        a container (class_types) found in the ones before it, the last the
        symbol of any of the `types` that select picks among the declarations
        of its name in their scope (candidates). A C++ or TS namespace opened
        more than once in its scope, and a TS namespace merged with the class,
        function or enum of its name, are one container that holds the members
        of all of their blocks (merged_containers), a declaration in one of
        the blocks being found before one nested deeper in another (a
        member of a class there). Of several containers of
        one name (a struct and a typedef of its name, a Ruby class reopened),
        the first of the lowest definition_rank is searched first, then the
        others, so that the members of each are found.
        With `functions`, a target that no class path finds is searched again
        in Python and JS/TS with the functions among its containers, so that
        a nested function (`process.save`, `A.m.inner`) and a function in a
        const bound to a call (`layer.loadInstanceState`) are found
        (scope_types). add_method and add_field leave it off: their
        containers are classes.
        """
        node = self._search_from([root], target, 0, class_types, types, class_types)
        if node is None and functions and len(target.parts) > 1:
            scopes = self.scope_types(class_types)
            if scopes != class_types:
                node = self._search_from([root], target, 0, class_types, types, scopes)
        return node

    def scope_types(self, class_types: list[str]) -> list[str]:
        """The node types of the declarations that hold nested functions, as
        a dotted target's containers: the class_types and, in Python and
        JS/TS, the functions with a body, the `const`/`let`/`var` that may
        bind one (`const f = () => {}`, `const layer = Layer.effect(...)`)
        and the class fields (`handler = () => {}`). The class_types alone
        elsewhere."""
        if self.ext == ".py":
            return class_types + ["function_definition", "decorated_definition"]
        if self.ext in JS_EXTS:
            return class_types + [
                "function_declaration",
                "generator_function_declaration",
                "method_definition",
                "arrow_function",
                "lexical_declaration",
                "variable_declaration",
                "public_field_definition",
                "field_definition",
            ]
        return class_types

    def _search_from(
        self,
        containers: list[Node],
        target: Target,
        i: int,
        class_types: list[str],
        types: list[str],
        scopes: list[str],
    ) -> Node | None:
        """_search_tree_dotted from part i of `target` on, in `containers`;
        a part before the last is a declaration of one of the `scopes`."""
        if i == len(target.parts) - 1:
            found = [
                c
                for container in containers
                for c in self.candidates(container, target.names[-1], types)
            ]
            if len(containers) > 1:
                # The blocks of a namespace opened again: a declaration in
                # one of them, rather than one nested deeper in another.
                scopes_of = containers + [
                    block.child_by_field_name("body") for block in containers
                ]
                own = [c for c in found if self._scope(c.node) in scopes_of]
                found = own or found
            if scopes is not class_types:
                # Function scopes: the target names every level of the path
                # the declaration is listed under, and no two closures of
                # one const's callbacks are one target.
                found = [c for c in found if self._on_path(c.node, target)]
                if found:
                    self._refuse_closure_ambiguity(
                        containers, target, i, class_types, types, scopes
                    )
            return self.select(found, target)
        if scopes is not class_types:
            self._refuse_closure_ambiguity(
                containers, target, i, class_types, types, scopes
            )
        part = target.parts[i]
        found = [
            c
            for container in containers
            for c in self.candidates(container, part, scopes)
            if self._holds_functions(c.node, part, class_types)
        ]
        searched: list[Node] = []
        for candidate in sorted(found, key=lambda c: (c.rank, c.node.start_byte)):
            if candidate.node in searched:
                continue
            blocks = self.merged_containers(candidate.node, part, class_types)
            searched.extend(blocks)
            blocks = [self._inner(block, part) for block in blocks]
            node = self._search_from(blocks, target, i + 1, class_types, types, scopes)
            if node is not None:
                return node
        return None

    def _on_path(self, node: Node, target: Target) -> bool:
        """Whether the dotted `target` names every scope that holds `node`
        (scope_path), so that `process.save` is not the `save` of
        `process.helper`. True for a node that an anonymous function holds,
        which no target lists."""
        found = self.scope_path(self._definition(node))
        return found is None or ".".join(found[0]) == ".".join(target.parts[:-1])

    def _refuse_closure_ambiguity(
        self,
        containers: list[Node],
        target: Target,
        i: int,
        class_types: list[str],
        types: list[str],
        scopes: list[str],
    ) -> None:
        """Refuse a dotted target that two callbacks of one call-initialized
        `const` both reach a declaration by from part i on (`reg.helper` or
        `reg.helper.x` of `const reg = register(() => {...}, () => {...})`),
        which list_symbols lists twice: the target names no one of them."""
        for container in containers:
            value = (
                container.child_by_field_name("value")
                if container.type == "variable_declarator"
                else None
            )
            if value is None:
                continue
            functions = self.call_functions(value)
            if len(functions) < 2:
                continue
            lines = []
            for function in functions:
                if i == len(target.parts) - 1:
                    nodes = [
                        c.node
                        for c in self.candidates(function, target.names[-1], types)
                        if self._on_path(c.node, target)
                    ]
                    hit = nodes[0] if nodes else None
                else:
                    hit = self._search_from(
                        [function], target, i, class_types, types, scopes
                    )
                if hit is not None:
                    lines.append(str(hit.start_point[0] + 1))
            if len(lines) > 1:
                shown = ", ".join(lines[:-1]) + " and " + lines[-1]
                raise ApplierError(
                    f"'{'.'.join(target.parts)}' is declared in several callbacks "
                    f"(lines {shown}): edit the one you mean with your normal edit "
                    "tool, or rewrite the const with replace_function"
                )

    def _holds_functions(self, node: Node, name: str, class_types: list[str]) -> bool:
        """Whether the declaration `node` of `name` may be a container of a
        dotted target: a class or other class_types declaration, or one that
        binds a function (bound_functions). A `const` or class field of an
        object, array or plain value is not: its members are keys, not
        nested functions (`CONFIG.port`), and a local of a method must not
        answer for it."""
        if node.type in class_types or node.type not in (
            "lexical_declaration",
            "variable_declaration",
            "public_field_definition",
            "field_definition",
        ):
            return True
        return bool(self.bound_functions(node, name))

    def _inner(self, node: Node, name: str) -> Node:
        """The node that holds the nested functions of `node`, the container
        that the part `name` of a dotted target found: the function_definition
        inside a Python decorated_definition, which must not find itself, and
        the variable_declarator of `name` in a JS/TS `const`/`let`/`var`,
        which may declare others (`a = f(() => {}), b = g(() => {})`);
        else `node`."""
        node = self._definition(node)
        if node.type in ("lexical_declaration", "variable_declaration"):
            return next(
                (
                    c
                    for c in node.named_children
                    if c.type == "variable_declarator"
                    and (declared := c.child_by_field_name("name")) is not None
                    and self.node_text(declared) == name
                ),
                node,
            )
        return node

    @staticmethod
    def _definition(node: Node) -> Node:
        """The function_definition inside a Python decorated_definition, else
        `node`."""
        if node.type == "decorated_definition":
            return next(
                (c for c in node.named_children if c.type == "function_definition"),
                node,
            )
        return node

    def merged_containers(
        self, found: Node, name: str, class_types: list[str]
    ) -> list[Node]:
        """
        `found`, the container that one part of a dotted target names, with
        the other declarations of `name` in its scope that are one container
        with it, in document order, when one of them is a namespace: the
        blocks of a C++ or TS namespace opened again (`namespace n {...}`
        twice), and in TS a namespace merged with the class, function or enum
        of its name. Else [found].
        """
        if self.ext not in CPP_EXTS + TS_EXTS:
            return [found]
        scope = self._scope(found)
        if scope is None:
            return [found]
        merged, stack = [], list(scope.named_children)
        while stack:
            curr = stack.pop()
            if curr.type in _SCOPE_WRAPPERS + ("expression_statement",) or (
                curr.type == "declaration_list"
                and curr.parent is not None
                and curr.parent.type == "linkage_specification"
            ):
                stack.extend(curr.named_children)
            elif (
                curr.type
                in tuple(class_types) + ("function_declaration", "enum_declaration")
                and self._scope(curr) == scope
                and self.declared_name(curr, name) is not None
            ):
                merged.append(curr)
        if found not in merged or not any(node.type in NAMESPACES for node in merged):
            return [found]
        return sorted(merged, key=lambda node: node.start_byte)

    def _extract_c_function_name(self, func_node: Node) -> Node | None:
        """
        For C/C++ function_definition nodes, the name is nested inside the declarator chain:
        function_definition -> declarator (function_declarator) -> declarator (identifier/field_identifier/qualified_identifier)
        Handles pointer/reference declarators, qualified names (Class::method)
        and C++ explicit specializations (`template <> int id<int>(int)`),
        which are named for the template they specialize (`id`). See
        c_declarator_name.
        """
        return self.c_declarator_name(func_node.child_by_field_name("declarator"))

    def c_declarator_name(self, declarator: Node | None) -> Node | None:
        """
        The node that names what a C/C++ declarator declares (one of
        _C_NAMES), found through the declarators around it (`*p`, `&r`,
        `a[3]`, `f(int)`, `(*fp)(int)`, `x = 1`), a qualified name (the `f`
        of `A::f`, the `~A` of `A::~A`) and a template's arguments (the `id`
        of `id<int>`), or None.
        """
        while declarator is not None:
            if declarator.type in _C_NAMES:
                return declarator
            if declarator.type in ("qualified_identifier", "template_function"):
                declarator = declarator.child_by_field_name("name")
                continue
            inner = declarator.child_by_field_name("declarator")
            if inner is None and declarator.type.endswith("declarator"):
                # `&r`, `(*fp)` and `x [[maybe_unused]]` hold theirs unnamed.
                inner = next(
                    (
                        c
                        for c in declarator.named_children
                        if c.type.endswith("declarator")
                        or c.type
                        in _C_NAMES + ("qualified_identifier", "template_function")
                    ),
                    None,
                )
            declarator = inner
        return None

    def c_declared_names(self, node: Node) -> list[Node]:
        """
        The nodes naming what a C/C++ node declares, in order: a function
        definition's name, a class, struct, union, enum or namespace name
        (a type without a body only when it stands alone, `struct S;`, not
        where it is just used, `struct S *p;`), a `using` alias or macro
        name, and the names of the declarators of a declaration, field or
        typedef (`a` and `b` of `int a, *b;`, `x` and `y` of a C++ `auto [x,
        y] = p;`).
        """
        if node.type == "function_definition":
            name = self._extract_c_function_name(node)
            return [name] if name is not None else []
        if node.type in C_TYPE_SPECIFIERS + (
            "namespace_definition",
            "alias_declaration",
            "preproc_def",
            "preproc_function_def",
        ):
            name = node.child_by_field_name("name")
            if name is None or (
                node.type in C_TYPE_SPECIFIERS and not self.c_declares_type(node)
            ):
                return []
            return [name]
        if node.type in ("declaration", "field_declaration", "type_definition"):
            names = []
            for declarator in node.children_by_field_name("declarator"):
                binding = declarator
                while binding is not None and binding.type in (
                    "init_declarator",
                    "reference_declarator",
                ):
                    binding = binding.child_by_field_name("declarator") or next(
                        (
                            c
                            for c in binding.named_children
                            if c.type.endswith("declarator")
                        ),
                        None,
                    )
                if (
                    binding is not None
                    and binding.type == "structured_binding_declarator"
                ):
                    # `auto [x, y] = p;`
                    names.extend(
                        c for c in binding.named_children if c.type == "identifier"
                    )
                    continue
                name = self.c_declarator_name(declarator)
                if name is not None:
                    names.append(name)
            return names
        return []

    @staticmethod
    def c_declares_type(node: Node) -> bool:
        """Whether a C/C++ class, struct, union or enum node declares its
        type: it has a body, or stands alone as a forward declaration
        (`struct S;`, `class B;` in a class, `template <class T> class X;`).
        Without a body, the type of a declaration, parameter or cast only
        refers to it (`struct S *p;`)."""
        if node.child_by_field_name("body") is not None:
            return True
        parent = node.parent
        if parent is None or parent.child_by_field_name("declarator") is not None:
            return False
        return parent.type in (
            "translation_unit",
            "declaration_list",
            "field_declaration_list",
            "field_declaration",
            "declaration",
            "template_declaration",
            "linkage_specification",
            "preproc_if",
            "preproc_ifdef",
            "preproc_else",
            "preproc_elif",
            "preproc_elifdef",
        )

    def c_declares_function(self, name: Node) -> bool:
        """Whether the declarator that `name` names (c_declarator_name)
        declares a function: a prototype `int f(int);`, a method declared in
        its class, a conversion operator. A pointer to a function (`int
        (*fp)(int);`) is a variable."""
        if name.type == "operator_cast":
            return True
        parent = name.parent
        while parent is not None and parent.type in (
            "qualified_identifier",
            "template_function",
        ):
            parent = parent.parent
        return parent is not None and parent.type == "function_declarator"

    def symbol_name(self, name: Node) -> str:
        """The name a name node gives its symbol as a target: its text, a
        C++ destructor or operator name written as c_name writes it, and a
        conversion operator without its parameters (`operator bool`)."""
        if self.ext not in C_EXTS + CPP_EXTS or name.type not in (
            "destructor_name",
            "operator_name",
            "operator_cast",
        ):
            return self.node_text(name)
        end = name.end_byte
        if name.type == "operator_cast":
            stack = [name]
            while stack:
                node = stack.pop()
                if node.type == "parameter_list":
                    end = node.start_byte
                    break
                stack.extend(reversed(node.named_children))
        return c_name(self.source_bytes[name.start_byte : end].decode("utf-8"))

    def declared_names(self, node: Node) -> list[Node]:
        """
        The nodes naming what `node`, a node of a type that targets find,
        declares, in order: its name field (a JS class field's `property`);
        in C/C++ the names c_declared_names finds; a Python or Ruby
        assignment's left side;
        every name of a Go `var`/`const` spec (`a, b = 1, 2`); and the
        declarators of a JS/TS `const`/`let`/`var` or a Java field (`int x,
        y;`).
        """
        if self.ext in C_EXTS + CPP_EXTS:
            return self.c_declared_names(node)
        if node.type in ("const_spec", "var_spec") and self.ext in GO_EXTS:
            return [
                c for c in node.children_by_field_name("name") if c.type == "identifier"
            ]
        # A JS class field names itself in its `property`, a TS one in `name`.
        name = node.child_by_field_name(
            "property" if node.type == "field_definition" else "name"
        )
        if name is not None:
            return [name]
        if node.type == "expression_statement":
            assignment = node.named_children[0] if node.named_children else None
            if assignment is not None and assignment.type == "assignment":
                return assignment.named_children[:1]
            return []
        if node.type == "assignment" and self.ext in RUBY_EXTS:
            first = node.named_children[0] if node.named_children else None
            return (
                [first]
                if first is not None and first.type in ("constant", "identifier")
                else []
            )
        if node.type in (
            "variable_declaration",
            "lexical_declaration",
            "field_declaration",
            "constant_declaration",
        ):
            names = (
                c.child_by_field_name("name")
                for c in node.named_children
                if c.type == "variable_declarator"
            )
            return [name for name in names if name is not None]
        return []

    def declared_name(self, node: Node, name: str) -> Node | None:
        """The node of declared_names(node) that names `name` (a C/C++
        destructor or operator name compared as c_name writes it), or
        None. A C++ class or namespace named with its scope (`struct A::B
        {...}`, `namespace a::b {}`) names both its whole name and its last
        one (`A::B` and `B`)."""
        if self.ext in C_EXTS + CPP_EXTS and name.lstrip().startswith(
            ("~", "operator")
        ):
            name = c_name(name)
        for n in self.declared_names(node):
            text = self.symbol_name(n)
            if text == name or (
                n.type in _QUALIFIED_NAMES and split_cpp_name(text)[-1] == name
            ):
                return n
        return None

    def definition_rank(self, node: Node, name: Node) -> int:
        """
        How `node`, found for the name node `name`, ranks among the
        declarations of one symbol in one scope, the lowest being the target
        (select): 0 for a definition with a body (a C/C++ function, class,
        struct, union, enum or namespace) and for any symbol outside C, C++,
        TS and Python; 1 for another definition (a C/C++ variable, field,
        typedef, `using` alias or macro, which a struct of its name is
        searched before as a container, and a TS namespace, which merges
        with the class, function or enum of its name); 2 for a declaration
        that only announces a definition: a C/C++ forward declaration
        (`struct S;`), a prototype or a method declared in its class, an
        `extern` variable without a value, a TS overload signature or
        function declared without a body (`declare function f(): void;`)
        and a Python @overload stub (python_overload).
        """
        if self.ext in TS_EXTS:
            if node.type in NAMESPACES:
                return 1
            return 2 if node.type == "function_signature" else 0
        if self.ext == ".py":
            return 2 if self.python_overload(node) else 0
        if self.ext not in C_EXTS + CPP_EXTS:
            return 0
        if node.type in C_TYPE_SPECIFIERS:
            return 0 if node.child_by_field_name("body") is not None else 2
        if node.type in ("function_definition", "namespace_definition"):
            return 0
        if node.type in ("declaration", "field_declaration"):
            if self.c_declares_function(name):
                return 2
            extern = any(
                c.type == "storage_class_specifier" and self.node_text(c) == "extern"
                for c in node.children
            )
            valued = name
            while (
                valued is not None
                and valued != node
                and valued.type != "init_declarator"
            ):
                valued = valued.parent
            if extern and valued is not None and valued.type != "init_declarator":
                return 2
        return 1

    @staticmethod
    def _scope(node: Node) -> Node | None:
        """The node whose scope `node` declares its name in: its parent,
        past the wrappers in _SCOPE_WRAPPERS, the block of an `extern "C"
        { ... }` and the expression statement the grammar makes of a TS
        `namespace N { ... }`."""
        parent = node.parent
        while (
            parent is not None
            and parent.parent is not None
            and (
                parent.type in _SCOPE_WRAPPERS
                or (
                    parent.type == "declaration_list"
                    and parent.parent.type == "linkage_specification"
                )
                or (parent.type == "expression_statement" and node.type in NAMESPACES)
            )
        ):
            parent = parent.parent
        return parent

    @staticmethod
    def _c_local(node: Node) -> bool:
        """Whether a C/C++ declaration, field, typedef or `using` alias is
        local to a function: inside a body (`int i;`, `for (int i = 0;
        ...)`) before any class or namespace (the fields of a struct defined
        in a function are its own). Macros, functions and types are never
        local."""
        if node.type not in (
            "declaration",
            "field_declaration",
            "type_definition",
            "alias_declaration",
        ):
            return False
        parent = node.parent
        while parent is not None:
            if parent.type == "compound_statement":
                return True
            if parent.type in (
                "field_declaration_list",
                "declaration_list",
                "translation_unit",
            ):
                return False
            parent = parent.parent
        return False

    def candidates(
        self, node: Node, name: str, valid_types: list[str]
    ) -> list[Candidate]:
        """
        The declarations of `name` of the valid_types below `node`, in one
        scope: that of the first one found breadth first, its other
        declarations being found wherever a preprocessor conditional or TS
        `namespace` statement puts them in it (scope_candidates). Only below
        `node`: the container must not match itself, or a Java constructor
        target such as `LRUCache.LRUCache` would find the class. The
        variables and types a C/C++ function declares are its own, no
        targets (_c_local). An anonymous `export default function/class` is
        the one declaration of `default`.
        """
        queue = list(node.named_children)
        while queue:
            curr = queue.pop(0)
            if name == "default" and curr.type == "export_statement":
                value = self.anonymous_default_export(curr)
                if (
                    value is not None
                    and DEFAULT_EXPORT_KINDS[value.type] in valid_types
                ):
                    return [
                        Candidate(
                            value, ("default",), None, None, False, None, None, "", 0
                        )
                    ]
            for match in self._declarations_in(curr, valid_types, name):
                # match[0] lies below `node`, so it has a parent.
                scope = self._scope(match[0])
                assert scope is not None
                found = self.scope_candidates([scope], name, valid_types)
                if not any(c.node == match[0] for c in found):
                    found.append(self.candidate(*match))
                return found
            if curr.type == "decorated_definition":
                # A decorated Python function is found as its decorated_definition.
                curr = next(
                    (c for c in curr.named_children if c.type == "function_definition"),
                    curr,
                )
            queue.extend(curr.named_children)
        return []

    def _declarations_in(
        self, node: Node, valid_types: list[str], name: str | None
    ) -> list[tuple[Node, Node]]:
        """(node, name node) for each name that `node`, of one of the
        valid_types, declares (only `name`, when it is given), a decorated
        Python function by its function's name, so that the edits take its
        decorators too; [] for any other node and for a C/C++ function's own
        variables and types (_c_local)."""
        if node.type not in valid_types:
            return []
        inner = node
        if node.type == "decorated_definition":
            inner = next(
                (c for c in node.named_children if c.type == "function_definition"),
                node,
            )
        if self.ext in C_EXTS + CPP_EXTS and self._c_local(inner):
            return []
        if name is None:
            return [(node, declared) for declared in self.declared_names(inner)]
        declared = self.declared_name(inner, name)
        return [(node, declared)] if declared is not None else []

    def scope_candidates(
        self, scopes: list[Node], name: str, valid_types: list[str]
    ) -> list[Candidate]:
        """The declarations of `name` of the valid_types that `scopes`
        declare it in, in document order (scope_declarations), however the
        name is spaced (`operator ==`)."""
        groups = self.scope_declarations(scopes, valid_types, name).values()
        return sorted(
            (c for group in groups for c in group), key=lambda c: c.node.start_byte
        )

    def scope_declarations(
        self, scopes: list[Node], valid_types: list[str], name: str | None = None
    ) -> dict[str, list[Candidate]]:
        """
        The declarations of the valid_types that `scopes` declare names in
        (_scope), by the name they declare (symbol_name), each list in
        document order; only those of `name` when it is given. They are the
        scopes' children and what the wrappers among them hold
        (_SCOPE_WRAPPERS, the block of an `extern "C" { ... }`, a TS
        `namespace` statement). One pass gives list_symbols the
        declarations of every name of a container.
        """
        found: dict[str, list[Candidate]] = {}
        for scope in scopes:
            queue = list(scope.named_children)
            while queue:
                curr = queue.pop(0)
                for node, declared in self._declarations_in(curr, valid_types, name):
                    if self._scope(node) == scope:
                        found.setdefault(self.symbol_name(declared), []).append(
                            self.candidate(node, declared)
                        )
                if curr.type in _SCOPE_WRAPPERS + ("expression_statement",) or (
                    curr.type == "declaration_list"
                    and curr.parent is not None
                    and curr.parent.type == "linkage_specification"
                ):
                    queue.extend(curr.named_children)
        for group in found.values():
            group.sort(key=lambda c: c.node.start_byte)
        return found

    def candidate(self, node: Node, name: Node) -> Candidate:
        """`node`, a declaration found for its name node `name`, as select
        weighs it (see Candidate)."""
        c_family = self.ext in C_EXTS + CPP_EXTS
        keyword = unit = None
        if c_family:
            keyword = _C_TAG_KEYWORDS.get(node.type)
            parent = node.parent
            if (
                keyword is not None
                and parent is not None
                and parent.type
                in ("type_definition", "declaration", "field_declaration")
                and parent.child_by_field_name("type") == node
            ):
                unit = parent
        elif self.ext in TS_EXTS:
            keyword = _TS_TYPE_KEYWORDS.get(node.type)
        function, params, key, qualifiers = False, None, None, ""
        if c_family and (
            node.type == "function_definition"
            or (
                node.type in ("declaration", "field_declaration")
                and self.c_declares_function(name)
            )
        ):
            function = True
            params, qualifiers = self._c_parameters(name)
        elif self.ext == ".java" and node.type in (
            "method_declaration",
            "constructor_declaration",
        ):
            function = True
            params = self._java_parameters(node.child_by_field_name("parameters"))
        if params is not None:
            key = tuple(
                (c_parameter_key if c_family else parameter_key)(text)
                for text in params
            )
        return Candidate(
            node,
            self.qualified_name(name),
            keyword,
            unit,
            function,
            params,
            key,
            qualifiers,
            self.definition_rank(node, name),
        )

    def qualified_name(self, name: Node) -> tuple[str, ...]:
        """The name a name node gives its symbol, as a tuple: in C++ after the
        scopes it is qualified with (('A', 'B', 'f') for `int A::B::f()`, a
        template's without its arguments, ('Box', 'get') for `Box<T>::get`,
        and ('A', 'B') for `struct A::B {...}` and `namespace A::B {}`), else
        (symbol_name(name),)."""
        if self.ext in CPP_EXTS and name.type in _QUALIFIED_NAMES:
            return split_cpp_name(self.symbol_name(name))
        names = [self.symbol_name(name)]
        if self.ext in CPP_EXTS:
            child, parent = name, name.parent
            while parent is not None and parent.type in (
                "qualified_identifier",
                "template_function",
            ):
                scope = parent.child_by_field_name("scope")
                if (
                    parent.type == "qualified_identifier"
                    and scope is not None
                    and scope != child
                ):
                    if scope.type == "template_type":
                        scope = scope.child_by_field_name("name") or scope
                    names.insert(0, self.node_text(scope))
                child, parent = parent, parent.parent
        return tuple(names)

    def _c_parameters(self, name: Node) -> tuple[tuple[str, ...], str]:
        """The parameter types of the C/C++ function that the name node `name`
        names, as parameter_display shows them without names, defaults and
        attributes (_c_parameter_names; a lone `void` being none, `...`
        itself), and its method qualifiers (`const`, `&&`) or ''."""
        declarator = name.parent
        while declarator is not None and declarator.type in (
            "qualified_identifier",
            "template_function",
        ):
            declarator = declarator.parent
        if name.type == "operator_cast":
            # `operator bool() const` holds its own parameters.
            declarator = next(
                (
                    c
                    for c in name.named_children
                    if c.type == "abstract_function_declarator"
                ),
                None,
            )
        params = (
            declarator.child_by_field_name("parameters")
            if declarator is not None
            else None
        )
        if declarator is None or params is None:
            return (), ""
        shown = []
        for child in params.children:
            if child.type in ("(", ")", ",") or "comment" in child.type:
                continue
            if child.type in ("...", "variadic_parameter"):
                shown.append("...")
                continue
            end = child.end_byte
            if child.type == "optional_parameter_declaration":
                # Without its default value (`int n = 1`).
                end = next((c.start_byte for c in child.children if c.type == "="), end)
            shown.append(
                parameter_display(
                    self._text_without(
                        child.start_byte, end, self._c_parameter_names(child)
                    )
                )
            )
        if shown == ["void"]:
            shown = []
        qualifiers = " ".join(
            self.node_text(c)
            for c in declarator.children
            if c.type in _CPP_METHOD_QUALIFIERS
        )
        return tuple(shown), qualifiers

    def _c_parameter_names(self, param: Node) -> list[Node]:
        """The nodes that a C/C++ parameter's type is shown without
        (_c_parameters): its name, its attributes (`[[maybe_unused]]`,
        `__attribute__((unused))`) and those of the parameters of a function
        type it has (`x` of `int (*cb)(int x)`)."""
        found = [self.c_declarator_name(param.child_by_field_name("declarator"))]
        stack = [param]
        while stack:
            node = stack.pop()
            for child in node.named_children:
                if child.type in ("attribute_declaration", "attribute_specifier"):
                    found.append(child)
                    continue
                if node.type == "parameter_list" and child.type in (
                    "parameter_declaration",
                    "optional_parameter_declaration",
                ):
                    found.append(
                        self.c_declarator_name(child.child_by_field_name("declarator"))
                    )
                stack.append(child)
        return [n for n in found if n is not None]

    def _java_parameters(self, params: Node | None) -> tuple[str, ...]:
        """The parameter types of a Java method or constructor whose
        formal_parameters are `params`, as parameter_display shows them:
        without modifiers and annotations (`final`, `@NonNull`), a varargs
        one as `String...`, an array as `int[]` either way it is written."""
        shown = []
        for child in params.named_children if params is not None else []:
            if child.type not in ("formal_parameter", "spread_parameter"):
                continue
            start = next(
                (c.start_byte for c in child.named_children if c.type != "modifiers"),
                child.start_byte,
            )
            own = child.child_by_field_name("name")
            if child.type == "spread_parameter":
                declarator = next(
                    (
                        c
                        for c in child.named_children
                        if c.type == "variable_declarator"
                    ),
                    None,
                )
                own = (
                    declarator.child_by_field_name("name")
                    if declarator is not None
                    else None
                )
            shown.append(
                parameter_display(self._text_without(start, child.end_byte, own))
            )
        return tuple(shown)

    def _text_without(self, start: int, end: int, nodes) -> str:
        """The source from byte start to end, with a space for each of
        `nodes` (a node or a list of them, such as a parameter's name and
        attributes) that lies inside."""
        src = self.source_bytes
        if not isinstance(nodes, list):
            nodes = [nodes]
        parts, pos = [], start
        for node in sorted(
            (n for n in nodes if n is not None), key=lambda n: n.start_byte
        ):
            if node.start_byte < pos or node.end_byte > end:
                continue
            parts.append(src[pos : node.start_byte] + b" ")
            pos = node.end_byte
        parts.append(src[pos:end])
        return b"".join(parts).decode("utf-8")

    def select(self, found: list[Candidate], target: Target) -> Node | None:
        """
        The node that the last part of `target` names among `found`, the
        declarations of its name in one scope (candidates), or None:
          - Its names: a declaration of that qualified name, or in C++, when
            there is none, one whose qualified name ends with them (`f` and
            `B::f` find `int A::B::f()`).
          - A keyword (`struct stat`, `type User`) names a C/C++ tag or TS type
            alias or interface written with it. Without one, a tag or TS type
            that shares its name with another kind of declaration (a function,
            variable or typedef, a TS value) is not named, unless that is the
            typedef or declaration it is the type of (`typedef struct N {...}
            N;` is one symbol).
          - In C, C++ and Java, parameter types (`m(int)`) name a function with
            those types, and C++ qualifiers (`get(int) const`) one with those;
            without qualifiers, of overloads that differ in them only, the one
            with none. Without parameter types, a name that functions share
            with a variable, field, macro or type names the latter (Java's
            `int x;` and `int x()`). A keyword target has no parameter types
            (`struct A(int)` names nothing).
          - In JS and TS, a name that a function or method shares with data
            names the function (`static run = false;` and `run() {}`, `var f`
            and `function f`).
        In C++ and Java, functions whose parameter types or qualifiers differ
        are several symbols, as are symbols of different qualified names (`A::g`
        and `B::g` for `g`), and a target that names several is refused,
        naming each by the target that finds it (_refuse_several). Of the
        declarations of one symbol the target is the first of the lowest
        definition_rank: a definition rather than its forward declaration,
        prototype, overload signatures or @overload stubs, then one in fewer
        C/C++ preprocessor conditionals (_conditional_depth: a definition
        outside them rather than one in `#if 0`), and of alternatives in
        `#ifdef` branches the first.
        """
        names = target.names
        match = [c for c in found if c.names == names]
        if not match and self.ext in CPP_EXTS:
            match = [
                c
                for c in found
                if len(c.names) > len(names) and c.names[-len(names) :] == names
            ]
        if target.keyword is not None:
            match = [
                c
                for c in match
                if c.keyword == target.keyword and target.params is None
            ]
        else:
            others = [c for c in match if c.keyword is None]
            if others:
                match = [
                    c
                    for c in match
                    if c.keyword is None or any(c.unit == o.node for o in others)
                ]
            if target.params is not None:
                match = [c for c in match if c.function and c.key == target.params]
                if target.qualifiers is not None:
                    match = [c for c in match if c.qualifiers == target.qualifiers]
                elif any(not c.qualifiers for c in match):
                    match = [c for c in match if not c.qualifiers]
            elif self.ext in C_EXTS + CPP_EXTS + (".java",) and any(
                not c.function for c in match
            ):
                match = [c for c in match if not c.function]
            elif self.ext in JS_EXTS and any(
                c.node.type in _JS_FUNCTIONS for c in match
            ):
                match = [c for c in match if c.node.type in _JS_FUNCTIONS]
            elif (
                self.ext in GO_EXTS
                and len(target.parts) == 1
                and any(c.node.type == "function_declaration" for c in match)
            ):
                # A bare name that a top-level function shares with a
                # receiver method names the function (`Server.Start` the
                # method).
                match = [c for c in match if c.node.type != "method_declaration"]
        symbols: dict[tuple[object, ...], list[Candidate]] = {}
        for c in match:
            overloads = c.function and self.ext in CPP_EXTS + (".java",)
            symbols.setdefault(
                (c.names, c.key, c.qualifiers) if overloads else (c.names,), []
            ).append(c)
        firsts = [
            min(
                group,
                key=lambda c: (
                    c.rank,
                    self._conditional_depth(c.node),
                    c.node.start_byte,
                ),
            )
            for group in symbols.values()
        ]
        if len(firsts) > 1:
            raise self._refuse_several(target, firsts)
        return firsts[0].node if firsts else None

    @staticmethod
    def _conditional_depth(node: Node) -> int:
        """How many C/C++ preprocessor conditionals (`#if`, `#ifdef`, an
        include guard too) hold `node`; an `#else` or `#elif` branch is part
        of its `#if`."""
        depth, parent = 0, node.parent
        while parent is not None:
            depth += parent.type in ("preproc_if", "preproc_ifdef")
            parent = parent.parent
        return depth

    def _refuse_several(self, target: Target, symbols: list[Candidate]) -> ApplierError:
        """The refusal of `target`, which names each of `symbols` (the first
        declaration of each, see select): each by the target that finds it,
        its qualified name, with its parameter types when another of them has
        that name and its qualifiers when another has those types too, and
        by its line."""
        prefix = "".join(part + "." for part in target.parts[:-1])
        named = []
        for c in sorted(symbols, key=lambda c: c.node.start_byte):
            label = "::".join(c.names)
            same = [o for o in symbols if o is not c and o.names == c.names]
            if same:
                label += f"({', '.join(c.params or ())})"
                if c.qualifiers and any(o.key == c.key for o in same):
                    label += " " + c.qualifiers
            named.append(f"{prefix}{label} (line {self.listed_line(c.node)})")
        if all(c.names == symbols[0].names for c in symbols):
            hint = (
                "add the parameter types"
                if target.params is None
                else "add the method qualifiers"
            )
            return ApplierError(
                f"'{target.text}' is overloaded: {', '.join(named)}; {hint}."
            )
        return ApplierError(
            f"'{target.text}' is ambiguous: {', '.join(named)}; use one of these targets."
        )

    def listed_line(self, node: Node) -> int:
        """The line list_symbols gives the symbol `node`: that of its C++
        `template <...>` header when it has one, else its own."""
        while (
            self.ext in CPP_EXTS
            and node.parent is not None
            and node.parent.type == "template_declaration"
        ):
            node = node.parent
        return node.start_point[0] + 1

    def python_overload(self, node: Node) -> bool:
        """Whether `node` is a Python function decorated with typing.overload
        (`@overload`, `@typing.overload`): a stub that only announces the
        definition after it."""
        return (
            self.ext == ".py"
            and node.type == "decorated_definition"
            and any(
                c.type == "decorator"
                and re.fullmatch(
                    r"@\s*(?:\w+\s*\.\s*)*overload", self.node_text(c).strip()
                )
                for c in node.children
            )
        )

    def anonymous_default_export(self, node: Node) -> Node | None:
        """For a JS/TS `export default function () {}`, `export default () =>
        {}` or `export default class {}` statement, the anonymous
        function_expression, arrow_function or class it exports, which list_symbols lists and the tools target as `default`
        (a reserved word, so no declaration can have that name). None for any
        other node, including named default exports, which keep their names."""
        if node.type != "export_statement" or self.ext not in JS_EXTS:
            return None
        if not any(child.type == "default" for child in node.children):
            return None
        value = node.child_by_field_name("value")
        if value is None or value.type not in DEFAULT_EXPORT_KINDS:
            return None
        if value.child_by_field_name("name") is not None:
            return None
        return value

    def _search_json_dotted(self, root: Node, target_name: str) -> Node | None:
        """
        The value at a key path in a JSON document, or None. The path is
        followed from the top-level value one segment at a time: 'a.b' is
        key b of the object under the top-level key a, never an a.b nested
        deeper, and a segment in double quotes is one key, dots included
        ('"editor.fontSize"', see split_config_path). Keys compare by their
        decoded text (json_key_name). An integer segment ('0', '-1' for the
        last) is the element of an array at that index (config_segments);
        on an object it is a key like any other.
        """
        node = next((c for c in root.named_children if c.type != "comment"), None)
        for name, index in config_segments(target_name):
            if node is None:
                return None
            if node.type == "object":
                node = next(
                    (
                        pair.child_by_field_name("value")
                        for pair in node.named_children
                        if pair.type == "pair" and self.json_key_name(pair) == name
                    ),
                    None,
                )
            elif node.type == "array" and index is not None:
                node = array_item(self.array_elements(node), index)
            else:
                return None
        return node

    @staticmethod
    def array_elements(array: Node) -> list[Node]:
        """The elements of a JSON or TOML array, without its comments."""
        return [c for c in array.named_children if "comment" not in c.type]

    def json_key_name(self, pair: Node) -> str | None:
        """The decoded key of a JSON pair, escapes resolved; None if it has
        no key."""
        key_node = pair.child_by_field_name("key")
        if key_node is None:
            return None
        try:
            name = json.loads(self.node_text(key_node))
        except ValueError:
            name = None
        if isinstance(name, str):
            return name
        return "".join(
            self.node_text(c) for c in key_node.children if c.type == "string_content"
        )

    def _search_yaml_dotted(self, root: Node, target_name: str) -> Node | None:
        """The value node of the entry find_yaml_pair finds (yaml_entry_value),
        or None (also for a key or an item written with no value, `key:`
        and `-`)."""
        entry = self.find_yaml_pair(root, target_name)
        return self.yaml_entry_value(entry) if entry is not None else None

    def find_yaml_pair(self, root: Node, target_name: str) -> Node | None:
        """
        The entry at a key path in a YAML stream, or None: a mapping entry
        (yaml_entries) or an item of a sequence (yaml_items). The path is
        followed from a document's top-level value one segment at a time:
        'a.b' is key b of the mapping under the top-level key a, never an
        a.b nested deeper. Block and flow mappings are followed alike, so
        'a.x' is x in `a: {x: 1}`. A segment in double quotes is one key,
        dots included ('"a.b"', see split_config_path). An integer segment
        ('0', '-1' for the last) is the item of a block or flow sequence at
        that index (config_segments), so 'a.1.x' is x in the second item of
        the list a; on a mapping it is a key like any other (`1: x`). The
        documents of a multi-document stream are tried in order. A key
        written in quotes matches the name it spells, escapes resolved
        ('it''s' is it's, "caf\\u00e9" café), as add_key compares keys.
        """
        parts = config_segments(target_name, strip=True)
        for doc in root.named_children:
            if doc.type != "document":
                continue
            entry, content = None, doc
            for name, index in parts:
                entry = self._yaml_child(content, name, index)
                if entry is None:
                    break
                content = self.yaml_entry_value(entry)
            if entry is not None:
                return entry
        return None

    def _yaml_child(self, content: Node | None, name: str, index: int | None):
        """The entry of the YAML mapping a document or value node holds that
        has the key `name`, or the item of the sequence it holds at `index`
        (an integer segment); None if there is none."""
        collection = self.yaml_content(content)
        if collection is None:
            return None
        if collection.type in ("block_mapping", "flow_mapping"):
            return next(
                (
                    e
                    for e in self.yaml_entries(collection)
                    if self._yaml_key_is(e, name)
                ),
                None,
            )
        if index is not None:
            return array_item(self.yaml_items(collection), index)
        return None

    @staticmethod
    def yaml_items(sequence: Node) -> list[Node]:
        """The items of a YAML block or flow sequence (as yaml_content
        returns it): block_sequence_items, or the elements of a flow
        sequence. Comments are left out; a node that is no sequence has
        none."""
        if sequence.type == "block_sequence":
            return [
                c for c in sequence.named_children if c.type == "block_sequence_item"
            ]
        if sequence.type == "flow_sequence":
            return [c for c in sequence.named_children if "comment" not in c.type]
        return []

    @staticmethod
    def yaml_entry_value(entry: Node) -> Node | None:
        """The value node of a YAML entry: a pair's value, a sequence item's
        content, or the element of a flow sequence itself; None for a key
        written with no value (`key:`, `{key}`) and for an item with none
        (`-`)."""
        if entry.type == "block_sequence_item":
            return next(
                (c for c in entry.named_children if "comment" not in c.type), None
            )
        if entry.parent is not None and entry.parent.type == "flow_sequence":
            return entry
        if entry.type == "flow_node":
            return None
        return entry.child_by_field_name("value")

    def _yaml_key_is(self, pair: Node, name: str) -> bool:
        """Whether a YAML entry's key is `name`: the name its source spells
        (yaml_key_name: quotes removed, escapes resolved), or its source
        text as written."""
        key_node = self.yaml_entry_key(pair)
        if key_node is None:
            return False
        key = self.node_text(key_node).strip()
        return key == name or self.yaml_key_name(key) == name

    @staticmethod
    def yaml_entries(mapping: Node | None) -> list[Node]:
        """The entries of a YAML mapping (as yaml_mapping returns it): its
        pairs and, in a flow mapping, the keys written without a value (the
        `b` of `{a: 1, b}`), which are flow_nodes. Comments are left out."""
        if mapping is None:
            return []
        if mapping.type == "block_mapping":
            return [c for c in mapping.named_children if c.type == "block_mapping_pair"]
        if mapping.type == "flow_mapping":
            return [
                c
                for c in mapping.named_children
                if c.type in ("flow_pair", "flow_node")
            ]
        return []

    @staticmethod
    def yaml_entry_key(entry: Node) -> Node | None:
        """The key node of a YAML mapping entry: a pair's key field, or the
        flow_node itself for a key written without a value in a flow
        mapping."""
        if entry.type == "flow_node":
            return entry
        return entry.child_by_field_name("key")

    @staticmethod
    def yaml_key_name(text: str) -> str:
        """The name a YAML key's source text spells: a quoted key without
        its quotes, its escapes resolved ('' in single quotes, JSON-style
        ones in double quotes)."""
        text = text.strip()
        if len(text) >= 2 and text[0] == text[-1] == "'":
            return text[1:-1].replace("''", "'")
        if len(text) >= 2 and text[0] == text[-1] == '"':
            try:
                name = json.loads(text)
            except ValueError:
                name = None
            return name if isinstance(name, str) else text[1:-1]
        return text

    def yaml_content(self, node: Node | None) -> Node | None:
        """What a YAML document or value node holds, past directives, an
        anchor or a tag: a block or flow mapping or sequence, a scalar or
        an alias; None if it holds nothing."""
        if node is not None and node.type == "document":
            node = next(
                (
                    c
                    for c in node.named_children
                    if c.type in ("block_node", "flow_node")
                ),
                None,
            )
        while node is not None and node.type in ("block_node", "flow_node"):
            node = next(
                (
                    c
                    for c in node.named_children
                    if c.type not in ("anchor", "tag", "comment")
                ),
                None,
            )
        return node

    def yaml_mapping(self, node: Node | None) -> Node | None:
        """The block_mapping or flow_mapping that a YAML document or value
        node holds (past directives, an anchor or a tag), or None if it holds
        something else or nothing."""
        node = self.yaml_content(node)
        if node is not None and node.type in ("block_mapping", "flow_mapping"):
            return node
        return None

    def _search_toml_dotted(self, root: Node, target_name: str) -> Node | None:
        """The value of the entry toml_pair finds (toml_entry_value), or
        None."""
        entry = self.toml_pair(root, target_name)
        return self.toml_entry_value(entry) if entry is not None else None

    def toml_entry_value(self, entry: Node) -> Node | None:
        """The value node of what toml_pair finds: a pair's value, or an
        array element itself."""
        return self.toml_value(entry) if entry.type == "pair" else entry

    def toml_pair(self, root: Node, target_name: str) -> Node | None:
        """
        The pair that defines the key a TOML target path names, or an
        element of an inline array, or None. The path is the key's full name
        from the top level, written like a TOML dotted key (toml_key_names:
        '"a.b"' or "'a.b'" is one name), and names compare by what they
        spell, so [a."b.c"] and [ a . 'b.c' ] are the same table. It can
        name a top-level key ('version'), a key in a [table]
        ('project.version', 'a.b.key' in [a.b]), a dotted key (`x.y = 1` is
        'x.y'; in [t], 't.x.y') or a key in an inline table ('t.a' in
        `t = { a = 1 }`, nested ones too). An integer segment ('0', '-1'
        for the last) after the name of a key whose value is an inline
        array is the element at that index ('a.0' in `a = [1, 2]`, 'a.1.x'
        in `a = [{ x = 1 }, { x = 2 }]`); where there is no such array it is
        a key like any other. Like the JSON and YAML lookups, a path never
        resolves to a key somewhere deeper: a top-level target does not
        match a key inside a table. An [[array]] table's element is
        addressed by its index: 'items.0.name' is the key of the first
        [[items]] and 'items.-1.name' that of the last (see toml_resolve,
        which refuses an index out of range).
        """
        parts = config_segments(target_name, "\"'", True)
        raw = [name for name, _ in parts]
        # An [[array]] table's index is normalized first (toml_resolve); an
        # index into an inline array is followed by _toml_follow.
        resolved = self.toml_resolve(root, raw)
        found = self._toml_follow(
            list(self._toml_pairs(root)),
            [(name, index) for name, (_, index) in zip(resolved, parts)],
        )
        if found is not None:
            return found
        # A key of a [table] below an [[array]] element is also found
        # without the index, as it was before elements were addressable.
        for names, pair in self._toml_pairs(root, spelled=True):
            if names == raw:
                return pair
        return None

    def _toml_follow(
        self, entries: list[tuple[list[str], Node]], want: list[tuple[str, int | None]]
    ) -> Node | None:
        """The pair of `entries` ((key names, pair) of a document or an inline
        table) that the path `want` names, or an array element below one of
        them."""
        names = [name for name, _ in want]
        for have, pair in entries:
            if have == names:
                return pair
        for have, pair in entries:
            if len(have) < len(want) and have == names[: len(have)]:
                found = self._toml_into(self.toml_value(pair), want[len(have) :])
                if found is not None:
                    return found
        return None

    def _toml_into(
        self, value: Node | None, want: list[tuple[str, int | None]]
    ) -> Node | None:
        """What the path `want` names below a TOML value: for an array its
        element at the index the first segment spells (followed on by the
        rest), for an inline table the pair it names (_toml_follow)."""
        if value is None:
            return None
        if value.type == "inline_table":
            return self._toml_follow(self._toml_inline_pairs(value), want)
        index = want[0][1]
        if value.type != "array" or index is None:
            return None
        element = array_item(self.array_elements(value), index)
        if element is None or len(want) == 1:
            return element
        return self._toml_into(element, want[1:])

    def _toml_inline_pairs(self, table: Node) -> list[tuple[list[str], Node]]:
        """(key names, pair) for the pairs of an inline table, the pairs of
        inline tables inside them too, names relative to the table."""
        return [
            entry
            for pair in table.named_children
            if pair.type == "pair"
            for entry in self._toml_pair_names([], pair)
        ]

    def _toml_pairs(self, root: Node, spelled: bool = False):
        """Yield (full key names, pair) for each pair of a TOML document in
        document order, the pairs of inline tables included. The pairs of an
        [[array]] element have its index in their names ('items.1.name',
        see toml_layout). With `spelled`, only the pairs of [table]s are
        yielded, by the names their headers spell ('items.sub.z' for a
        [items.sub] below an [[items]] element)."""
        resolved = {node.start_byte: names for node, names in self.toml_layout(root)[0]}
        for child in root.named_children:
            if child.type == "pair":
                yield from self._toml_pair_names([], child)
            elif child.type in ("table", "table_array_element"):
                if spelled:
                    prefix = (
                        self.toml_header_names(child) if child.type == "table" else None
                    )
                else:
                    prefix = resolved.get(child.start_byte)
                if prefix is None:
                    continue
                for pair in child.named_children:
                    if pair.type == "pair":
                        yield from self._toml_pair_names(prefix, pair)

    def _toml_pair_names(self, prefix: list[str], pair: Node):
        """Yield (full key names, pair) for a TOML pair under `prefix` and for
        the pairs of the inline table it holds, if any."""
        names = prefix + toml_key_names(self.node_text(pair.children[0]))
        yield names, pair
        value = self.toml_value(pair)
        if value is not None and value.type == "inline_table":
            for inner in value.named_children:
                if inner.type == "pair":
                    yield from self._toml_pair_names(names, inner)

    @staticmethod
    def toml_value(pair: Node) -> Node | None:
        """The value node of a TOML pair (the node after its `=`), or None."""
        seen_equals = False
        for child in pair.children:
            if seen_equals and child.is_named:
                return child
            seen_equals = seen_equals or child.type == "="
        return None

    def toml_header_names(self, table: Node) -> list[str] | None:
        """The names a TOML [table] or [[array]] header spells, or None if
        the node has no header key."""
        header = table.named_children[0] if table.named_children else None
        if header is None or header.type not in (
            "bare_key",
            "quoted_key",
            "dotted_key",
        ):
            return None
        return toml_key_names(self.node_text(header))

    def toml_table(self, root: Node, target_name: str) -> Node | None:
        """The [table], or the [[array]] element when the path ends in an
        index ('items.1'), whose header spells the names of the TOML target
        path target_name (as toml_pair compares them), or None. A [table]
        below an [[array]] element is also found without the index
        ('items.sub' is the first [items.sub]), as it was before elements
        were addressable."""
        raw = toml_key_names(target_name)
        want = self.toml_resolve(root, raw)
        headers = self.toml_layout(root)[0]
        found = next((node for node, names in headers if names == want), None)
        if found is not None:
            return found
        return next(
            (
                node
                for node, _ in headers
                if node.type == "table" and self.toml_header_names(node) == raw
            ),
            None,
        )

    def toml_table_group(self, root: Node, target_name: str) -> list[Node]:
        """The header nodes, in document order, of the tables that the TOML
        target path names: the table itself, its subtables and the tables
        it holds only through them (`mcp_servers` when only
        [mcp_servers.x] exists), or all elements of an array of tables with
        their subtables, or one element ('items.1') with its subtables.
        Empty when no header spells the path or starts with it."""
        want = self.toml_resolve(root, toml_key_names(target_name))
        return [
            node
            for node, names in self.toml_layout(root)[0]
            if names[: len(want)] == want
        ]

    def toml_layout(
        self, root: Node
    ) -> tuple[list[tuple[Node, list[str]]], dict[tuple[str, ...], int]]:
        """(headers, arrays) of a TOML document. headers has each [table]
        and [[array]] element node with the names its header resolves to,
        in document order: an [[array]] element's names end with its index
        (['items', '1'] for the second [[items]]), and so do those of the
        tables below it ([items.sub] after it is ['items', '1', 'sub']).
        arrays maps the resolved names of each array of tables to its
        number of elements."""
        headers: list[tuple[Node, list[str]]] = []
        arrays: dict[tuple[str, ...], int] = {}
        # The resolved names of the latest element of each array of tables,
        # by the names its header spells.
        current: dict[tuple[str, ...], list[str]] = {}
        for node in root.named_children:
            if node.type not in ("table", "table_array_element"):
                continue
            spelled = self.toml_header_names(node)
            if spelled is None:
                continue
            is_element = node.type == "table_array_element"
            names: list[str] = []
            for i, name in enumerate(spelled):
                names.append(name)
                # The name of the element itself is not an earlier element's.
                if tuple(spelled[: i + 1]) in current and not (
                    is_element and i == len(spelled) - 1
                ):
                    names = list(current[tuple(spelled[: i + 1])])
            if is_element:
                count = arrays.get(tuple(names), 0)
                arrays[tuple(names)] = count + 1
                names.append(str(count))
                # A new element starts the arrays inside it over.
                for key in [k for k in current if k[: len(spelled)] == tuple(spelled)]:
                    del current[key]
                current[tuple(spelled)] = list(names)
            headers.append((node, names))
        return headers, arrays

    def toml_resolve(self, root: Node, names: list[str]) -> list[str]:
        """The names of a TOML target path as toml_layout resolves headers:
        the index that follows an array of tables is normalized (-1 is its
        last element). Raises ApplierError for an index out of range."""
        arrays = self.toml_layout(root)[1]
        if not arrays:
            return names
        out: list[str] = []
        for name in names:
            count = arrays.get(tuple(out))
            # An index is spelled as the JSON and YAML paths spell one: '00'
            # and '-0' are names.
            if count is not None and _ARRAY_INDEX.fullmatch(name):
                index = int(name)
                if not -count <= index < count:
                    where = ".".join(config_name(part) for part in out)
                    raise ApplierError(
                        f"'{where}' has {count} table{'s' if count != 1 else ''}; "
                        f"index {name} is out of range"
                    )
                name = str(index % count)
            out.append(name)
        return out

    @staticmethod
    def toml_content_end(table: Node) -> Node:
        """The last child of a TOML [table] or [[array]] element that is not
        a comment: the node the table's content ends with. The grammar also
        puts the comment lines before the next header into the table, but
        they belong to that table."""
        return next(c for c in reversed(table.children) if c.type != "comment")

    def toml_table_spans(self, root: Node, nodes: list[Node]) -> list[tuple[int, int]]:
        """The (first row, last row) of each given [table] or [[array]]
        element node of a TOML document, the last row included. A table runs
        from the comment lines directly above its header (no blank line
        between) through its last line of content and the comment lines that
        follow it without a blank line, such as a commented-out key, unless
        those sit directly above the next header, which then owns them.
        Only comment nodes count as comment lines, not a line inside a
        multi-line string that starts with '#'."""
        source = self.source_bytes
        rows: set[int] = set()

        def note(node: Node) -> None:
            if (
                node.type == "comment"
                and not source[
                    node.start_byte - node.start_point[1] : node.start_byte
                ].strip()
            ):
                rows.add(node.start_point[0])

        headers = []
        for child in root.named_children:
            if child.type in ("table", "table_array_element"):
                headers.append(child)
                for sub in child.named_children:
                    note(sub)
            else:
                note(child)
        following = {h.start_byte: i + 1 for i, h in enumerate(headers)}

        def attached(row: int) -> int:
            while row - 1 in rows:
                row -= 1
            return row

        spans = []
        for node in nodes:
            end = self.toml_content_end(node).end_point[0]
            i = following[node.start_byte]
            limit = attached(headers[i].start_point[0]) if i < len(headers) else None
            while end + 1 in rows and (limit is None or end + 1 < limit):
                end += 1
            spans.append((attached(node.start_point[0]), end))
        return spans

    @staticmethod
    def toml_inline_entries(value: str) -> list[str] | None:
        """The `key = value` source of each entry of `value` written as an
        inline table (`{ a = 1, b = { c = 2 } }`: ['a = 1', 'b = { c = 2 }']),
        or None when it is anything else."""
        source = f"v = {value}\n".encode()
        root = Parser(_language("tree_sitter_toml")).parse(source).root_node
        if root.has_error or len(root.named_children) != 1:
            return None
        pair = root.named_children[0]
        inline = TreeSitterParser.toml_value(pair) if pair.type == "pair" else None
        if inline is None or inline.type != "inline_table":
            return None
        return [
            source[c.start_byte : c.end_byte].decode("utf-8")
            for c in inline.named_children
            if c.type == "pair"
        ]

    def config_miss(self, target_name: str) -> str | None:
        """
        Why a JSON, YAML or TOML key path finds nothing: a message that names
        the part that failed and what is there (a key missing and the keys
        beside it, an index out of range, a key or an index on the wrong
        kind of value). None when the path resolves, or reaches only what
        the lookups do not return (a TOML [table]), and for other files.
        """
        if not target_name:
            return None
        root = self.tree.root_node
        if self.ext == ".json":
            return self._json_miss(root, target_name)
        if self.ext in (".yml", ".yaml"):
            return self._yaml_miss(root, target_name)
        if self.ext == ".toml":
            headers, arrays = self.toml_layout(root)
            parts = config_segments(target_name, "\"'", True)
            try:
                # The index after an [[array]] is normalized (-1 is the last).
                resolved = self.toml_resolve(root, [name for name, _ in parts])
            except ApplierError as error:
                return str(error)
            entries: list[tuple[list[str], Node | None]] = [
                (names, pair) for names, pair in self._toml_pairs(root)
            ]
            # Headers by the names they resolve to ('items.1.sub').
            entries += [(names, None) for _, names in headers]
            want = [(name, index) for name, (_, index) in zip(resolved, parts)]
            where: list[str] = []
            miss = self._toml_miss(entries, want, 0, where, arrays)
            if miss is None or tuple(resolved[: len(where)]) not in arrays:
                return miss
            # A name followed an array of tables. The pairs of a [table] below
            # one are also found by the names its header spells (toml_pair):
            # a path that gets further by those is explained by them, and one
            # that reaches such a pair is no miss of the path.
            spelled: list[tuple[list[str], Node | None]] = [
                (names, pair) for names, pair in self._toml_pairs(root, spelled=True)
            ]
            for node, _ in headers:
                header = self.toml_header_names(node)
                if node.type == "table" and header is not None:
                    spelled.append((header, None))
            further: list[str] = []
            other = self._toml_miss(spelled, parts, 0, further)
            if other is None:
                raw = [name for name, _ in parts]
                if any(names == raw and pair for names, pair in spelled):
                    return None
                return miss
            return other if len(further) > len(where) else miss
        return None

    def _miss_key(self, where: list[str], name: str, keys: list[str]) -> str:
        """The message for a key that an object, mapping or table lacks: the
        keys it has are listed, as a target writes them, up to a limit."""
        place = (
            f"under '{'.'.join(where)}' in {self.filepath}"
            if where
            else f"at the top level of {self.filepath}"
        )
        shown = [config_name(key) for key in dict.fromkeys(keys)]
        there = "no keys there"
        if shown:
            there = "keys there: " + ", ".join(shown[:_KEYS_SHOWN])
            if len(shown) > _KEYS_SHOWN:
                there += f", ... ({len(shown) - _KEYS_SHOWN} more)"
        return f"Key '{config_name(name)}' not found {place}; {there}"

    def _miss_index(
        self, where: list[str], count: int, index: int | None
    ) -> str | None:
        """The message for a segment that does not pick an element of an
        array of `count` items: not an integer, or out of range. None if it
        does."""
        here = f"'{'.'.join(where)}'" if where else f"the top level of {self.filepath}"
        if index is None:
            if count == 0:
                message = f"{here} is an empty array (0 items)"
            else:
                example = ".".join([*where, "0"])
                message = (
                    f"{here} is an array ({_count_items(count)}): "
                    f"use an index such as '{example}'"
                )
            return message[0].upper() + message[1:]
        if -count <= index < count:
            return None
        return f"Index {index} is out of range for {here} ({_count_items(count)})"

    def _miss_scalar(self, where: list[str], kind: str) -> str:
        """The message for a segment below a value that holds nothing: `kind`
        says what it is ('a string', 'null')."""
        if not where:
            return f"The top level of {self.filepath} is {kind}, not an object"
        if _ARRAY_INDEX.fullmatch(where[-1]):
            # An element has no name of its own: its whole path says where.
            return f"'{'.'.join(where)}' is {kind}, not an object"
        under = f" under '{'.'.join(where[:-1])}'" if len(where) > 1 else ""
        return f"'{where[-1]}'{under} is {kind}, not an object"

    def _json_miss(self, root: Node, target_name: str) -> str | None:
        """config_miss for a JSON document."""
        node = next((c for c in root.named_children if c.type != "comment"), None)
        where: list[str] = []
        for name, index in config_segments(target_name):
            if node is None:
                return None
            if node.type == "object":
                pairs = [c for c in node.named_children if c.type == "pair"]
                hit = next((p for p in pairs if self.json_key_name(p) == name), None)
                if hit is None:
                    keys = [self.json_key_name(p) for p in pairs]
                    return self._miss_key(
                        where, name, [k for k in keys if k is not None]
                    )
                node = hit.child_by_field_name("value")
                where.append(config_name(name))
            elif node.type == "array":
                items = self.array_elements(node)
                message = self._miss_index(where, len(items), index)
                if message is not None or index is None:
                    return message
                node = items[index]
                where.append(str(index))
            else:
                kind = {
                    "string": "a string",
                    "number": "a number",
                    "true": "a boolean",
                    "false": "a boolean",
                    "null": "null",
                }.get(node.type, "a value")
                return self._miss_scalar(where, kind)
        return None

    def _yaml_miss(self, root: Node, target_name: str) -> str | None:
        """config_miss for a YAML stream: the failure that got furthest along
        the path in any of its documents."""
        parts = config_segments(target_name, strip=True)
        best: tuple[int, str] | None = None
        for doc in root.named_children:
            if doc.type != "document":
                continue
            content: Node | None = doc
            where: list[str] = []
            for depth, (name, index) in enumerate(parts):
                node = self.yaml_content(content)
                message = None
                if (
                    node is None
                    and depth == 0
                    or (
                        node is not None
                        and node.type in ("block_mapping", "flow_mapping")
                    )
                ):
                    entries = self.yaml_entries(node)
                    hit = next((e for e in entries if self._yaml_key_is(e, name)), None)
                    if hit is None:
                        keys = [self._yaml_entry_name(e) for e in entries]
                        message = self._miss_key(
                            where, name, [k for k in keys if k is not None]
                        )
                    else:
                        content = self.yaml_entry_value(hit)
                        where.append(config_name(name))
                elif node is not None and node.type in (
                    "block_sequence",
                    "flow_sequence",
                ):
                    items = self.yaml_items(node)
                    message = self._miss_index(where, len(items), index)
                    if message is None and index is not None:
                        content = self.yaml_entry_value(items[index])
                        where.append(str(index))
                else:
                    message = self._miss_scalar(where, self._yaml_kind(node))
                if message is not None:
                    if best is None or depth > best[0]:
                        best = (depth, message)
                    break
            else:
                return None
        return best[1] if best is not None else None

    def _yaml_entry_name(self, entry: Node) -> str | None:
        """The key a YAML mapping entry spells (yaml_key_name), or None."""
        key = self.yaml_entry_key(entry)
        return self.yaml_key_name(self.node_text(key)) if key is not None else None

    def _yaml_kind(self, node: Node | None) -> str:
        """What a YAML scalar is, for _miss_scalar: 'a string', 'a number',
        'a boolean' or 'null'."""
        if node is None:
            return "null"
        while node.type == "plain_scalar" and node.named_children:
            node = node.named_children[0]
        return {
            "integer_scalar": "a number",
            "float_scalar": "a number",
            "boolean_scalar": "a boolean",
            "null_scalar": "null",
            "timestamp_scalar": "a timestamp",
            "alias": "an alias",
        }.get(node.type, "a string")

    def _toml_miss(
        self,
        entries: list[tuple[list[str], Node | None]],
        parts: list[tuple[str, int | None]],
        start: int,
        where: list[str],
        arrays: dict[tuple[str, ...], int] | None = None,
    ) -> str | None:
        """config_miss for TOML below a table: `entries` are the key names of
        everything it holds, as (names, pair) with no pair for a [table]
        header, relative to the table; `parts[start:]` is the path left.
        `arrays` counts the elements of each array of tables (toml_layout):
        a name that is no index cannot pick one."""
        level: list[str] = []
        for i in range(start, len(parts)):
            name = parts[i][0]
            below = [*level, name]
            if any(names[: len(below)] == below for names, _ in entries):
                level = below
                where.append(config_name(name))
                continue
            count = (arrays or {}).get(tuple(level))
            if count is not None:
                tables = f"{count} table" + ("" if count == 1 else "s")
                example = ".".join([*where, "0"])
                return (
                    f"'{'.'.join(where)}' has {tables}: "
                    f"use an index such as '{example}'"
                )
            pair = next((p for names, p in entries if names == level and p), None)
            if pair is None:
                keys = [
                    names[len(level)]
                    for names, _ in entries
                    if len(names) > len(level) and names[: len(level)] == level
                ]
                return self._miss_key(where, name, keys)
            return self._toml_value_miss(self.toml_value(pair), parts, i, where)
        return None

    def _toml_value_miss(
        self,
        value: Node | None,
        parts: list[tuple[str, int | None]],
        start: int,
        where: list[str],
    ) -> str | None:
        """config_miss for TOML below a value: an array is indexed, an inline
        table searched, a scalar holds nothing."""
        for i in range(start, len(parts)):
            index = parts[i][1]
            if value is not None and value.type == "inline_table":
                entries: list[tuple[list[str], Node | None]] = [
                    (names, pair) for names, pair in self._toml_inline_pairs(value)
                ]
                return self._toml_miss(entries, parts, i, where)
            if value is not None and value.type == "array":
                items = self.array_elements(value)
                message = self._miss_index(where, len(items), index)
                if message is not None or index is None:
                    return message
                value = items[index]
                where.append(str(index))
            else:
                kind = {
                    "string": "a string",
                    "integer": "a number",
                    "float": "a number",
                    "boolean": "a boolean",
                }.get(value.type if value is not None else "", "a date or time")
                return self._miss_scalar(where, kind)
        return None

    def config_entries(self, walk: ConfigWalk) -> Iterator[ConfigEntry]:
        """
        The entries list_symbols prints for a JSON, YAML or TOML file, in
        file order, as a generator that does its work as it is read. It
        descends into objects, mappings, tables and inline tables, never
        into arrays, so each entry is a key whose path is a target (see
        quote_config_segment). A top-level array is one entry with no path
        and nothing follows it. A YAML file lists its first document only
        (the target lookups also reach later documents), and a key that is no plain or quoted
        scalar (`? [a, b]`) is left out.
        """
        root = self.tree.root_node
        if self.ext == ".json":
            return self._json_entries(root, walk)
        if self.ext == ".toml":
            return self._toml_entries(root, walk)
        return self._yaml_entries(root, walk)

    @staticmethod
    def _item_count(node: Node) -> int:
        """The number of items of an array or sequence node: its children
        but for comments."""
        return sum(1 for c in node.named_children if c.type != "comment")

    def _value_entry(
        self, value: Node | None, path: str, line: int, parent: str, walk: ConfigWalk
    ) -> ConfigEntry:
        """The entry of a key whose value `value` is not an object: an array
        (with its item count) or a key."""
        if value is not None and value.type in (
            "array",
            "block_sequence",
            "flow_sequence",
        ):
            detail = (
                "" if walk.counting else _count_label(self._item_count(value), "item")
            )
            return ConfigEntry("array", path, line, detail, parent)
        return ConfigEntry("key", path, line, "", parent)

    def _json_entries(self, root: Node, walk: ConfigWalk) -> Iterator[ConfigEntry]:
        top = next((c for c in root.named_children if c.type != "comment"), None)
        if top is not None and top.type == "array":
            yield self._value_entry(top, "", top.start_point[0] + 1, "", walk)
        if top is None or top.type != "object":
            return
        # One iterator per open object instead of recursion, so a deeply
        # nested file cannot exhaust the stack.
        # A key repeated in an object is left out, with what is under it:
        # target lookups only reach the first one.
        stack = [(iter(top.named_children), "", set[str]())]
        while stack:
            pairs, parent, seen = stack[-1]
            for pair in pairs:
                key = pair.child_by_field_name("key")
                value = pair.child_by_field_name("value")
                if pair.type != "pair" or key is None or value is None:
                    continue
                name = self.json_key_name(pair) or ""
                if name in seen:
                    continue
                seen.add(name)
                path = ""
                if not walk.counting:
                    path = _join_config_path(parent, quote_config_segment(name))
                line = pair.start_point[0] + 1
                if value.type == "object":
                    yield ConfigEntry("object", path, line, "", parent)
                    stack.append((iter(value.named_children), path, set[str]()))
                    break
                yield self._value_entry(value, path, line, parent, walk)
            else:
                stack.pop()

    @staticmethod
    def _yaml_content(node: Node | None) -> Node | None:
        """What a YAML document or value node holds, past its block and flow
        node wrappers, anchor and tag: a mapping, a sequence, a scalar or an
        alias; None for nothing."""
        if node is not None and node.type == "document":
            node = next(
                (
                    c
                    for c in node.named_children
                    if c.type in ("block_node", "flow_node")
                ),
                None,
            )
        while node is not None and node.type in ("block_node", "flow_node"):
            node = next(
                (
                    c
                    for c in node.named_children
                    if c.type not in ("anchor", "tag", "comment")
                ),
                None,
            )
        return node

    def _yaml_scalar_key(self, key: Node) -> bool:
        """Whether a YAML entry key is a one-line plain or quoted scalar,
        the keys a target path can spell."""
        return (
            key.type == "flow_node"
            and all(
                c.type
                in (
                    "plain_scalar",
                    "double_quote_scalar",
                    "single_quote_scalar",
                    "anchor",
                    "tag",
                    "comment",
                )
                for c in key.named_children
            )
            and key.start_point[0] == key.end_point[0]
        )

    def _yaml_entries(self, root: Node, walk: ConfigWalk) -> Iterator[ConfigEntry]:
        doc = next((c for c in root.named_children if c.type == "document"), None)
        top = self._yaml_content(doc)
        if top is not None and top.type in ("block_sequence", "flow_sequence"):
            yield self._value_entry(top, "", top.start_point[0] + 1, "", walk)
        # A key repeated in a mapping is left out, with what is under it:
        # target lookups only reach the first one.
        stack = [(iter(self.yaml_entries(top)), "", set[str]())]
        while stack:
            entries, parent, seen = stack[-1]
            for entry in entries:
                key = self.yaml_entry_key(entry)
                if key is None or not self._yaml_scalar_key(key):
                    continue
                name = self.yaml_key_name(self.node_text(key))
                if name in seen:
                    continue
                seen.add(name)
                path = ""
                if not walk.counting:
                    path = _join_config_path(parent, quote_config_segment(name))
                line = entry.start_point[0] + 1
                value = self._yaml_content(entry.child_by_field_name("value"))
                if value is not None and value.type in (
                    "block_mapping",
                    "flow_mapping",
                ):
                    yield ConfigEntry("object", path, line, "", parent)
                    stack.append((iter(self.yaml_entries(value)), path, set[str]()))
                    break
                yield self._value_entry(value, path, line, parent, walk)
            else:
                stack.pop()

    @staticmethod
    def _toml_path(names: Sequence[str]) -> str:
        return ".".join(quote_config_segment(n) for n in names)

    def _toml_entries(self, root: Node, walk: ConfigWalk) -> Iterator[ConfigEntry]:
        headers: list[tuple[Node, tuple[str, ...]]] = []
        elements: dict[tuple[str, ...], int] = {}
        for child in root.named_children:
            if child.type in ("table", "table_array_element"):
                names = self.toml_header_names(child)
                if names is not None:
                    headers.append((child, tuple(names)))
                    if child.type == "table_array_element":
                        elements[tuple(names)] = elements.get(tuple(names), 0) + 1
        yield from self._toml_pair_entries(
            [c for c in root.named_children if c.type == "pair"], "", walk
        )
        listed: set[tuple[str, ...]] = set()
        for table, names in headers:
            line = table.start_point[0] + 1
            if table.type == "table_array_element":
                # An [[array]] inside an [[array]] element is one array per
                # element, which no path names, so it is left out like the
                # tables there.
                if any(names[:n] in elements for n in range(1, len(names))):
                    continue
                # The element tables are listed as one array, at the first.
                if names not in listed:
                    listed.add(names)
                    path = parent = ""
                    if not walk.counting:
                        path = self._toml_path(names)
                        parent = self._toml_path(names[:-1])
                    detail = (
                        "" if walk.counting else _count_label(elements[names], "table")
                    )
                    yield ConfigEntry("array", path, line, detail, parent)
                continue
            # A [table] under an [[array]] belongs to its last element.
            if any(names[:n] in elements for n in range(1, len(names) + 1)):
                continue
            path = ""
            # Each prefix of the header no table has named yet (an implicit
            # parent) is listed once, at the line of the first table under it.
            for n in range(1, len(names) + 1):
                if names[:n] in listed:
                    continue
                listed.add(names[:n])
                path = parent = ""
                if not walk.counting:
                    path = self._toml_path(names[:n])
                    parent = self._toml_path(names[: n - 1])
                yield ConfigEntry("object", path, line, "", parent)
            if not walk.counting:
                path = self._toml_path(names)
            yield from self._toml_pair_entries(
                [c for c in table.named_children if c.type == "pair"], path, walk
            )

    def _toml_pair_entries(
        self, pairs: list[Node], parent: str, walk: ConfigWalk
    ) -> Iterator[ConfigEntry]:
        """The entries of TOML pairs under the path `parent`: each pair,
        and the pairs of an inline table after the pair that holds it."""
        stack = [(iter(pairs), parent)]
        while stack:
            items, parent = stack[-1]
            for pair in items:
                if pair.type != "pair":
                    continue
                path = ""
                if not walk.counting:
                    names = toml_key_names(self.node_text(pair.children[0]))
                    path = _join_config_path(parent, self._toml_path(names))
                line = pair.start_point[0] + 1
                value = self.toml_value(pair)
                if value is not None and value.type == "inline_table":
                    yield ConfigEntry("object", path, line, "", parent)
                    stack.append((iter(value.named_children), path))
                    break
                yield self._value_entry(value, path, line, parent, walk)
            else:
                stack.pop()

    def node_text(self, node) -> str:
        """Return the source text for a node using its byte offsets (safe for multi-byte chars)."""
        return self.source_bytes[node.start_byte : node.end_byte].decode("utf-8")

    def _extract_go_receiver_type(self, recv_param_list: Node) -> str | None:
        for param in recv_param_list.named_children:
            if param.type != "parameter_declaration":
                continue
            for c in param.named_children:
                # A generic receiver (`s *Server[T]`) names its type without the
                # type parameters.
                if c.type == "pointer_type":
                    inner = [n for n in c.named_children if n.type != "type_arguments"]
                    c = inner[0] if inner else c
                if c.type == "generic_type":
                    c = c.child_by_field_name("type") or c
                if c.type == "type_identifier":
                    return self.node_text(c)
        return None

    def _find_go_method_by_receiver(
        self, receiver_type: str, method_name: str
    ) -> Node | None:
        """
        Walk top-level method_declarations and match (receiver_type, method_name).
        Go methods are top-level siblings to their receiver type, so we can't use
        the normal class-descendant search.
        """
        for child in self.tree.root_node.named_children:
            if child.type != "method_declaration":
                continue
            name_node = child.child_by_field_name("name")
            recv_node = child.child_by_field_name("receiver")
            if name_node is None or recv_node is None:
                continue
            if self.node_text(name_node) != method_name:
                continue
            recv_type = self._extract_go_receiver_type(recv_node)
            if recv_type == receiver_type:
                return child
        return None

    def _find_go_closure_in_var(self, var_name: str, field_name: str) -> Node | None:
        """
        Go: find a `func_literal` stored as the value of a keyed_element
        matching `field_name`, inside a composite_literal assigned to a
        top-level var_spec named `var_name`. Handles plain `var x = ...`,
        `var ( x = ... )` blocks, and `&T{...}` pointer wrappers.
        """
        for child in self.tree.root_node.named_children:
            if child.type not in ("var_declaration", "const_declaration"):
                continue
            specs = []
            for sub in child.named_children:
                if sub.type in ("var_spec", "const_spec"):
                    specs.append(sub)
                elif sub.type in ("var_spec_list", "const_spec_list"):
                    for inner in sub.named_children:
                        if inner.type in ("var_spec", "const_spec"):
                            specs.append(inner)
            for spec in specs:
                name_node = None
                for c in spec.named_children:
                    if c.type == "identifier":
                        name_node = c
                        break
                if name_node is None or self.node_text(name_node) != var_name:
                    continue
                # Find the value: usually wrapped in an expression_list
                for c in spec.named_children:
                    if c.type == "identifier":
                        continue
                    closure = self._walk_for_keyed_func_literal(c, field_name)
                    if closure is not None:
                        return closure
        return None

    def _walk_for_keyed_func_literal(self, node: Node, field_name: str) -> Node | None:
        """Walk through expression_list / unary_expression wrappers to a
        composite_literal, then locate a keyed_element with matching key and
        return its func_literal value."""
        if node is None:
            return None
        if node.type == "composite_literal":
            body = node.child_by_field_name("body")
            if body is None:
                for c in node.named_children:
                    if c.type == "literal_value":
                        body = c
                        break
            if body is None:
                return None
            for elem in body.named_children:
                if elem.type != "keyed_element":
                    continue
                # First named child is the key (wrapped in literal_element);
                # last named child is the value (wrapped in literal_element).
                if len(elem.named_children) < 2:
                    continue
                key_wrapper = elem.named_children[0]
                val_wrapper = elem.named_children[-1]
                key_inner = key_wrapper
                if key_wrapper.type == "literal_element" and key_wrapper.named_children:
                    key_inner = key_wrapper.named_children[0]
                if key_inner.type not in ("identifier", "field_identifier"):
                    continue
                if self.node_text(key_inner) != field_name:
                    continue
                val_inner = val_wrapper
                if val_wrapper.type == "literal_element" and val_wrapper.named_children:
                    val_inner = val_wrapper.named_children[0]
                if val_inner.type == "func_literal":
                    return val_inner
            return None
        # Unwrap common wrappers: expression_list, unary_expression, parenthesized_expression
        if node.type in (
            "expression_list",
            "unary_expression",
            "parenthesized_expression",
        ):
            for c in node.named_children:
                result = self._walk_for_keyed_func_literal(c, field_name)
                if result is not None:
                    return result
        return None

    def _find_js_closure_by_var(self, var_name: str, field_name: str) -> Node | None:
        """
        JS/TS: find an arrow_function / function_expression / function value of
        a pair whose key matches `field_name`, inside an object literal assigned
        to `var_name`. Works for plain `const/let/var` declarations and ones
        wrapped in `export`.
        """

        def walk(parent):
            for child in parent.named_children:
                if child.type in ("lexical_declaration", "variable_declaration"):
                    for decl in child.named_children:
                        if decl.type != "variable_declarator":
                            continue
                        name_node = decl.child_by_field_name("name")
                        if name_node is None:
                            for c in decl.named_children:
                                if c.type == "identifier":
                                    name_node = c
                                    break
                        if name_node is None or self.node_text(name_node) != var_name:
                            continue
                        value = decl.child_by_field_name("value")
                        if value is None:
                            for c in decl.named_children:
                                if c.type == "object":
                                    value = c
                                    break
                        if value is None or value.type != "object":
                            continue
                        for entry in value.named_children:
                            if entry.type != "pair":
                                continue
                            key_node = entry.child_by_field_name("key")
                            if key_node is None and entry.named_children:
                                key_node = entry.named_children[0]
                            if key_node is None:
                                continue
                            k_text = self.node_text(key_node).strip()
                            # Strip quotes for string keys
                            if (
                                len(k_text) >= 2
                                and k_text[0] in "\"'`"
                                and k_text[-1] in "\"'`"
                            ):
                                k_text = k_text[1:-1]
                            if k_text != field_name:
                                continue
                            val_node = entry.child_by_field_name("value")
                            if val_node is None and len(entry.named_children) >= 2:
                                val_node = entry.named_children[-1]
                            if val_node is not None and val_node.type in (
                                "arrow_function",
                                "function_expression",
                                "function",
                            ):
                                return val_node
                elif child.type == "export_statement":
                    result = walk(child)
                    if result is not None:
                        return result
            return None

        return walk(self.tree.root_node)

    def js_bound_function(self, node: Node, name: str | None = None) -> Node | None:
        """For a JS/TS `const`/`let`/`var` declaration, the arrow function,
        function expression or generator bound to `name` (`const f = () => {}`),
        or, when name is None, to the only name it declares (None if it
        declares several, or destructures). None if that value is something
        else, or node is no such declaration. The variable_declarator holding
        the name is the returned node's parent."""
        if self.ext not in JS_EXTS or node.type not in (
            "lexical_declaration",
            "variable_declaration",
        ):
            return None
        declarators = [
            c for c in node.named_children if c.type == "variable_declarator"
        ]
        if name is None:
            only = (
                declarators[0].child_by_field_name("name")
                if len(declarators) == 1
                else None
            )
            if only is None or only.type != "identifier":
                return None
            name = self.node_text(only)
        for decl in declarators:
            name_node = decl.child_by_field_name("name")
            if name_node is None or self.node_text(name_node) != name:
                continue
            value = decl.child_by_field_name("value")
            return (
                value
                if value is not None and value.type in JS_FUNCTION_VALUES
                else None
            )
        return None

    def bound_functions(self, node: Node, name: str | None = None) -> list[Node]:
        """
        The functions whose bodies hold the nested functions of `node`, a
        declaration that a target finds, in document order: a Python
        function, a JS/TS function declaration, generator or method, an
        anonymous `export default` function or arrow function, the
        function a class field holds (`handler = () => {}`), and for a
        `const`/`let`/`var` the function bound to `name` (the only name it
        declares when None): an arrow function or function expression
        (js_bound_function), or the functions among the arguments of a call
        that initializes it (call_functions). [] for anything else.
        """
        if self.ext == ".py":
            node = self._definition(node)
            return [node] if node.type == "function_definition" else []
        if self.ext not in JS_EXTS:
            return []
        if node.type in _FUNCTION_DECLARATIONS or node.type in JS_FUNCTION_VALUES:
            return [node]
        if node.type in ("public_field_definition", "field_definition"):
            value = node.child_by_field_name("value")
            return (
                [value]
                if value is not None and value.type in JS_FUNCTION_VALUES
                else []
            )
        if node.type not in ("lexical_declaration", "variable_declaration"):
            return []
        declarators = [
            c for c in node.named_children if c.type == "variable_declarator"
        ]
        if name is None and len(declarators) == 1:
            only = declarators[0].child_by_field_name("name")
            name = self.node_text(only) if only is not None else None
        found: list[Node] = []
        for decl in declarators:
            declared = decl.child_by_field_name("name")
            value = decl.child_by_field_name("value")
            if declared is None or value is None or self.node_text(declared) != name:
                continue
            if value.type in JS_FUNCTION_VALUES:
                found.append(value)
            else:
                found.extend(self.call_functions(value))
        return found

    def call_functions(self, value: Node) -> list[Node]:
        """
        The functions among the arguments of the call that a `const`'s
        `value` is, in document order: those of its nested calls (`Layer.effect(Tag,
        Effect.gen(function* () {...}))`) and of the calls in its callee chain
        (`a.b(f).c(g)`) too, however the value is wrapped in `await`, `as`,
        `satisfies` and parentheses. A function that holds others (a
        callback's own calls) is one function; a callee, an object or array
        argument and a value that is no call have none.
        """
        found: list[Node] = []

        def visit(node: Node) -> None:
            node = self.unwrapped(node)
            if node.type in JS_FUNCTION_VALUES:
                found.append(node)
                return
            if node.type != "call_expression":
                return
            arguments = node.child_by_field_name("arguments")
            if arguments is not None and arguments.type == "arguments":
                for argument in arguments.named_children:
                    visit(argument)
            callee = node.child_by_field_name("function")
            callee = self.unwrapped(callee) if callee is not None else None
            while callee is not None and callee.type == "member_expression":
                owner = callee.child_by_field_name("object")
                callee = self.unwrapped(owner) if owner is not None else None
            if callee is not None and callee.type == "call_expression":
                visit(callee)

        if self.unwrapped(value).type == "call_expression":
            visit(value)
        return sorted(found, key=lambda f: f.start_byte)

    @staticmethod
    def unwrapped(node: Node) -> Node:
        """`node` without the `await`, `as`, `satisfies`, non-null `!` and
        parentheses around an expression."""
        while node.type in _EXPRESSION_WRAPPERS and node.named_children:
            node = node.named_children[0]
        return node

    @staticmethod
    def function_block(function: Node) -> Node | None:
        """The block of statements that is the body of `function`, or None
        for an expression body (`() => x`) or no body."""
        body = function.child_by_field_name("body")
        if body is not None and body.type in ("block", "statement_block"):
            return body
        return None

    def scope_path(self, node: Node) -> tuple[list[str], bool] | None:
        """
        The names of the scopes that hold `node`, outermost first, as the
        dotted target of the nested function `node` declares is written, and
        whether one of them is a function: the functions, methods, classes
        and namespaces around it, a function or class expression standing
        for the `const` or class field it is bound to (through the calls
        that wrap it, call_functions) or for `default` when it is exported
        as such. None when an anonymous function (a callback of a call that
        binds nothing, a function in an object literal) holds it, which no
        target names.
        """
        parts: list[str] = []
        nested = False
        cur = node.parent
        # The root of the file holds everything and has no name.
        while cur is not None and cur.parent is not None:
            kind = cur.type
            if kind in _NAMED_SCOPES or kind in JS_FUNCTION_VALUES or kind == "class":
                if kind in _NAMED_SCOPES:
                    name_node = cur.child_by_field_name("name")
                    named = name_node is not None and name_node.type in (
                        "identifier",
                        "property_identifier",
                        "type_identifier",
                        "nested_identifier",
                    )
                    if not named or name_node is None:
                        return None
                    parts.append(self.node_text(name_node))
                else:
                    owner = self._owner(cur)
                    if owner is None:
                        return None
                    parts.append(owner[0])
                    cur = owner[1]
                nested = (
                    nested or kind in _FUNCTION_SCOPES or kind in JS_FUNCTION_VALUES
                )
            cur = cur.parent
        return parts[::-1], nested

    def _owner(self, value: Node) -> tuple[str, Node] | None:
        """For a function or class expression `value`, the name that targets
        know it by and the node that gives it: the `const` it initializes,
        also through the calls and wrappers around it (`memo(function () {})`),
        the class field that holds it, or `default` for `export default`.
        None for an anonymous one."""
        child, parent = value, value.parent
        called = False
        while parent is not None:
            kind = parent.type
            if (
                kind == "variable_declarator"
                and parent.child_by_field_name("value") == child
            ):
                name = parent.child_by_field_name("name")
                if name is None or name.type != "identifier":
                    return None
                return self.node_text(name), parent
            if kind in ("public_field_definition", "field_definition"):
                names = [
                    n
                    for n in self.declared_names(parent)
                    if n.type in ("property_identifier", "private_property_identifier")
                ]
                if names and parent.child_by_field_name("value") == child:
                    return self.node_text(names[0]), parent
                return None
            if kind == "export_statement":
                # `export default memo(function () {})` is no anonymous
                # default function: no target `default` reaches it.
                if (
                    not called
                    and child == parent.child_by_field_name("value")
                    and any(c.type == "default" for c in parent.children)
                ):
                    return "default", parent
                return None
            if kind in _EXPRESSION_WRAPPERS or kind in (
                "arguments",
                "call_expression",
                "member_expression",
            ):
                called = called or kind in ("arguments", "call_expression")
                child, parent = parent, parent.parent
                continue
            return None
        return None

    def _in_local_call_const(self, node: Node) -> bool:
        """Whether `node` sits in a callback of a `const` that a call
        initializes and that a function holds (`const cb = useCallback(() =>
        {...}, [])` in a component): list_symbols lists no local variable, so
        nothing under it is listed, whatever its dotted name finds."""
        chain: list[tuple[bool, bool]] = []
        cur = node.parent
        while cur is not None and cur.parent is not None:
            if cur.type in _FUNCTION_SCOPES:
                chain.append((False, True))
            elif cur.type in JS_FUNCTION_VALUES:
                owner = self._owner(cur)
                data = False
                if owner is not None:
                    name, declarator = owner
                    data = (
                        declarator.type == "variable_declarator"
                        and declarator.parent is not None
                        and self.js_bound_function(declarator.parent, name) is None
                    )
                    cur = declarator
                chain.append((data, True))
            cur = cur.parent
        chain.reverse()
        return any(
            data and any(function for _data, function in chain[:i])
            for i, (data, _function) in enumerate(chain)
        )

    def nested_path(self, node: Node, name: str) -> str | None:
        """The dotted target of `node`, a declaration of `name` that is a
        function nested in other functions (not one at the top level of its
        file or of a class there), or None if it is none, or an anonymous
        function holds it (scope_path)."""
        if node.type in ("lexical_declaration", "variable_declaration"):
            # A const set by a call (`items.filter(cb)`, `useMemo(() => x)`)
            # is data that list_symbols does not list as a function.
            is_function = self.js_bound_function(node, name) is not None
        else:
            is_function = bool(self.bound_functions(node, name))
        if not is_function or node.type in (
            "public_field_definition",
            "field_definition",
        ):
            return None
        definition = self._definition(node)
        found = self.scope_path(definition)
        if found is None or not found[1] or self._in_local_call_const(definition):
            return None
        return ".".join(found[0] + [name])

    def _refuse_nested_ambiguity(self, node: Node, name: str) -> None:
        """
        Refuse the bare `name` when `node`, what it finds, is a nested
        function and so are others of that name in other scopes (`save` of
        `process` and of `other`): the target is then the dotted name of one
        of them. A name that finds a symbol of the top level, a class member
        or one nested function stays as it is, and so does a name some
        anonymous function holds.
        """
        if self.ext != ".py" and self.ext not in JS_EXTS:
            return
        first = self.nested_path(node, name)
        if first is None:
            return
        types = (
            ("function_definition",)
            if self.ext == ".py"
            else _FUNCTION_DECLARATIONS
            + ("lexical_declaration", "variable_declaration")
        )
        paths: dict[str, Node] = {}
        stack = [self.tree.root_node]
        while stack:
            curr = stack.pop()
            if curr.type in types and self.declared_name(curr, name) is not None:
                path = self.nested_path(curr, name)
                # Only a name that finds the function again is one to offer.
                reached = self.find_node_by_name(path) if path is not None else None
                if (
                    path is not None
                    and reached is not None
                    and self._definition(reached) == self._definition(curr)
                    and (path not in paths or curr.start_byte < paths[path].start_byte)
                ):
                    paths[path] = curr
            stack.extend(curr.named_children)
        if len(paths) < 2:
            return
        labels = []
        for path, curr in sorted(paths.items(), key=lambda p: p[1].start_byte):
            top = (
                curr.parent
                if curr.parent is not None
                and curr.parent.type == "decorated_definition"
                else curr
            )
            labels.append(f"{path} (line {top.start_point[0] + 1})")
        listing = ", ".join(labels[:-1]) + " and " + labels[-1]
        raise ApplierError(
            f"'{name}' matches nested functions {listing}: use the dotted name"
        )

    def go_bound_function(self, node: Node, name: str) -> Node | None:
        """For a Go `var` spec, the func literal it gives `name` (`var f =
        func(a int) {...}`, the k-th value for its k-th name), or None if
        that value is something else, or node is no such spec."""
        if self.ext not in GO_EXTS or node.type != "var_spec":
            return None
        names = [
            c for c in node.children_by_field_name("name") if c.type == "identifier"
        ]
        value = node.child_by_field_name("value")
        values = (
            [c for c in value.named_children if "comment" not in c.type]
            if value is not None
            else []
        )
        for k, name_node in enumerate(names):
            if self.node_text(name_node) == name and len(values) == len(names):
                return values[k] if values[k].type == "func_literal" else None
        return None
