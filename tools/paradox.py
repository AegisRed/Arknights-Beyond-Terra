"""Lossless structure for Stellaris script assignments and anonymous lists."""

import re
from dataclasses import dataclass
from pathlib import Path


TOKEN = re.compile(
    r'\s+|\#[^\n]*|"(?:(?:\\.)|[^"\\])*"|\[\[[^\]\n]+\]|'
    r'@\[|[{}\[\]]|[+-]=|[<>!=?]+|(?:[^\s{}\[\]<>!=?#"]|\$[^$\n]+\$)+|.',
    re.DOTALL,
)


@dataclass(slots=True)
class Entry:
    key: str | None
    value: str | list["Entry"]
    line: int
    op: str = "="


def decode(path):
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse(source):
    """Return parsed entries and recoverable diagnostics with line numbers."""
    tokens = []
    line = 1
    for match in TOKEN.finditer(source):
        token = match[0]
        if not (token.isspace() or token.startswith("#")):
            if token.startswith('"') and len(token) > 1:
                token = token[1:-1]
            tokens.append((token, line, match[0].startswith('"')))
        line += match[0].count("\n")

    root = []
    frames = [(root, None, 1)]
    diagnostics = []
    i = 0
    while i < len(tokens):
        token, line, quoted = tokens[i]
        current, closing, opening_line = frames[-1]
        if token in ("}", "]") and not quoted:
            if token == closing:
                frames.pop()
            else:
                diagnostics.append((line, f"unexpected {token}"))
            i += 1
            continue
        if token.startswith("[[") and not quoted:
            child = []
            current.append(Entry(token[2:-1], child, line, "[["))
            frames.append((child, "]", line))
            i += 1
            continue
        key, op = None, "="
        if i + 1 < len(tokens) and not tokens[i + 1][2] and tokens[i + 1][0] in {
            "=", "==", "!=", "?=", "<", ">", "<=", ">=", "<>", "+=", "-="
        }:
            key, op = token, tokens[i + 1][0]
            i += 2
            if i == len(tokens) or (tokens[i][0] in ("}", "]") and not tokens[i][2]):
                diagnostics.append((line, f"missing value for {key}"))
                continue
            token, _, quoted = tokens[i]
        if token == "{" and not quoted:
            child = []
            current.append(Entry(key, child, line, op))
            frames.append((child, "}", line))
        elif token in {"[", "@["} and not quoted and key is not None:
            # Script constants can contain bracketed arithmetic without a brace block.
            parts = []
            while i + 1 < len(tokens) and tokens[i + 1][0] not in ("]", "}"):
                i += 1
                parts.append(tokens[i][0])
            if i + 1 < len(tokens) and tokens[i + 1][0] == "]":
                i += 1
            else:
                diagnostics.append((line, f"unclosed expression for {key}"))
            current.append(Entry(key, token + " ".join(parts) + "]", line, op))
        else:
            current.append(Entry(key, token, line, op))
        i += 1
    for _, closing, line in frames[1:]:
        diagnostics.append((line, f"missing {closing}"))
    return root, diagnostics


def get(entries, key, default=None):
    return next((entry.value for entry in entries if entry.key == key), default)


def scalars(value):
    if isinstance(value, str):
        return [value]
    return [entry.value for entry in value or [] if isinstance(entry.value, str)]


def walk(entries, parents=()):
    for entry in entries:
        yield parents, entry
        if isinstance(entry.value, list):
            yield from walk(entry.value, (*parents, entry.key))


def canonical(entries):
    return [
        [e.key, e.op, canonical(e.value) if isinstance(e.value, list) else e.value]
        for e in entries
    ]
