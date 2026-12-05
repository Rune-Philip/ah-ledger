"""Reads WoW SavedVariables files (plain Lua table literals) into Python dicts.

Tables always become dicts; positional entries get integer keys 1, 2, 3...
Give it the file decoded as Latin-1: Lua strings are bytes, and some addons (Auctionator)
keep binary data in them. Every character then stands for exactly one byte.
"""
import re

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+|--[^\n]*)
  | (?P<str>"[^"\\]*(?:\\.[^"\\]*)*"|'[^'\\]*(?:\\.[^'\\]*)*')
  | (?P<num>-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>[{}\[\]=,;])
    """,
    re.S | re.X,
)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f",
            "v": "\v", "\\": "\\", '"': '"', "'": "'", "\n": "\n"}
_ESC_RE = re.compile(r"\\(\d{1,3}|x[0-9a-fA-F]{2}|z\s*|.)", re.S)


def _unescape(body):
    def repl(m):
        e = m.group(1)
        if e[0].isdigit():
            return chr(int(e))
        if e[0] == "x":
            return chr(int(e[1:], 16))
        if e[0] == "z":
            return ""
        return _ESCAPES.get(e, e)
    return _ESC_RE.sub(repl, body)


class LuaParseError(ValueError):
    pass


def _tokenize(text):
    tokens = []
    pos, end = 0, len(text)
    match = _TOKEN.match
    while pos < end:
        m = match(text, pos)
        if not m:
            raise LuaParseError(f"unexpected character at offset {pos}: {text[pos:pos + 30]!r}")
        kind = m.lastgroup
        if kind != "ws":
            tokens.append((kind, m.group()))
        pos = m.end()
    return tokens


class _Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if tok[0] is None:
            raise LuaParseError("unexpected end of file")
        if value is not None and tok[1] != value:
            raise LuaParseError(f"expected {value!r}, got {tok[1]!r}")
        self.i += 1
        return tok

    def value(self):
        kind, text = self.take()
        if kind == "str":
            return _unescape(text[1:-1])
        if kind == "num":
            if text.lower().startswith(("0x", "-0x")):
                return int(text, 16)
            if re.fullmatch(r"-?\d+", text):
                return int(text)
            return float(text)
        if kind == "name":
            if text == "true":
                return True
            if text == "false":
                return False
            if text == "nil":
                return None
            if text in ("inf", "huge"):
                return float("inf")
            raise LuaParseError(f"unexpected name {text!r}")
        if text == "{":
            return self.table()
        raise LuaParseError(f"unexpected token {text!r}")

    def table(self):
        result = {}
        n = 0
        while True:
            kind, text = self.peek()
            if text == "}":
                self.take()
                return result
            if text == "[":
                self.take()
                key = self.value()
                self.take("]")
                self.take("=")
                result[key] = self.value()
            elif kind == "name" and self.i + 1 < len(self.t) and self.t[self.i + 1][1] == "=":
                self.take()
                self.take("=")
                result[text] = self.value()
            else:
                n += 1
                result[n] = self.value()
            if self.peek()[1] in (",", ";"):
                self.take()


def parse_saved_variables(text):
    """Returns {variable_name: value} for every top-level assignment in the file."""
    for bom in ("\ufeff", "\xef\xbb\xbf"):   # UTF-8 byte order mark, as text or as Latin-1 bytes
        if text.startswith(bom):
            text = text[len(bom):]
    p = _Parser(_tokenize(text))
    out = {}
    while p.peek()[0] is not None:
        kind, name = p.take()
        if kind != "name":
            raise LuaParseError(f"expected a variable name, got {name!r}")
        p.take("=")
        out[name] = p.value()
    return out
