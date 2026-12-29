"""Lexer for GraphQL executable documents.

Implements the lexical grammar of the GraphQL specification (October 2021)
for the subset this project supports: names, int/float literals, string and
block-string literals, and the punctuators used by executable documents.
Whitespace, commas and ``#`` comments are insignificant and skipped.
"""
from __future__ import annotations

from dataclasses import dataclass


class GraphQLSyntaxError(Exception):
    """Raised for lexical or syntactic errors, with source position."""

    def __init__(self, message: str, line: int, column: int):
        super().__init__(f"{message} (line {line}, column {column})")
        self.message = message
        self.line = line
        self.column = column


@dataclass(frozen=True)
class Token:
    kind: str  # NAME, INT, FLOAT, STRING, a punctuator, or EOF
    value: str
    line: int
    column: int

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind}, {self.value!r})"


_PUNCTUATORS = set("!$():=@[]{|}")
_ESCAPES = {
    '"': '"', "/": "/", "\\": "\\", "b": "\b",
    "f": "\f", "n": "\n", "r": "\r", "t": "\t",
}


def tokenize(source: str) -> list[Token]:
    """Turn *source* into a list of tokens, terminated by an EOF token."""
    tokens: list[Token] = []
    i, line, col = 0, 1, 1
    n = len(source)

    def advance(count: int = 1) -> None:
        nonlocal i, line, col
        for _ in range(count):
            if i < n and source[i] == "\n":
                line, col = line + 1, 1
            else:
                col += 1
            i += 1

    while i < n:
        ch = source[i]
        # Insignificant: whitespace, commas, BOM, comments.
        if ch in " \t\r\n,\ufeff":
            advance()
            continue
        if ch == "#":
            while i < n and source[i] != "\n":
                advance()
            continue

        start_line, start_col = line, col

        # Spread punctuator "..."
        if source.startswith("...", i):
            tokens.append(Token("...", "...", start_line, start_col))
            advance(3)
            continue
        if ch in _PUNCTUATORS:
            tokens.append(Token(ch, ch, start_line, start_col))
            advance()
            continue

        # Name: [_A-Za-z][_0-9A-Za-z]*
        if ch == "_" or ch.isalpha():
            start = i
            while i < n and (source[i] == "_" or source[i].isalnum()):
                advance()
            tokens.append(Token("NAME", source[start:i], start_line, start_col))
            continue

        # Number: -?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?
        if ch == "-" or ch.isdigit():
            start = i
            if ch == "-":
                advance()
                if i >= n or not source[i].isdigit():
                    raise GraphQLSyntaxError("Invalid number: expected digit after '-'", start_line, start_col)
            if source[i] == "0":
                advance()
            else:
                while i < n and source[i].isdigit():
                    advance()
            is_float = False
            if i < n and source[i] == ".":
                is_float = True
                advance()
                if i >= n or not source[i].isdigit():
                    raise GraphQLSyntaxError("Invalid number: expected digit after '.'", start_line, start_col)
                while i < n and source[i].isdigit():
                    advance()
            if i < n and source[i] in "eE":
                is_float = True
                advance()
                if i < n and source[i] in "+-":
                    advance()
                if i >= n or not source[i].isdigit():
                    raise GraphQLSyntaxError("Invalid number: expected digit in exponent", start_line, start_col)
                while i < n and source[i].isdigit():
                    advance()
            if i < n and (source[i] == "_" or source[i].isalpha()):
                raise GraphQLSyntaxError("Invalid number: unexpected name character", start_line, start_col)
            tokens.append(Token("FLOAT" if is_float else "INT", source[start:i], start_line, start_col))
            continue

        # Block string """..."""
        if source.startswith('"""', i):
            advance(3)
            chars: list[str] = []
            while True:
                if i >= n:
                    raise GraphQLSyntaxError("Unterminated block string", start_line, start_col)
                if source.startswith('\\"""', i):
                    chars.append('"""')
                    advance(4)
                elif source.startswith('"""', i):
                    advance(3)
                    break
                else:
                    chars.append(source[i])
                    advance()
            tokens.append(Token("STRING", _dedent_block_string("".join(chars)), start_line, start_col))
            continue

        # String "..." with escapes
        if ch == '"':
            advance()
            chars = []
            while True:
                if i >= n or source[i] == "\n":
                    raise GraphQLSyntaxError("Unterminated string", start_line, start_col)
                c = source[i]
                if c == '"':
                    advance()
                    break
                if c == "\\":
                    advance()
                    if i >= n:
                        raise GraphQLSyntaxError("Unterminated string escape", start_line, start_col)
                    esc = source[i]
                    if esc == "u":
                        hex_digits = source[i + 1:i + 5]
                        if len(hex_digits) != 4 or any(h not in "0123456789abcdefABCDEF" for h in hex_digits):
                            raise GraphQLSyntaxError("Invalid unicode escape", line, col)
                        chars.append(chr(int(hex_digits, 16)))
                        advance(5)
                    elif esc in _ESCAPES:
                        chars.append(_ESCAPES[esc])
                        advance()
                    else:
                        raise GraphQLSyntaxError(f"Invalid escape sequence '\\{esc}'", line, col)
                else:
                    chars.append(c)
                    advance()
            tokens.append(Token("STRING", "".join(chars), start_line, start_col))
            continue

        raise GraphQLSyntaxError(f"Unexpected character {ch!r}", start_line, start_col)

    tokens.append(Token("EOF", "", line, col))
    return tokens


def _dedent_block_string(raw: str) -> str:
    """Apply the spec's BlockStringValue dedent algorithm (simplified)."""
    lines = raw.split("\n")
    common_indent: int | None = None
    for line in lines[1:]:
        stripped = line.lstrip(" \t")
        if stripped:
            indent = len(line) - len(stripped)
            common_indent = indent if common_indent is None else min(common_indent, indent)
    if common_indent:
        lines = [lines[0]] + [line[common_indent:] for line in lines[1:]]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)
