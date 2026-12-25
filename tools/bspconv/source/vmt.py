"""Strict Valve Material Type (.vmt) KeyValues reader.

Rejects truncated strings, unbalanced braces and empty files with a
SourceFormatError. Patch includes are resolved by the material loader.
"""

from dataclasses import dataclass

from .errors import SourceFormatError


@dataclass(frozen=True)
class VmtFile:
    path: str
    shader: str
    params: dict


@dataclass(frozen=True)
class _Token:
    value: str
    line: int


def _tokenize(text, path):
    toks = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c in " \t\r":
            i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "{}":
            toks.append(_Token(c, line))
            i += 1
        elif c == '"':
            start_line = line
            i += 1
            chars = []
            while i < n and text[i] != '"':
                if text[i] == "\n":
                    line += 1
                chars.append(text[i])
                i += 1
            if i >= n:
                raise SourceFormatError(f"{path}: line {start_line}: unterminated quoted string")
            i += 1
            toks.append(_Token("".join(chars), start_line))
        else:
            j = i
            while j < n and text[j] not in " \t\r\n{}\"":
                j += 1
            toks.append(_Token(text[i:j], line))
            i = j
    return toks


def parse_keyvalues(text, path="<vmt>"):
    """Parses KeyValues into nested dicts with lower-cased keys; first value wins."""
    if isinstance(text, (bytes, bytearray)):
        raw = bytes(text)
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        text = raw.decode("latin-1")
    if not isinstance(text, str):
        raise SourceFormatError(f"{path}: VMT data is not text")
    if text.startswith("\ufeff"):
        text = text[1:]
    tokens = _tokenize(text, path)
    if not tokens:
        raise SourceFormatError(f"{path}: VMT file is empty")
    pos = 0

    def parse_block(nested):
        nonlocal pos
        out = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok.value == "}":
                if not nested:
                    raise SourceFormatError(f"{path}: line {tok.line}: unexpected '}}'")
                pos += 1
                return out
            if tok.value == "{":
                raise SourceFormatError(f"{path}: line {tok.line}: unexpected '{{'")
            key = tok.value.lower()
            pos += 1
            if pos >= len(tokens):
                raise SourceFormatError(f"{path}: line {tok.line}: key {key!r} has no value")
            if tokens[pos].value == "{":
                pos += 1
                val = parse_block(True)
            else:
                if tokens[pos].value == "}":
                    raise SourceFormatError(f"{path}: line {tok.line}: key {key!r} has no value")
                val = tokens[pos].value
                pos += 1
                if pos < len(tokens) and tokens[pos].value.startswith("[") and tokens[pos].value.endswith("]"):
                    pos += 1
            out.setdefault(key, val)
        if nested:
            raise SourceFormatError(f"{path}: line {tokens[-1].line}: missing '}}' to close block")
        return out

    root = parse_block(False)
    if not root:
        raise SourceFormatError(f"{path}: VMT has no material block")
    return root


def read_vmt(data, path="<vmt>"):
    """Parses one VMT file and returns its root shader and parameter dict."""
    root = parse_keyvalues(data, path)
    if len(root) != 1:
        raise SourceFormatError(f"{path}: VMT must have one root material block")
    shader, params = next(iter(root.items()))
    if not isinstance(params, dict):
        raise SourceFormatError(f"{path}: material {shader!r} has no parameter block")
    return VmtFile(path, shader, params)
