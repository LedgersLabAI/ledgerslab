"""Which characters of a file are code, and which are comments or text.

The findings check (runtime/qa_verify.py) accepts only code as proof. ``code_only``
gives the same text, the same length and the same lines, with every character of a
comment, a docstring or a string replaced by ``HIDDEN``. Anything it can't read for
certain is hidden, so a mistake here leaves a finding standing."""
from __future__ import annotations

import io
import re
import tokenize

HIDDEN = "\0"
SCRIPT = (".js", ".mjs", ".cjs")
READS = (".py", *SCRIPT, ".css")      # markup, data and shell mix prose with code: nothing there is proof
# What can stand before a regular expression. After a value, ``++`` or ``--``, "/" divides.
_BEFORE_REGEX = re.compile(r"(?:^|[(,=:\[!&|?{;*%~^<>]|(?<!\+)\+|(?<!-)-"
                           r"|(?<![.\w$])(?:return|typeof|case|in|of|delete|void|throw|else|do|await|yield))$")
_BEFORE_TEST = re.compile(r"(?<![.\w$])(?:if|while|for|with)$")
_REGEX = re.compile(r"(?:^|[(,=:\[!&|?{};+\-*%~^<>]|\b(?:return|typeof|case|in|of|delete|void|throw|else|do))$")
_REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/")


def readable(name: str) -> bool:
    return str(name).endswith(READS)


def code_only(name: str, text: str) -> str:
    spans = None
    if name.endswith(".py"):
        spans = _python(text)
    elif readable(name):
        spans = _script(text, css=name.endswith(".css"))
    return _hide(text, [(0, len(text))] if spans is None else spans)


def _hide(text: str, spans: list) -> str:
    out = list(text)
    for a, b in spans:
        out[a:b] = [c if c.isspace() else HIDDEN for c in out[a:b]]
    return "".join(out)


def _python(text: str) -> list | None:
    starts = [0]
    for row in text.split("\n"):
        starts.append(starts[-1] + len(row) + 1)
    hidden = {getattr(tokenize, k) for k in ("COMMENT", "STRING", "FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END",
                                             "TSTRING_START", "TSTRING_MIDDLE", "TSTRING_END")
              if hasattr(tokenize, k)}
    try:
        return [(starts[t.start[0] - 1] + t.start[1], starts[t.end[0] - 1] + t.end[1])
                for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type in hidden]
    except (tokenize.TokenError, SyntaxError, IndexError):
        return None


def _script(text: str, css: bool) -> list | None:
    """Comments, strings, template text and regular expressions. None when it can't be read
    for certain: the file ends inside one of them, or a "/" could mean two things."""
    spans, i, size = [], 0, len(text)
    nested = []                 # one brace count for each open ``${`` of a template
    tests = []                  # for each open "(": whether it holds the test of an if or a loop
    before = ""                 # the end of the code so far, without its comments
    while i < size:
        c, start = text[i], i
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                return None
            i = end + 2
            spans.append((start, i))
            continue
        if css and c not in "'\"":
            i += 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = size if end < 0 else end
            spans.append((start, i))
            continue
        if not css and (text.startswith(("<!--", "-->", "#!"), i)):
            return None         # an old kind of comment, or a first line for the shell
        if c in "'\"":
            i += 1
            while i < size and text[i] not in (c, "\n"):
                i += 2 if text[i] == "\\" else 1
            if i >= size or text[i] == "\n":
                return None
            i += 1
        elif c == "`" or (c == "}" and nested and nested[-1] == 0):
            if c == "}":
                nested.pop()
            i += 1
            while i < size and text[i] != "`" and not text.startswith("${", i):
                i += 2 if text[i] == "\\" else 1
            if i >= size:
                return None
            if text[i] == "`":
                i += 1
            else:
                nested.append(0)
                i += 2
                spans.append((start, i))
                before = "("     # an expression starts here
                continue
        elif c == "/" and before.rstrip().endswith("}"):
            return None         # division after an object, a regular expression after a block
        elif c == "/" and _BEFORE_REGEX.search(before.rstrip()):
            if not (found := _REGEX.match(text, i)):
                return None
            i = found.end()
        else:
            if nested and c in "{}":
                nested[-1] += 1 if c == "{" else -1
            if c == "(":
                tests.append(bool(_BEFORE_TEST.search(before.rstrip())))
            if c == ")" and tests and tests.pop():
                c = ";"         # a statement starts after the test
            before = (before + c)[-40:]
            i += 1
            continue
        spans.append((start, i))
        before = "x"            # a value
    return None if nested else spans
