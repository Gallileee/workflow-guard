"""Does an ``actions/github-script`` step fail for a commenter who can't write? (WG010)

A permission check is often written in JavaScript::

    const { data } = await github.rest.repos.getCollaboratorPermissionLevel({
      ...context.repo,
      username: context.actor,
    });
    if (!['admin', 'write'].includes(data.permission)) {
      core.setFailed(`${context.actor} may not do this`);
    }

``run`` follows such a script on paper for a commenter who can't write: ``context.actor`` and the
commenter's login are a stranger (equal to no name written down), ``author_association`` is the
association given, ``context.eventName`` is ``issue_comment`` and everything else in ``context``
is unknown. ``getCollaboratorPermissionLevel`` about the stranger answers
``permission``/``role_name`` ``none`` or ``read`` (``user.permissions`` all false but ``pull``)
or throws a 404 for someone who isn't a collaborator (an error with ``status`` 404, which ``catch
(e)`` and ``.catch(e => ...)`` get); any other call answers something unknown and may throw
something unknown. ``throw x`` and ``Promise.reject(x)`` throw ``x``. It follows
``const``/``let``/``var`` (with object and array patterns: ``{ a, b: { c } = {}, ...rest }``,
``[a, , b = 1, ...rest]``; also in parameters and ``for...of``), assignments, ``if``/``else``,
``return``, ``throw``, ``try``/``catch``/``finally``, ``core.setFailed`` (the step fails at the
end), ``core.setOutput``, ``process.exit``, and the expressions around them: ``!``, ``&&``,
``||``, ``??``, ``? :``, ``===``/``!==``/``==``/``!=``, ``+``, ``-``, ``*``, ``typeof``, template
strings, ``.includes``/``.indexOf``/``.toLowerCase``/``.trim``/``.startsWith``/ ``.endsWith``,
``String``/``Boolean``/``JSON.stringify``, ``Promise.all`` (the list it's given),
``Object.keys``/``values``/``entries``, ``core.group`` (its function runs), and promises:
``.then``/``.catch``/``.finally`` run their handler on the outcome, ``Promise.allSettled`` (a
literal list), ``Promise.resolve``/``reject`` (see ``_settle`` for what rejects and what throws).
Without ``await`` a promise is a value (``_Promise``) until it's awaited or handled; what an
``async`` function or a handler does after its first ``await`` then runs at an unknown time
(``_later``). A write to a property of an object of the script's own (``o.x = v``, ``o['x'] =
v``, ``o.a.b = v``) changes it where nothing else can see the object; otherwise every name that
can becomes unknown (see ``_put``). What a call that isn't followed is given is no longer known:
a function may run at any time, so what it writes is unknown from there on (``_touch``), and an
object may change (``_escape``). An unknown value may be undefined (reading a property of it may
throw) or an object that got lost (``_lose``). A condition it can't decide goes both ways.
Functions (``function f(a, b = 1) {}``, ``async function``, arrow functions with an expression or
a block) run where they are called, with their own parameters and declarations and the names of
the place where they were written (see ``_Env``); ``.some``, ``.every``, ``.find``,
``.findIndex``, ``.filter``, ``.map`` and ``.forEach`` call their callback for each element of a
known list (on an unknown one: any number of calls, and an unknown result). ``for (const x of
list)`` runs once per element of a known list (a string, a Map's entries, a Set), and round after
round on an unknown one until no new state turns up; ``while (test)`` and ``for (init; test;
update)`` run round after round while the test may be true (see ``_loop``). A name that keeps
taking new values in a loop (a counter) becomes unknown after 8 (see ``_widen``); ``break`` and
``continue`` work in every loop. ``const``/``let`` in a block (``{ }``, a branch, a loop body,
``try``/``catch``/``finally``) or a loop's head, and the ``catch`` name, are that block's own
(see ``_scoped``); ``var`` and function statements are the function's. ``x++``, ``--o.n`` and the
other forms write the number one up or down; ``<``, ``>``, ``<=`` and ``>=`` compare two numbers
or two strings. ``switch`` starts at the first case that may be equal (see ``_switch``), and
``for await`` may throw in any round.
``do...while``, ``for...in``, classes, recursion past 8 calls,
patterns on the left of an assignment and a default that may throw or change something make the
script unknown.

``${{ }}`` in the script is pasted in before it runs; its value (see
``conditions.stranger_text``) is put where it stands, inside a string or not.

``scripts/differential.py`` compares all this with Node on random scripts. The answer that must
never be wrong is ``Result.fails``: a check that doesn't stop everyone would go unreported.
"""

from __future__ import annotations

import json
import math
import operator
import posixpath
import re
from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass, field, replace
from functools import lru_cache

from .conditions import STRANGER, UNKNOWN


class Unsupported(Exception):
    """The script uses something this evaluator doesn't follow."""


class _Undefined:
    def __repr__(self) -> str:
        return "undefined"


UNDEFINED = _Undefined()
_MARK = "\x01"  # around the number of a ${{ }} pasted into the script
_MAX_PATHS = 64
_PERMISSION_CALL = re.compile(r"getCollaboratorPermissionLevel")


@dataclass
class Result:
    """How the script ends for a stranger, over every path."""

    fails: bool
    """Every path fails the step (an uncaught throw, ``core.setFailed``, ``process.exit(1)``)."""
    asked: bool
    """A permission API call about the commenter was followed."""
    outputs: list[dict[str, object]] = field(default_factory=list)
    """The step's outputs on each path where it succeeds (``core.setOutput``, and ``result``
    from ``return``)."""


def run(
    script: str,
    values: Mapping[int, object],
    association: str,
    encoding: str = "json",
    read: Callable[[str], str | None] | None = None,
) -> Result | None:
    """Follows ``script`` with ``values[n]`` for the n-th ``${{ }}`` (see ``paste``); None if
    it uses something the evaluator doesn't follow. ``read(path)`` gives the text of a file of
    the repository (a path relative to its root, with ``/``) or None, for ``require``."""
    try:
        return _follow(script, values, association, encoding, read)
    except (Unsupported, RecursionError, OverflowError):
        return None
    finally:
        _READ[0] = None
        _forget()


def _follow(
    script: str,
    values: Mapping[int, object],
    association: str,
    encoding: str,
    read: Callable[[str], str | None] | None,
) -> Result:
    _READ[0] = read
    _forget()
    _HOME[:] = [""]
    _DEPTH[0] = 0
    program = _Parser(_tokens(script, values)).program()
    if any(n.kind == "expr" and n.value.value == "use strict" for n in program):  # type: ignore[union-attr]
        raise Unsupported("strict mode")
    _FINAL[0] = program[-1] if program else None
    _REWRITTEN.update(_rewritten(program))
    env = _Env({}, {}, False, False).opened(_cells({"context"}), _context(association))
    ends = _block(program, [_enter(env, {"context"}, program)], last=True)
    if any(end.kind in ("break", "continue") for end in ends):
        raise Unsupported("break outside a loop or switch")
    awaited: list[_End] = []
    for end in ends:  # github-script awaits what the script returns
        if end.kind == "return" and isinstance(end.value, _Promise):
            p = end.value
            if p.hangs:
                _stop(end.env)
            awaited.append(
                _End("return", end.env, p.value) if p.ok else _End("throw", end.env.throwing(p.value))
            )
        else:
            awaited.append(end)
    ends = awaited
    successes: list[dict[str, object]] = []
    ends += [_End("exit_ok", e) for e in _STOPPED]
    for end in ends:
        if (end.kind in ("throw", "exit_fail") or end.env.failed) and not _RESCUED:
            continue
        outputs = dict(end.env.outputs)
        if end.kind == "return":
            outputs["result"] = _result_text(end.value, encoding)
        elif end.kind == "normal":
            # github-script writes it last, whatever the script put there
            outputs["result"] = _result_text(UNDEFINED, encoding)
        if outputs not in successes:
            successes.append(outputs)
    return Result(not successes, any(end.env.asked for end in ends), successes)


def _forget() -> None:
    """Drops what one ``run`` keeps outside its envs."""
    _WORK[0] = 0
    _MODULES.clear()
    _PINNED.clear()
    _COPIES.clear()
    _LOST.clear()
    _LOST_FNS.clear()
    _LOOSE.clear()
    _LOOSE_OUTPUTS.clear()
    _RUNNING.clear()
    _UNHANDLED.clear()
    _STOPPED.clear()
    _RESCUED.clear()
    _HANGS[0] = 0
    _FINAL[0] = None
    _REWRITTEN.clear()


def paste(script: str, expressions: list[tuple[int, int]]) -> str:
    """The script with each ``${{ }}`` (given as (start, end) offsets) replaced by a mark with
    its number, for ``run``."""
    parts, pos = [], 0
    for n, (start, end) in enumerate(expressions):
        parts += [script[pos:start], f"{_MARK}{n}{_MARK}"]
        pos = end
    return "".join(parts) + script[pos:]


# --- tokens ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    kind: str  # name, num, str, tmpl, regex, op, mark
    value: object
    newline: bool = field(default=False, compare=False)  # a line break before it


_PUNCT = sorted(
    [
        ">>>=", "===", "!==", "...", "**=", "<<=", ">>=", ">>>", "||=", "&&=", "??=",
        "=>", "==", "!=", "<=", ">=", "&&", "||", "??",
        "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "**", "<<", ">>",
        "{", "}", "(", ")", "[", "]", ";", ",", ".", "<", ">", "+", "-", "*", "/", "%", "!",
        "?", ":", "=", "&", "|", "^", "~",
    ],
    key=len,
    reverse=True,
)  # fmt: skip
# A / after one of these starts a regex; after anything else (a value) it divides. (After ``)``,
# as in ``if (x) /y/.test(z)``, it's taken to divide.)
_REGEX_AFTER = {
    "(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "&&", "||", "??", "=>", "===", "!==",
    "==", "!=", "<", ">", "<=", ">=", "+", "-", "*", "%", "...", "+=", "||=", "&&=", "??=", "return",
    "typeof", "in", "void", "case", "await", "throw", "else", "delete", "instanceof",
}  # fmt: skip
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "f": "\f", "v": "\v"}


_NUMBER = re.compile(r"0[xX][0-9a-fA-F_]+|\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?")
_WORD = re.compile(r"[\w$]+")


Lexeme = tuple[str, object]


def lex(text: str, values: Mapping[int, object]) -> list[Lexeme]:
    """The kinds and values of a script's tokens, for a reader that doesn't run it. A template is a list
    of its texts and, for each ``${...}``, the tokens inside.
    ``values``: as for ``run``. Raises ``Unsupported``."""

    def template(text: str, i: int, values: Mapping[int, object]) -> tuple[list[object], int]:
        parts, end = _template_parts(text, i, values)
        return [lex(p[0], values) if isinstance(p, tuple) else p for p in parts], end

    return [(token.kind, token.value) for token in _tokens(text, values, template)]


def _tokens(
    text: str,
    values: Mapping[int, object],
    template: Callable[[str, int, Mapping[int, object]], tuple[list[object], int]] | None = None,
) -> list[_Token]:
    """The tokens; each knows whether a line break came before it (for ``return``)."""
    count = 0
    tokens: list[_Token] = []
    i = 0
    newline = False
    while i < len(text):
        c = text[i]
        if tokens and len(tokens) > count:
            last = tokens[-1]
            tokens[-1] = _Token(last.kind, last.value, newline)
            newline = False
        count = len(tokens)
        if c.isspace():
            newline |= c == "\n"
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise Unsupported("unclosed comment")
            newline |= "\n" in text[i:end]
            i = end + 2
        elif c == _MARK:
            end = text.index(_MARK, i + 1)
            tokens.append(_Token("mark", values.get(int(text[i + 1 : end]), UNKNOWN)))
            i = end + 1
        elif c in "'\"":
            value, i = _string(text, i, values)
            tokens.append(_Token("str", value))
        elif c == "`":
            parts, i = (template or _template)(text, i, values)
            tokens.append(_Token("tmpl", parts))
        elif c.isdigit() or (c == "." and i + 1 < len(text) and text[i + 1].isdigit()):
            m = _NUMBER.match(text, i)
            assert m is not None
            number = m.group(0).replace("_", "")
            tokens.append(
                _Token("num", float(int(number, 16)) if number[:2].lower() == "0x" else float(number))
            )
            i += len(m.group(0))
            if re.match(r"0[0-9_]", m.group(0)) or i < len(text) and (text[i].isalnum() or text[i] in "_$"):
                raise Unsupported("a BigInt or an old-style number")
        elif c.isalpha() or c in "_$":
            m = _WORD.match(text, i)
            assert m is not None
            tokens.append(_Token("name", m.group(0)))
            i += len(m.group(0))
        elif c == "/" and (not tokens or _regex_may_start(tokens)):
            i = _skip_regex(text, i)
            tokens.append(_Token("regex", UNKNOWN))
        else:
            op = next((p for p in _PUNCT if text.startswith(p, i)), None)
            if op is None:
                raise Unsupported(f"unexpected {c!r}")
            tokens.append(_Token("op", op))
            i += len(op)
    return tokens


def _regex_may_start(tokens: list[_Token]) -> bool:
    prev = tokens[-1]
    if prev.kind == "name" and len(tokens) > 1 and tokens[-2].value in (".", "?."):
        return False  # a property: o.in / 2
    return prev.kind in ("op", "name") and prev.value in _REGEX_AFTER


def _skip_regex(text: str, i: int) -> int:
    i += 1
    in_class = False
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n":
            break
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            i += 1
            while i < len(text) and text[i].isalpha():
                i += 1
            return i
        i += 1
    raise Unsupported("unclosed regex")


def _string(text: str, i: int, values: Mapping[int, object]) -> tuple[object, int]:
    quote = text[i]
    i += 1
    parts: list[object] = [""]
    while i < len(text) and text[i] != quote:
        c = text[i]
        if c == "\n":
            raise Unsupported("newline in a string")
        if c == "\\":
            nxt = text[i + 1 : i + 2]
            if nxt in ("x", "u"):
                m = re.match(r"x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]{1,6})\}", text[i + 1 :])
                if m is None:
                    raise Unsupported("escape")
                parts.append(chr(int(m.group(1) or m.group(2) or m.group(3), 16)))
                i += 1 + len(m.group(0))
                continue
            if nxt.isdigit() and (nxt != "0" or text[i + 2 : i + 3].isdigit()):
                raise Unsupported("an octal escape")
            parts.append("" if nxt == "\n" else _ESCAPES.get(nxt, nxt))
            i += 2
            continue
        if c == _MARK:
            end = text.index(_MARK, i + 1)
            parts.append(values.get(int(text[i + 1 : end]), UNKNOWN))
            i = end + 1
            continue
        parts.append(c)
        i += 1
    if i >= len(text):
        raise Unsupported("unclosed string")
    return _join(parts), i + 1


def _join(parts: list[object]) -> object:
    """Strings and pasted values side by side: a string, a pasted value standing alone, or
    UNKNOWN."""
    pieces = [p for p in parts if p != ""]
    if len(pieces) == 1 and not isinstance(pieces[0], str):
        return pieces[0]
    if all(isinstance(p, str) for p in pieces):
        return "".join(pieces)  # type: ignore[arg-type]
    return UNKNOWN


def _template(text: str, i: int, values: Mapping[int, object]) -> tuple[list[object], int]:
    """A template string as a list of strings and expressions."""
    parts, end = _template_parts(text, i, values)
    return [
        _Parser(_tokens(p[0], values)).expression_only() if isinstance(p, tuple) else p for p in parts
    ], end


def _template_parts(text: str, i: int, values: Mapping[int, object]) -> tuple[list[object], int]:
    """A template string as a list of strings and expression sources (in tuples)."""
    i += 1
    parts: list[object] = []
    current: list[object] = [""]
    while i < len(text) and text[i] != "`":
        c = text[i]
        if c == "\\":
            nxt = text[i + 1 : i + 2]
            if nxt in ("x", "u"):
                raise Unsupported("escape")
            current.append("" if nxt == "\n" else _ESCAPES.get(nxt, nxt))
            i += 2
        elif text.startswith("${", i):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            if depth:
                raise Unsupported("unclosed ${")
            parts += [_join(current), (text[i + 2 : j - 1],)]
            current = [""]
            i = j
        elif c == _MARK:
            end = text.index(_MARK, i + 1)
            current.append(values.get(int(text[i + 1 : end]), UNKNOWN))
            i = end + 1
        else:
            current.append(c)
            i += 1
    if i >= len(text):
        raise Unsupported("unclosed template")
    parts.append(_join(current))
    return parts, i + 1


# --- the tree ----------------------------------------------------------------------------------------


@dataclass
class _Node:
    kind: str
    value: object = None
    children: tuple = ()
    mentioned: set[str] | None = field(default=None, repr=False, compare=False)  # see _mentions
    effects: _Effects | None = field(default=None, repr=False, compare=False)  # see _effects
    quiet: bool | None = field(default=None, repr=False, compare=False)  # see _quiet


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens, self.i = tokens, 0

    def peek(self, ahead: int = 0) -> _Token | None:
        j = self.i + ahead
        return self.tokens[j] if j < len(self.tokens) else None

    def is_op(self, *ops: str) -> bool:
        tok = self.peek()
        return tok is not None and tok.kind == "op" and tok.value in ops

    def is_name(self, *names: str) -> bool:
        tok = self.peek()
        return tok is not None and tok.kind == "name" and tok.value in names

    def take(self, op: str | None = None) -> _Token:
        tok = self.peek()
        if tok is None or (op is not None and not (tok.kind in ("op", "name") and tok.value == op)):
            raise Unsupported(f"expected {op!r}, got {tok!r}")
        self.i += 1
        return tok

    def program(self) -> list[_Node]:
        body = []
        while self.peek() is not None:
            body.append(self.statement())
        return body

    def expression_only(self) -> _Node:
        node = self.expression()
        if self.peek() is not None:
            raise Unsupported("extra tokens in ${}")
        return node

    def block(self) -> list[_Node]:
        self.take("{")
        body = []
        while not self.is_op("}"):
            if self.peek() is None:
                raise Unsupported("unclosed block")
            body.append(self.statement())
        self.take("}")
        return body

    def body(self) -> list[_Node]:
        return self.block() if self.is_op("{") else [self.statement()]

    def end(self) -> None:
        if self.is_op(";"):
            self.i += 1

    def statement(self) -> _Node:
        tok = self.peek()
        assert tok is not None
        if tok.kind == "op" and tok.value == "{":
            return _Node("block", self.block())
        if tok.kind == "op" and tok.value == ";":
            self.i += 1
            return _Node("block", [])
        if tok.kind == "name":
            word = tok.value
            if word in ("const", "let", "var"):
                self.i += 1
                decls = [self.declarator(word)]
                while self.is_op(","):
                    self.i += 1
                    decls.append(self.declarator(word))
                self.end()
                return _Node("block", decls)
            if word == "if":
                self.i += 1
                self.take("(")
                cond = self.expression()
                self.take(")")
                then = self.body()
                otherwise: list[_Node] = []
                if self.is_name("else"):
                    self.i += 1
                    otherwise = self.body()
                return _Node("if", cond, (then, otherwise))
            if word == "return":
                self.i += 1
                nxt = self.peek()
                # `return` then a line break returns undefined (a semicolon goes in there).
                bare = nxt is None or nxt.newline or self.is_op(";", "}")
                value = None if bare else self.expression()
                self.end()
                return _Node("return", value)
            if word == "throw":
                self.i += 1
                value = self.expression()
                self.end()
                return _Node("throw", value)
            if word == "try":
                self.i += 1
                attempt = self.block()
                name, handler, final = None, None, None
                if self.is_name("catch"):
                    self.i += 1
                    if self.is_op("("):
                        self.i += 1
                        name = self.take().value
                        self.take(")")
                    handler = self.block()
                if self.is_name("finally"):
                    self.i += 1
                    final = self.block()
                return _Node("try", name, (attempt, handler, final))
            if word == "function" or (word == "async" and self.peek(1) == _Token("name", "function")):
                node = self.function()
                if node.value is None:
                    raise Unsupported("a function statement without a name")
                return _Node("fundecl", node.value, node.children)
            if word == "for":
                return self.for_loop()
            if word == "while":
                self.i += 1
                self.take("(")
                test = self.expression()
                self.take(")")
                return _Node("loop", None, (None, test, None, self.body()))
            if word in ("break", "continue"):
                self.i += 1
                nxt = self.peek()
                if nxt is not None and nxt.kind == "name" and not nxt.newline:
                    raise Unsupported(f"{word} with a label")
                self.end()
                return _Node(word)
            if word == "switch":
                return self.switch()
            if word in ("do", "class", "with", "yield", "import"):
                raise Unsupported(word)
        node = self.expression()
        self.end()
        return _Node("expr", node)

    def switch(self) -> _Node:
        """A ``switch`` node: what's compared, and for each case its (test or None for
        ``default``, statements)."""
        self.take("switch")
        self.take("(")
        subject = self.expression()
        self.take(")")
        self.take("{")
        cases: list[tuple[_Node | None, list[_Node]]] = []
        while not self.is_op("}"):
            test = None
            if self.is_name("default"):
                self.i += 1
                if any(t is None for t, _ in cases):
                    raise Unsupported("two defaults")
            else:
                self.take("case")
                test = self.expression()
            self.take(":")
            body = []
            while not self.is_op("}") and not self.is_name("case", "default"):
                if self.peek() is None:
                    raise Unsupported("unclosed switch")
                body.append(self.statement())
            # Whether its name is there after the switch depends on the case that ran.
            if any(stmt.kind == "fundecl" for stmt in body):
                raise Unsupported("a function statement in a case")
            cases.append((test, body))
        self.take("}")
        return _Node("switch", subject, tuple(cases))

    def for_loop(self) -> _Node:
        """``for (const x of items)`` (a ``forof`` node; its last child: is it ``for await``?) or
        ``for (init; test; update)`` (a ``loop`` node with (init, test, update, body), each of the
        first three may be None)."""
        self.take("for")
        awaits = self.is_name("await")
        if awaits:
            self.i += 1
        self.take("(")
        start = self.i
        if self.is_name("const", "let", "var"):
            word = str(self.take().value)
            target = self.binding()
            if self.is_name("of"):
                self.i += 1
                iterable = self.expression()
                self.take(")")
                return _Node("forof", target, (iterable, self.body(), word, awaits))
            if self.is_name("in"):
                raise Unsupported("for...in")
            self.i = start
        if awaits:
            raise Unsupported("for await without of")
        init = None
        if self.is_name("const", "let", "var"):
            word = str(self.take().value)
            decls = [self.declarator(word)]
            while self.is_op(","):
                self.i += 1
                decls.append(self.declarator(word))
            init = _Node("block", decls)
        elif not self.is_op(";"):
            init = _Node("expr", self.expression())
        self.take(";")
        test = None if self.is_op(";") else self.expression()
        self.take(";")
        update = None if self.is_op(")") else self.expression()
        self.take(")")
        return _Node("loop", None, (init, test, update, self.body()))

    def function(self) -> _Node:
        """``[async] function [name](params) { body }``: a node with the name (or None) and
        (params, body, is_block, is_async)."""
        is_async = self.is_name("async")
        if is_async:
            self.i += 1
        self.take("function")
        name = None
        if (tok := self.peek()) is not None and tok.kind == "name":
            name = self.take().value
        params = self.params()
        return _Node("function", name, (params, self.block(), True, is_async))

    def params(self) -> _Node:
        """``(a, { b } = {}, ...rest)``: an array pattern the arguments are bound to."""
        self.take("(")
        return self.elements(")")

    def elements(self, close: str) -> _Node:
        """The inside of ``[a, , b = 1, ...rest]`` (or a parameter list) up to ``close``: an
        ``apattern`` node with ((target, default) or None for a hole, ...) and the rest target."""
        items: list[tuple[_Node, _Node | None] | None] = []
        rest = None
        while not self.is_op(close):
            if self.is_op(",") and close == "]":
                self.i += 1
                items.append(None)
                continue
            if self.is_op("..."):
                self.i += 1
                rest = self.binding()
                break
            items.append((self.binding(), self.default()))
            if not self.is_op(close):
                self.take(",")
        self.take(close)
        return _Node("apattern", (items, rest))

    def binding(self) -> _Node:
        """What a declaration, parameter or ``for...of`` binds: a name, ``{ ... }`` or
        ``[ ... ]``."""
        if self.is_op("{"):
            return self.pattern()
        if self.is_op("["):
            self.i += 1
            return self.elements("]")
        tok = self.take()
        if tok.kind != "name":
            raise Unsupported(f"unexpected {tok.value!r} in a binding")
        return _Node("name", tok.value)

    def default(self) -> _Node | None:
        if self.is_op("="):
            self.i += 1
            return self.assignment()
        return None

    def arrow(self) -> _Node:
        """``[async] x => body`` or ``[async] (a, b) => body``."""
        is_async = self.is_name("async")
        if is_async:
            self.i += 1
        if self.is_op("("):
            params = self.params()
        else:
            params = _Node("apattern", ([(_Node("name", self.take().value), None)], None))
        self.take("=>")
        if self.is_op("{"):
            return _Node("function", None, (params, self.block(), True, is_async))
        return _Node("function", None, (params, self.assignment(), False, is_async))

    def declarator(self, word: str) -> _Node:
        """A ``declare`` node: the value (or None) and (target, ``const``/``let``/``var``)."""
        target = self.binding()
        return _Node("declare", self.default(), (target, word))

    def pattern(self) -> _Node:
        """``{ a, b: c, d: { e } = {}, 'f-g': h, ...rest }``: (key, target, default) triples
        and the rest name."""
        self.take("{")
        pairs: list[tuple[object, _Node, _Node | None]] = []
        rest = None
        while not self.is_op("}"):
            if self.is_op("..."):
                self.i += 1
                rest = self.binding()
                if rest.kind != "name":
                    raise Unsupported("a pattern after ... in an object pattern")
                break
            tok = self.take()
            if tok.kind == "op":
                raise Unsupported("computed key")
            target = _Node("name", tok.value)
            if self.is_op(":"):
                self.i += 1
                target = self.binding()
            elif tok.kind != "name":
                raise Unsupported(f"{tok.value!r} without a name")
            pairs.append((_property(tok.value), target, self.default()))
            if not self.is_op("}"):
                self.take(",")
        self.take("}")
        return _Node("pattern", (pairs, rest))

    # expressions, lowest precedence first
    def expression(self) -> _Node:
        node = self.assignment()
        while self.is_op(","):
            self.i += 1
            node = _Node("seq", None, (node, self.assignment()))
        return node

    def assignment(self) -> _Node:
        start = self.i
        if self.is_name("async") and (nxt := self.peek(1)) is not None and not nxt.newline:
            self.i += 1
            arrow = self._arrow_ahead()
            self.i = start
            if arrow:
                return self.arrow()
        if self.is_op("(") or (self.peek() is not None and self.peek().kind == "name"):  # type: ignore[union-attr]
            if self._arrow_ahead():
                return self.arrow()
        self.i = start
        left = self.conditional()
        if self.is_op("=", "+=", "-=", "*=", "/=", "%=", "||=", "&&=", "??="):
            op = self.take().value
            right = self.assignment()
            return _Node("assign", op, (left, right))
        return left

    def _arrow_ahead(self) -> bool:
        tok = self.peek()
        if tok is not None and tok.kind == "name" and self.peek(1) == _Token("op", "=>"):
            return True  # (tokens compare by kind and value only)
        if not self.is_op("("):
            return False
        depth, j = 0, self.i
        while j < len(self.tokens):
            t = self.tokens[j]
            if t.kind == "op" and t.value in ("(", "[", "{"):
                depth += 1
            elif t.kind == "op" and t.value in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    return j + 1 < len(self.tokens) and self.tokens[j + 1] == _Token("op", "=>")
            j += 1
        return False

    def conditional(self) -> _Node:
        cond = self.binary(0)
        if self.is_op("?"):
            self.i += 1
            then = self.assignment()
            self.take(":")
            otherwise = self.assignment()
            return _Node("cond", None, (cond, then, otherwise))
        return cond

    _LEVELS = (
        ("??",),
        ("||",),
        ("&&",),
        ("|",),
        ("^",),
        ("&",),
        ("===", "!==", "==", "!="),
        ("<", ">", "<=", ">=", "instanceof", "in"),
        ("<<", ">>"),
        ("+", "-"),
        ("*", "/", "%"),
    )

    def binary(self, level: int) -> _Node:
        if level == len(self._LEVELS):
            return self.unary()
        node = self.binary(level + 1)
        ops = self._LEVELS[level]
        while (tok := self.peek()) is not None and tok.kind in ("op", "name") and tok.value in ops:
            self.i += 1
            node = _Node("binary", tok.value, (node, self.binary(level + 1)))
        return node

    def unary(self) -> _Node:
        if self.is_op("!", "-", "+", "~") or self.is_name("typeof", "void", "await", "delete"):
            op = self.take().value
            return _Node("unary", op, (self.unary(),))
        if self.is_op("++", "--"):
            op = self.take().value
            return _Node("update", (op, True), (self.unary(),))
        node = self.postfix(self.primary())
        tok = self.peek()
        if self.is_op("++", "--") and tok is not None and not tok.newline:
            self.i += 1
            return _Node("update", (tok.value, False), (node,))
        return node

    def postfix(self, node: _Node) -> _Node:
        """``node`` with what follows it; in a ``chain`` node when a ``?.`` in it may end it."""
        chain = False
        while True:
            if self.is_op(".", "?."):
                optional = self.take().value == "?."
                chain |= optional
                if self.is_op("("):
                    node = _Node("call", "?.", (node, *self.arguments()))
                    continue
                if self.is_op("["):
                    self.i += 1
                    key = self.expression()
                    self.take("]")
                    node = _Node("index", optional, (node, key))
                    continue
                node = _Node("optmember" if optional else "member", self.take().value, (node,))
            elif self.is_op("["):
                self.i += 1
                key = self.expression()
                self.take("]")
                node = _Node("index", False, (node, key))
            elif self.is_op("("):
                node = _Node("call", None, (node, *self.arguments()))
            elif (tok := self.peek()) is not None and tok.kind == "tmpl":
                raise Unsupported("tagged template")
            else:
                return _Node("chain", None, (node,)) if chain else node

    def arguments(self) -> list[_Node]:
        self.take("(")
        args = []
        while not self.is_op(")"):
            if self.is_op("..."):
                self.i += 1
                args.append(_Node("spread", None, (self.assignment(),)))
            else:
                args.append(self.assignment())
            if not self.is_op(")"):
                self.take(",")
        self.take(")")
        return args

    def primary(self) -> _Node:
        tok = self.take()
        if tok.kind in ("num", "str", "mark", "regex"):
            return _Node("literal", tok.value)
        if tok.kind == "tmpl":
            return _Node("template", tok.value)
        if tok.kind == "name":
            if tok.value in ("true", "false"):
                return _Node("literal", tok.value == "true")
            if tok.value == "null":
                return _Node("literal", None)
            if tok.value == "undefined":
                return _Node("literal", UNDEFINED)
            if tok.value == "new":
                callee = self.postfix_member(self.primary())
                args = self.arguments() if self.is_op("(") else []
                return _Node("new", None, (callee, *args))
            if tok.value == "function" or (tok.value == "async" and self.is_name("function")):
                self.i -= 1
                return self.function()
            if tok.value in ("class", "this", "super", "yield", "arguments"):
                raise Unsupported(str(tok.value))
            return _Node("name", tok.value)
        if tok.value == "(":
            node = self.expression()
            self.take(")")
            return node
        if tok.value == "[":
            items = []
            while not self.is_op("]"):
                if self.is_op("..."):
                    self.i += 1
                    items.append(_Node("spread", None, (self.assignment(),)))
                else:
                    items.append(self.assignment())
                if not self.is_op("]"):
                    self.take(",")
            self.take("]")
            return _Node("array", None, tuple(items))
        if tok.value == "{":
            pairs = []
            while not self.is_op("}"):
                if self.is_op("..."):
                    self.i += 1
                    pairs.append((None, self.assignment()))
                else:
                    key_tok = self.take()
                    if key_tok.kind == "op" and key_tok.value == "[":
                        raise Unsupported("computed key")
                    key = str(_property(key_tok.value))
                    if self.is_op(":"):
                        self.i += 1
                        pairs.append((key, self.assignment()))
                    elif self.is_op("("):
                        raise Unsupported("method")
                    else:
                        pairs.append((key, _Node("name", key)))
                if not self.is_op("}"):
                    self.take(",")
            self.take("}")
            return _Node("object", pairs)
        raise Unsupported(f"unexpected {tok.value!r}")

    def postfix_member(self, node: _Node) -> _Node:
        while self.is_op("."):
            self.i += 1
            node = _Node("member", self.take().value, (node,))
        return node


# --- running it on paper -------------------------------------------------------------------------


class _Marker:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


_UNSET = _Marker("unset")  # a const/let before its declaration ran (reading it throws)
_LAST: list[int] = [0]


def _fresh() -> int:
    """A number larger than every one given before."""
    _LAST[0] += 1
    return _LAST[0]


class _Cell:
    """Where one declared name keeps its value: each run of a block or a function makes new ones,
    so two names of the same spelling never share one (cells compare by identity)."""

    __slots__ = ("label", "name", "number", "word")

    def __init__(self, name: str, word: str) -> None:
        self.name, self.number = name, _fresh()
        # const, let (a catch name too), var (a parameter or a function statement too), or self:
        # a function expression's own name
        self.word = word
        self.label = f"{name}#{self.number}"

    def __str__(self) -> str:
        return self.label


def _cells(names: Iterable[str], word: str = "var") -> dict[str, _Cell]:
    """New cells for ``names``, declared with ``word`` (or, in a dict, each with its own)."""
    words = names if isinstance(names, dict) else dict.fromkeys(sorted(names), word)
    return {n: _Cell(n, w) for n, w in words.items()}


@dataclass
class _Env:
    """The state on one path. ``names`` holds every value there is (also the ones out of sight
    here: a caller's, a name an inner one hides, what a function kept), by cell; ``scope`` says
    which cell a name means at this place in the text. A function keeps the scope it was written
    in (``_Fn``) and runs with it. A name in no scope is a global, kept under its own spelling."""

    names: dict[str | _Cell, object]
    outputs: dict[str, object]
    failed: bool  # core.setFailed was called
    asked: bool  # the permission API was asked about the commenter
    reason: object = UNKNOWN  # on a path that throws: what is thrown (UNKNOWN everywhere else)
    scope: dict[str, _Cell] = field(default_factory=dict)

    def has(self, name: str | None) -> bool:
        """Is ``name`` one the script declared or wrote?"""
        return name in self.scope or name in self.names

    def get(self, name: str, default: object = None) -> object:
        cell = self.scope.get(name)
        if (name if cell is None else cell) in _LOOSE:
            return UNKNOWN
        if cell is None:
            return self.names.get(name, default)
        if cell not in self.names:
            raise Unsupported("a name whose value is gone")
        value = self.names[cell]
        return UNKNOWN if value is _UNSET else value

    def with_name(self, name: str, value: object) -> _Env:
        cell = self.scope.get(name, name)
        if cell in _LOOSE:  # code that isn't followed may write it at any time, and sees this
            return _escape(replace(self, names={**self.names, cell: UNKNOWN}), [value])
        return replace(self, names={**self.names, cell: value})

    def opened(self, cells: dict[str, _Cell], value: object) -> _Env:
        """This env with ``cells`` in sight, each holding ``value``."""
        names = {**self.names, **dict.fromkeys(cells.values(), value)}
        return replace(self, names=names, scope={**self.scope, **cells})

    def throwing(self, reason: object) -> _Env:
        """This env on a path that throws ``reason`` (what ``catch`` and ``.catch`` get)."""
        return replace(self, reason=reason)

    def caught(self) -> tuple[_Env, object]:
        """The env with nothing thrown any more, and what was thrown. Every place that stops a
        throw (``catch``, ``finally``, a rejection handler, ``Promise.allSettled``) takes it out,
        so a later throw that doesn't say what it throws is UNKNOWN, never an old error."""
        return self.throwing(UNKNOWN), self.reason

    def key(self, value: object = None, same: Set[str | _Cell] = frozenset()) -> tuple:
        """The state (and ``value``), the same for equal ones: also which names see the same object,
        not only equal ones. ``same``: names left out, because every env compared agrees on them."""
        # (envs compared are at the same place in the text, where ``scope`` is the same)
        seen: dict[int, int] = {}
        by_number = {
            (0, k) if isinstance(k, str) else (k.number, ""): v
            for k, v in self.names.items()
            if k not in same
        }
        cells = sorted(by_number)
        return (
            tuple(cells),
            tuple([_shape(by_number[c], seen) for c in cells]),
            tuple(sorted(self.outputs.items(), key=str)),
            self.failed,
            self.asked,
            _shape(self.reason, seen),
            _shape(value, seen),
        )


def _shape(value: object, seen: dict[int, int]) -> object:
    """``value`` with each object numbered the first time and only its number after; equal for
    values the script can't tell apart."""
    kind = type(value)
    if kind is str:
        return value
    if kind not in _HOLDERS:
        return (kind, repr(value) if kind is float else value)
    if (n := seen.get(id(value))) is not None:
        return n
    if kind is _Context and value:
        return kind, id(value)  # never changed, so what's in it needn't be looked at
    n = seen[id(value)] = len(seen)
    _spend(len(_inside(value)) >> 4)
    if isinstance(value, dict):
        return n, kind, tuple(value), tuple([_shape(v, seen) for v in value.values()])
    more = value.kind if isinstance(value, _Collection) else getattr(value, "ok", None)
    more = (more, getattr(value, "hangs", False))
    return n, kind, more, tuple([_shape(v, seen) for v in _inside(value)])


def _content(value: object) -> object:
    """Equal for values that look the same. (Not ``repr``: the text of ``x = [x, x]`` doubles
    each time, and a script could fill the memory with it.)"""
    return _shape(value, {})


class _Fn:
    """A function value (compared and shown by identity) with the names in sight where it was
    written: the cells of the ones it mentions, so it sees what they hold when it runs."""

    def __init__(self, node: _Node, env: _Env, name: str | None = None) -> None:
        self.node = node
        self.params, self.body, self.block, self.is_async = node.children
        self.name = name  # a function expression's own name, which only its body sees
        wanted = _mentions(node) | {_EXPORTED}
        self.scope = {n: cell for n, cell in env.scope.items() if n in wanted}
        self.home = _HOME[-1]  # the folder of the file it's in (for a require inside it)
        self.number = _fresh()

    def __repr__(self) -> str:
        return f"<function {self.number}>"


class _Promise:
    """A promise kept in a name (``const p = github.rest...()``), already settled on this path:
    fulfilled with ``value`` or rejected with it. Without ``await`` it's an object like any
    other (``p.data`` is undefined)."""

    def __init__(self, ok: bool, value: object, fns: tuple[_Fn, ...] = (), hangs: bool = False) -> None:
        self.ok, self.value = ok, value
        self.hangs = hangs  # it may never settle instead (see _stop)
        self.fns = fns  # the functions that may still be running (see _later)

    def __repr__(self) -> str:
        return f"<promise {'fulfilled' if self.ok else 'rejected'} {self.value!r}>"


# States in which the script may stop for good: it awaits a promise that never settles, and Node
# ends when nothing else is left to do (the step passes unless core.setFailed was called).
_STOPPED: list[_Env] = []
_HANGS: list[int] = [0]  # how often that happened


def _stop(env: _Env) -> None:
    _HANGS[0] += 1
    if not env.failed and all(env.outputs != e.outputs for e in _STOPPED):
        _STOPPED.append(replace(env, names={}, reason=UNKNOWN))


def _unwrap(values: list[tuple[_Env, object]]) -> tuple[list[tuple[_Env, object]], list[_Env]]:
    """What awaiting each value gives: a kept promise's value, or a throw with its reason."""
    fulfilled: list[tuple[_Env, object]] = []
    rejected: list[_Env] = []
    for e, v in values:
        if isinstance(v, _Promise) and v.hangs:
            _stop(e)
        if not isinstance(v, _Promise):
            fulfilled.append((e, v))
        elif v.ok:
            fulfilled.append((e, v.value))
        else:
            rejected.append(e.throwing(v.value))
    return fulfilled, rejected


_DEPTH: list[int] = [0]  # how many calls deep (one run at a time)
_MAX_DEPTH = 8
_WORK: list[int] = [0]  # what this run did so far (_spend)
_MAX_WORK = 100_000
_MAX_ROUNDS = 64  # rounds of one loop before it's given up on
_WIDEN_AFTER = 8  # values a name takes at a loop's start before it's widened to UNKNOWN
_CALLBACKS = {"some", "every", "find", "findIndex", "filter", "map", "forEach"}
_HANDLERS = {"then", "catch", "finally"}


@dataclass
class _End:
    kind: str  # normal, return, throw, exit_fail, exit_ok
    env: _Env
    value: object = None


class _Context(dict):
    """``context`` or an API's answer: known parts, and UNKNOWN for anything else."""


class _Partial(_Context):
    """An object of the script's own that may have other keys too: one written with ``...unknown``,
    or the answer about a stranger's permission."""


def _context(association: str) -> object:
    comment = _Context(user=_Context(login=STRANGER), author_association=association)
    sender = _Context(login=STRANGER)
    return _Context(
        actor=STRANGER,
        triggering_actor=STRANGER,
        eventName="issue_comment",
        repo=_Context(),
        issue=_Context(),
        payload=_Context(
            comment=comment,
            sender=sender,
            issue=_Context(user=_Context()),
            repository=_Context(owner=_Context()),
        ),
    )


def _truthy(value: object) -> bool | None:
    if value is UNKNOWN:
        return None
    if value is STRANGER:
        return True
    if value is UNDEFINED or value is None or value is False or value == "":
        return False
    if isinstance(value, float):
        return value != 0 and not math.isnan(value)
    return True


def _text(value: object) -> object:
    """``String(value)``."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if value is UNDEFINED:
        return "undefined"
    if isinstance(value, float):
        return _number_text(value)
    return UNKNOWN


def _number_text(value: float) -> object:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value != 0 and not 1e-6 <= abs(value) < 1e16:
        return UNKNOWN  # written with an exponent, or not exactly
    return str(int(value)) if value.is_integer() else repr(value)


def _property(key: object) -> object:
    """``key`` as the name of an object's property: ``o[1]`` is ``o['1']``."""
    return _text(key) if key is None or isinstance(key, (str, float, bool, _Undefined)) else UNKNOWN


def _index(key: object) -> int | None:
    """``key`` as an index of an array or a string, or None."""
    if isinstance(key, str) and key.isdecimal() and key.isascii() and str(int(key)) == key:
        return int(key)
    if isinstance(key, float) and key.is_integer() and key >= 0:
        return int(key)
    return None


def _ordered(value: dict) -> bool:
    """Do the keys come in the order they were written? (Ones like '1' come first.)"""
    return not any(_index(k) is not None for k in value)


def _json(value: object) -> object:
    """``JSON.stringify(value)``."""
    if value is UNDEFINED:
        return UNDEFINED
    if isinstance(value, str):
        if any("\ud800" <= c <= "\udfff" for c in value):
            return UNKNOWN  # half of a pair: written as an escape
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float) and not math.isfinite(value):
        return "null"
    if value is None or isinstance(value, (bool, float)):
        return _text(value)
    if isinstance(value, (list, dict)):
        _spend(1 + (len(value) >> 4))
    if isinstance(value, list):
        items = ["null" if v is UNDEFINED or isinstance(v, _Fn) else _json(v) for v in value]
        return UNKNOWN if any(not isinstance(i, str) for i in items) else "[" + ",".join(items) + "]"  # type: ignore[arg-type]
    if isinstance(value, dict) and not isinstance(value, _Context):
        if not _ordered(value):
            return UNKNOWN
        items = [(k, _json(v)) for k, v in value.items() if v is not UNDEFINED and not isinstance(v, _Fn)]
        if any(not isinstance(v, str) for _, v in items):
            return UNKNOWN
        return "{" + ",".join(f"{_json(k)}:{v}" for k, v in items) + "}"
    return UNKNOWN


def _result_text(value: object, encoding: str) -> object:
    """The ``result`` output for a returned value: JSON unless ``result-encoding: string``."""
    if value is UNDEFINED:
        return "undefined" if encoding == "string" else ""
    text = _text(value) if encoding == "string" else _json(value)
    return text if isinstance(text, str) else UNKNOWN


def _output_text(value: object) -> object:
    """What ``core.setOutput`` writes: a string as it is, anything else as JSON."""
    if isinstance(value, str) or value is STRANGER:
        return value
    if value is UNDEFINED or value is None:
        return ""
    text = _json(value)
    return text if isinstance(text, str) else UNKNOWN


def _equal(a: object, b: object, strict: bool) -> bool | None:
    if a is UNKNOWN or b is UNKNOWN:
        return None
    if a is STRANGER or b is STRANGER:
        other = b if a is STRANGER else a
        return None if other is STRANGER else False
    if isinstance(a, _Global) or isinstance(b, _Global):
        return None
    if type(a) is type(b):
        if isinstance(a, (list, dict, _Collection)):
            return a is b
        return a == b
    if strict:
        return False
    nullish = (type(None), _Undefined)
    if isinstance(a, nullish) or isinstance(b, nullish):
        return isinstance(a, nullish) and isinstance(b, nullish)
    if isinstance(a, (bool, float)) and isinstance(b, (bool, float)):
        return a == b
    return None  # a string and a number, an object and a string: converted first


# The names every array, string, function, promise, Map, Set, number or object has.
_METHODS = frozenset(
    """__defineGetter__ __defineSetter__ __lookupGetter__ __lookupSetter__ __proto__ add anchor apply
    arguments at big bind blink bold call caller catch charAt charCodeAt clear codePointAt concat
    constructor copyWithin delete difference endsWith entries every fill filter finally find findIndex
    findLast findLastIndex fixed flat flatMap fontcolor fontsize forEach get getOrInsert
    getOrInsertComputed has hasOwnProperty includes indexOf intersection isDisjointFrom isPrototypeOf
    isSubsetOf isSupersetOf isWellFormed italics join keys lastIndexOf length link localeCompare map
    match matchAll name normalize padEnd padStart pop propertyIsEnumerable push reduce reduceRight repeat
    replace replaceAll reverse search set shift size slice small some sort splice split startsWith strike
    sub substr substring sup symmetricDifference then toExponential toFixed toLocaleLowerCase
    toLocaleString toLocaleUpperCase toLowerCase toPrecision toReversed toSorted toSpliced toString
    toUpperCase toWellFormed trim trimEnd trimLeft trimRight trimStart union unshift valueOf values
    with""".split()
)
# ... and which of them an array, a string, a Map and a Set have (with _OBJECT_METHODS).
_OF_KIND = {
    "list": """at concat copyWithin entries every fill filter find findIndex findLast findLastIndex flat
    flatMap forEach includes indexOf join keys lastIndexOf length map pop push reduce reduceRight reverse
    shift slice some sort splice toReversed toSorted toSpliced unshift values with""".split(),
    "str": """anchor at big blink bold charAt charCodeAt codePointAt concat endsWith fixed fontcolor
    fontsize includes indexOf isWellFormed italics lastIndexOf length link localeCompare match matchAll
    normalize padEnd padStart repeat replace replaceAll search slice small split startsWith strike sub
    substr substring sup toLocaleLowerCase toLocaleUpperCase toLowerCase toUpperCase toWellFormed trim
    trimEnd trimLeft trimRight trimStart""".split(),
    "Map": """clear delete entries forEach get getOrInsert getOrInsertComputed has keys set size
    values""".split(),
    "Set": """add clear delete difference entries forEach has intersection isDisjointFrom isSubsetOf
    isSupersetOf keys size symmetricDifference union values""".split(),
}
_OBJECT_METHODS = frozenset(n for n in _METHODS if n.startswith("__")) | {
    "constructor", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
    "toString", "valueOf",
}  # fmt: skip
# Own methods JavaScript calls by itself.
_HOOKS = {"toString", "valueOf", "toJSON", "then", "__proto__"}


def _lacks(obj: object, name: str) -> bool:
    """Is ``name`` a method of something else that ``obj`` surely doesn't have?"""
    kind = obj.kind if isinstance(obj, _Collection) else "str" if obj is STRANGER else type(obj).__name__
    return kind in _OF_KIND and name in _METHODS - _OBJECT_METHODS and name not in _OF_KIND[kind]


def _units(text: str) -> int:
    """JavaScript's length of a string: UTF-16 code units."""
    return len(text) + sum(c > "\uffff" for c in text)


def _member(obj: object, key: object) -> object:
    if obj is _SHORT:
        return _SHORT
    if obj is None or obj is UNDEFINED:
        raise _Throw  # reading a property of null
    if obj is UNKNOWN or key is UNKNOWN or isinstance(obj, (_Marker, _Fn)):
        return UNKNOWN  # (a marker: a required file's own module/exports)
    if isinstance(obj, _Global):
        if obj.path == ("process",):
            return _Global(("process", "exit")) if key == "exit" else _Context() if key == "env" else UNKNOWN
        if obj.path != ("core",):
            return UNKNOWN
        if key == "ExitCode":
            return _Context(Success=0.0, Failure=1.0)
        if key in ("summary", "markdownSummary", "platform"):
            return _Context()
        return _Global(("core", str(key))) if key in _CORE_FUNCTIONS else UNKNOWN
    if isinstance(obj, dict):
        name = _property(key)
        if name in obj:
            return obj[name]
        return UNKNOWN if isinstance(obj, _Context) or name in _OBJECT_METHODS else UNDEFINED
    if isinstance(obj, (list, str)):
        if key == "length":
            return float(len(obj) if isinstance(obj, list) else _units(obj))
        if (i := _index(key)) is not None:
            if isinstance(obj, str) and _units(obj) != len(obj):
                return UNKNOWN
            return obj[i] if i < len(obj) else UNDEFINED
    if isinstance(obj, _Collection) and key == "size":
        return float(len(obj.pairs))
    if obj is STRANGER and (key == "length" or _index(key) is not None):
        return UNKNOWN
    return UNKNOWN if key in _METHODS else UNDEFINED


@dataclass(frozen=True)
class _Global:
    """``core``, ``process`` or a part of them (``core.setOutput``), wherever it's kept."""

    path: tuple[str, ...]


_FOLLOWED = {"core", "process"}
_CORE_FUNCTIONS = {
    "addPath", "debug", "endGroup", "error", "exportVariable", "getBooleanInput", "getIDToken", "getInput",
    "getMultilineInput", "getState", "group", "info", "isDebug", "notice", "saveState", "setCommandEcho",
    "setFailed", "setOutput", "setSecret", "startGroup", "warning",
}  # fmt: skip


_SHORT = _Marker("short")  # what a chain gives after a ?. on undefined or null, until it ends


class _Throw(Exception):
    """The expression throws (in this path)."""


_SPACE = " \t\n\r\v\f\xa0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(
    map(chr, range(0x2000, 0x200B))
)
_STRING_METHODS = {"toLowerCase", "toUpperCase", "trim", "toString", "trimStart", "trimEnd"}


class _Collection:
    """A ``Map`` (``pairs``) or ``Set`` (keys with no value), kept as an immutable list of
    entries in insertion order; ``set``/``add`` make a new one."""

    def __init__(self, kind: str, pairs: tuple[tuple[object, object], ...] = ()) -> None:
        self.kind, self.pairs = kind, pairs

    def __repr__(self) -> str:
        return f"{self.kind}({self.pairs!r})"

    def find(self, key: object) -> tuple[bool | None, object]:
        """Whether ``key`` is in it (None: may be) and its value (UNKNOWN if not sure)."""
        maybe = False
        for k, v in self.pairs:
            same = _equal(k, key, True)
            if k != k and key != key:
                same = True  # NaN is one key
            if same is True:
                return (None, UNKNOWN) if maybe else (True, v)
            if same is None:
                maybe = True
        return (None, UNKNOWN) if maybe else (False, UNDEFINED)

    def put(self, key: object, value: object) -> object:
        """A new one with ``key`` set; UNKNOWN when it may or may not be there already."""
        found, _ = self.find(key)
        if found is None:
            return UNKNOWN
        pairs = tuple((k, value if _equal(k, key, True) else v) for k, v in self.pairs)
        return _Collection(self.kind, pairs if found else (*pairs, (key, value)))


def _filled(kind: str, pairs: Iterable[tuple[object, object]]) -> list[object]:
    """A Map or Set of ``pairs``: one for each way the keys that may be equal can fall out."""
    made = [_Collection(kind)]
    for k, v in pairs:
        after: list[_Collection] = []
        for c in made:
            new = c.put(k, v)
            if isinstance(new, _Collection):
                after.append(new)
            elif kind == "Map" or len(made) > 4:
                return [UNKNOWN]
            else:
                after += [c, _Collection(kind, (*c.pairs, (k, v)))]
        made = after
    return list(made)


def _construct(callee: list[str] | None, args: list[object]) -> list[object]:
    """``new Map()``, ``new Map([[k, v]])``, ``new Set([...])``, each way it can come out;
    anything else is unknown."""
    items = args[0] if args else []
    if callee == ["Set"] and isinstance(items, list):
        return _filled("Set", ((item, True) for item in items))
    if (
        callee == ["Map"]
        and isinstance(items, list)
        and all(isinstance(i, list) and len(i) == 2 for i in items)
    ):
        return _filled("Map", ((i[0], i[1]) for i in items))  # type: ignore[index]
    return [UNKNOWN]


def _method(obj: object, name: str, args: list[object]) -> object:
    """A known method on a known value, or UNKNOWN."""
    if isinstance(obj, _Collection) and args and name in ("has", "get"):
        found, value = obj.find(args[0])
        if name == "has":
            return UNKNOWN if found is None else found
        return value
    if name in _STRING_METHODS and not args:
        if obj is STRANGER:
            return STRANGER
        if isinstance(obj, str):
            return {
                "toLowerCase": obj.lower(),
                "toUpperCase": obj.upper(),
                "trim": obj.strip(_SPACE),
                "trimStart": obj.lstrip(_SPACE),
                "trimEnd": obj.rstrip(_SPACE),
                "toString": obj,
            }[name]
        if name == "toString" and isinstance(obj, (bool, float)):
            return _text(obj)
        return UNKNOWN
    if name in ("includes", "indexOf") and len(args) == 1:
        item = args[0]
        if isinstance(item, float) and math.isnan(item):
            return UNKNOWN  # includes finds NaN, indexOf doesn't
        if isinstance(obj, list):
            found = [_equal(v, item, True) for v in obj]
            if True in found:
                return True if name == "includes" else float(found.index(True))
            if None in found:
                return UNKNOWN
            return False if name == "includes" else -1.0
        if isinstance(obj, str) and isinstance(item, str):
            at = obj.find(item)
            return at >= 0 if name == "includes" else float(_units(obj[:at]) if at >= 0 else -1)
        if obj is STRANGER and isinstance(item, str) and name == "includes":
            return UNKNOWN
        return UNKNOWN
    if (
        name in ("startsWith", "endsWith")
        and len(args) == 1
        and isinstance(obj, str)
        and isinstance(args[0], str)
    ):
        return obj.startswith(args[0]) if name == "startsWith" else obj.endswith(args[0])
    return UNKNOWN


def _stranger_permission() -> list[object]:
    """What ``getCollaboratorPermissionLevel`` answers about a stranger (it may also throw a
    404: ``_call_known`` adds that path). Fields that aren't here (``user.id``, ``headers``) are
    unknown, not undefined."""
    answers: list[object] = []
    for level in ("none", "read"):
        known = {"admin": False, "maintain": False, "push": False, "triage": False, "pull": level == "read"}
        user = _Partial(login=STRANGER, permissions=_Partial(known))
        data = _Partial(permission=level, role_name=level, user=user)
        answers.append(_Partial(status=200.0, data=data))
    return answers


@lru_cache(maxsize=1)
def _not_found() -> object:
    """The error ``getCollaboratorPermissionLevel`` throws for someone who isn't a
    collaborator: Octokit's ``RequestError`` for a 404 (``error.status``,
    ``error.response.status``); its message, headers and body aren't known."""
    return _Context(name="HttpError", status=404.0, response=_Context(status=404.0))


# A list of (env, value) on the paths where the expression has a value, and the envs where it
# throws.
Values = tuple[list[tuple[_Env, object]], list[_Env]]


def _eval(node: _Node, env: _Env) -> Values:
    """The value of ``node`` on each path, and the paths where it throws. A promise in it isn't
    awaited: what's still running runs while the rest of the script does (``_later``)."""
    out, thrown = _eval_now(node, env)
    if any(isinstance(v, _Promise) and v.fns for _, v in out):
        return _parked((out, thrown), env)
    return out, thrown


def _spend(work: int) -> None:
    """Counts work against the script's budget; one is about an expression, or 16 values looked at."""
    _WORK[0] += work
    if _WORK[0] > _MAX_WORK:
        raise Unsupported("takes too long to follow")


def _eval_now(node: _Node, env: _Env) -> Values:
    """``_eval`` where whoever gets the value awaits it at once."""
    _spend(1)
    kind = node.kind
    if kind == "literal":
        return [(env, node.value)], []
    if kind == "template":
        return _template_value(node.value, env)  # type: ignore[arg-type]
    if kind == "name":
        name = str(node.value)
        if env.names.get(env.scope.get(name, name)) is _UNSET:
            return [(env, UNKNOWN)], [env]  # before its const/let ran
        if name in _FOLLOWED and not env.has(name):
            return [(env, _Global((name,)))], []
        return [(env, env.get(name, UNKNOWN))], [env] if _undeclared(name, env) else []
    if kind == "member":
        if node.value in ("GITHUB_WORKSPACE", "exports"):
            path = _callee_path(node)
            if path == ["process", "env", "GITHUB_WORKSPACE"] and not env.has("process"):
                return [(env, _WORKSPACE)], []
            if path == ["module", "exports"] and env.get("module") is _MODULE:
                exported = env.get(_EXPORTED)
                return [(env, UNKNOWN if exported is _LOADED else exported)], []
        return _read(node.children[0], env, lambda v: _member(v, node.value))
    if kind == "chain":
        return _map1(node.children[0], env, lambda v: UNDEFINED if v is _SHORT else v)
    if kind == "optmember":
        return _map1(
            node.children[0],
            env,
            lambda v: _SHORT if v is None or v is UNDEFINED else _member(v, node.value),
        )
    if kind == "index":
        if node.value:
            if not _quiet(node.children[1]):
                raise Unsupported("a ?.[key] that changes something")
            return _map2(
                node.children[0],
                node.children[1],
                env,
                lambda o, k: _SHORT if o is None or o is UNDEFINED else _element(o, _key(k)),
            )
        out, thrown = _seq(list(node.children), env, lambda vals: vals)
        read: list[tuple[_Env, object]] = []
        for e, (obj, key) in out:  # type: ignore[misc]
            if obj is UNKNOWN or obj is None or obj is UNDEFINED:
                thrown.append(e)  # it is, or may be, undefined
            if obj is not None and obj is not UNDEFINED:
                read.append((e, _element(obj, _key(key))))
        return read, thrown
    if kind == "array":
        return _seq(list(node.children), env, _array)
    if kind == "object":
        pairs = node.value  # type: ignore[assignment]
        return _seq(
            [v for _, v in pairs],  # type: ignore[misc]
            env,
            lambda vals: _make_object([k for k, _ in pairs], vals),  # type: ignore[misc]
        )
    if kind == "unary":
        return _unary(node, env)
    if kind == "update":
        return _update(node, env)
    if kind == "binary":
        return _binary(node, env)
    if kind == "cond":
        out, thrown = _eval(node.children[0], env)
        values: list[tuple[_Env, object]] = []
        for e, cond in out:
            test = _truthy(cond)
            for branch, take in ((node.children[1], test is not False), (node.children[2], test is not True)):
                if take:
                    more, err = _eval(branch, e)
                    values += more
                    thrown += err
        return values, thrown
    if kind == "assign":
        return _assign(node, env)
    if kind == "seq":
        out, thrown = _eval(node.children[0], env)
        values = []
        for e, _ in out:
            more, err = _eval(node.children[1], e)
            values += more
            thrown += err
        return values, thrown
    if kind == "call":
        return _promised(node, env) if _kept(node, env) else _call(node, env)
    if kind == "new":
        callee = _callee_path(node.children[0])
        return _new(node, callee, env)
    if kind == "spread":
        return _eval(node.children[0], env)
    if kind == "function":
        return [(env, _Fn(node, env, node.value))], []  # type: ignore[arg-type]
    raise Unsupported(kind)


def _key(value: object) -> object:
    return _property(value) if not isinstance(value, float) else value


def _make_object(keys: list[str | None], values: list[object]) -> object:
    """An object literal; after ``...unknown`` (``...context.repo``) the keys written later are
    still known and the others unknown."""
    result: dict[str, object] = {}
    partial = False
    for key, value in zip(keys, values, strict=True):
        if key is None:
            if isinstance(value, _Context):
                result, partial = {**value}, True  # its other keys may hide the ones before
            elif isinstance(value, dict):
                result.update(value)
            elif isinstance(value, (list, str)) and value:
                raise Unsupported("a list in an object")
            elif value is UNKNOWN or value is STRANGER:
                result, partial = {}, True  # unknown keys, which may hide the ones before
        else:
            _check_hook(key, value)
            result[key] = value
    return _Partial(result) if partial else result


def _map1(child: _Node, env: _Env, fn) -> Values:  # noqa: ANN001
    out, thrown = _eval(child, env)
    values = []
    for e, v in out:
        try:
            values.append((e, fn(v)))
        except _Throw:
            thrown.append(e)
    return values, thrown


def _read(obj: _Node, env: _Env, fn) -> Values:  # noqa: ANN001
    """``_map1`` for a property of ``obj``: where that's unknown it may be undefined, and reading
    a property of it throws."""
    out, thrown = _eval(obj, env)
    values = []
    for e, v in out:
        if v is UNKNOWN:
            thrown.append(e)
        try:
            values.append((e, fn(v)))
        except _Throw:
            thrown.append(e)
    return values, thrown


def _map2(left: _Node, right: _Node, env: _Env, fn) -> Values:  # noqa: ANN001
    return _seq([left, right], env, lambda vals: fn(*vals))


class _Args(list):
    """Arguments (or elements) after a spread of something unknown: there may be more, and which
    is where isn't known."""


def _seq(nodes: list[_Node], env: _Env, fn) -> Values:  # noqa: ANN001
    """Evaluates ``nodes`` left to right on every path; ``fn`` makes one value of them (raising
    _Throw where that throws). ``...list`` gives its elements; of something unknown, an
    ``_Args``. A value waits in a cell of its own while the nodes after it run, so what they
    change is seen (``[o, (o.x = 1, 2)]``)."""
    states: list[tuple[_Env, list[object]]] = [(env, [])]
    thrown: list[_Env] = []
    waiting: list[_Cell] = []
    last = max((n for n, node in enumerate(nodes) if not _quiet(node)), default=0)
    for n, node in enumerate(nodes):
        cell = _Cell("(waiting)", "var") if n < last else None  # a node after it may change things
        if cell is not None:
            waiting.append(cell)
        nxt = []
        for e, vals in states:
            out, err = _eval(node, e)
            thrown += err
            for e2, v in out:
                vals2: list[object] = vals
                if node.kind != "spread":
                    more = [v]
                else:
                    try:
                        items = _iterate(v)
                    except _Throw:
                        thrown.append(e2)
                        continue
                    if isinstance(items, list):
                        more = items
                    else:
                        more, vals2 = [], _Args(vals)
                        _lose(v)
                if cell is not None and more and _objects(more):
                    e2 = replace(e2, names={**e2.names, cell: more})
                    more = [_Waiting(cell, i) for i in range(len(more))]
                _spend((len(vals2) + len(more)) >> 6)
                nxt.append((e2, type(vals2)([*vals2, *more])))
        states = _cap(nxt)
    values: list[tuple[_Env, object]] = []
    for e, vals in states:
        ready = type(vals)(_arrived(e, v) for v in vals)
        e = _without(e, waiting)
        try:
            values.append((e, fn(ready)))
        except _Throw:
            thrown.append(e)
    return values, [_without(e, waiting) for e in thrown]


@dataclass
class _Waiting:
    """A value kept in ``cell`` (a list there) until the values after it are known."""

    cell: _Cell
    index: int


def _arrived(env: _Env, value: object) -> object:
    if not isinstance(value, _Waiting):
        return value
    held = env.names[value.cell]
    return held[value.index] if isinstance(held, list) else UNKNOWN


def _without(env: _Env, cells: list[_Cell]) -> _Env:
    if not any(c in env.names for c in cells):
        return env
    return replace(env, names={k: v for k, v in env.names.items() if k not in cells})


def _array(items: list[object]) -> object:
    """An array literal: unknown after a spread of something unknown."""
    if isinstance(items, _Args):
        _lose(items)
        return UNKNOWN
    return list(items)


def _quiet(node: object) -> bool:
    """Can evaluating ``node`` change nothing: no call, write, ``new`` or ``await`` in it (a
    function in it only runs when it's called)?"""
    if isinstance(node, (list, tuple)):
        return all(_quiet(n) for n in node)
    if not isinstance(node, _Node) or node.kind == "function":
        return True
    if node.quiet is None:
        node.quiet = (
            node.kind not in ("call", "new", "assign", "update")
            and not (node.kind == "unary" and node.value in ("await", "delete"))
            and _quiet(node.value)
            and _quiet(node.children)
        )
    return node.quiet


def _cap(items: list) -> list:
    if len(items) > _MAX_PATHS:
        raise Unsupported("too many paths")
    return items


def _template_value(parts: list[object], env: _Env) -> Values:
    nodes = [p if isinstance(p, _Node) else _Node("literal", p) for p in parts]

    def join(vals: list[object]) -> object:
        filled = [v for v in vals if v != ""]
        if len(filled) == 1 and filled[0] is STRANGER:
            return STRANGER  # `${login}` alone is the login
        texts = [_text(v) if not isinstance(v, str) else v for v in vals]
        return _joined(texts)

    return _seq(nodes, env, join)


def _unary(node: _Node, env: _Env) -> Values:
    op = node.value
    if op == "await":
        fulfilled, rejected, thrown = _settle(node.children[0], env)
        return fulfilled, thrown + rejected
    if op == "delete":
        return _delete(node.children[0], env)

    def apply(v: object) -> object:
        if op == "!":
            t = _truthy(v)
            return UNKNOWN if t is None else not t
        if op == "typeof":
            return _type(v)
        if op == "void":
            return UNDEFINED
        if op in ("-", "+") and isinstance(n := _number(v), float):
            return -n if op == "-" else n
        return UNKNOWN

    child = node.children[0]
    if op == "typeof" and child.kind == "name" and _undeclared(str(child.value), env):
        return [(env, UNKNOWN)], []  # doesn't throw
    return _map1(child, env, apply)


def _type(value: object) -> object:
    """``typeof value``."""
    if value is UNKNOWN or isinstance(value, (_Marker, _Global)):
        return UNKNOWN
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str) or value is STRANGER:
        return "string"
    if isinstance(value, float):
        return "number"
    if value is UNDEFINED:
        return "undefined"
    return "function" if isinstance(value, _Fn) else "object"


def _stops(op: object, left: object) -> bool | None:
    """Is ``left`` the value of ``left && right`` (or ``||``, ``??``)? None: it may be."""
    if op == "??":
        return None if left is UNKNOWN else (left is not None and left is not UNDEFINED)
    t = _truthy(left)
    return None if t is None else (t if op == "||" else not t)


def _binary(node: _Node, env: _Env) -> Values:
    op = node.value
    if op in ("&&", "||", "??"):
        out, thrown = _eval(node.children[0], env)
        values: list[tuple[_Env, object]] = []
        for e, left in out:
            stop = _stops(op, left)
            if stop is not False:
                values.append((e, left))  # the left side is the value
            if stop is not True:
                more, err = _eval(node.children[1], e)
                values += more
                thrown += err
        return values, thrown

    def apply(a: object, b: object) -> object:
        if op in ("===", "!==", "==", "!="):
            eq = _equal(a, b, op in ("===", "!=="))
            if eq is None:
                return UNKNOWN
            return eq if op in ("===", "==") else not eq
        if op in ("+", "-", "*"):
            return _arithmetic(op, a, b)
        if op in ("in", "instanceof") and (b is STRANGER or _type(b) not in (UNKNOWN, "object", "function")):
            raise _Throw
        if op in ("<", ">", "<=", ">="):
            if isinstance(a, float) and isinstance(b, float):
                return _COMPARE[op](a, b)
            if isinstance(a, str) and isinstance(b, str):  # JavaScript compares UTF-16 code units
                return _COMPARE[op](a.encode("utf-16-be"), b.encode("utf-16-be"))
            return UNKNOWN
        return UNKNOWN

    values, thrown = _map2(node.children[0], node.children[1], env, apply)
    if op in ("in", "instanceof"):
        thrown += [e for e, _ in values]  # the right side may not be an object
    return values, thrown


def _joined(texts: list[object]) -> object:
    """The strings one after the other; unknown if one is, or if it gets very long."""
    if any(not isinstance(t, str) for t in texts) or sum(map(len, texts)) > _MAX_TEXT:  # type: ignore[arg-type]
        return UNKNOWN
    return "".join(texts)  # type: ignore[arg-type]


_MAX_TEXT = 1_000_000


def _arithmetic(op: str, a: object, b: object) -> object:
    if op == "+" and (isinstance(a, str) or isinstance(b, str)):
        return _joined([_text(a), _text(b)])
    na, nb = _number(a), _number(b)
    if not isinstance(na, float) or not isinstance(nb, float):
        return UNKNOWN
    return na + nb if op == "+" else na - nb if op == "-" else na * nb


_COMPARE: dict[str, Callable[..., bool]] = {
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
}


def _number(value: object) -> object:
    """JavaScript's ``Number(value)`` where it's known: undefined is NaN, null 0, booleans 0/1;
    a string, an object or an unknown value is UNKNOWN."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, float):
        return value
    if value is None:
        return 0.0
    if value is UNDEFINED:
        return math.nan
    return UNKNOWN


def _update(node: _Node, env: _Env) -> Values:
    """``x++``, ``--o.n``: the target is read, the number one up or down is written through
    ``_assign`` (so a property of an object of the script is copy-on-write), and the value is
    the old number (postfix) or the new one (prefix)."""
    op, prefix = node.value  # type: ignore[misc]
    (target,) = node.children
    if target.kind not in ("name", "member", "index") or (
        target.kind == "index" and target.children[1].kind not in ("name", "literal")
    ):
        raise Unsupported("++ on that")  # the key would be evaluated twice
    out, thrown = _eval(target, env)
    values: list[tuple[_Env, object]] = []
    for e, old in out:
        n = _number(old)
        new = n + (1.0 if op == "++" else -1.0) if isinstance(n, float) else UNKNOWN
        written, err = _assign(_Node("assign", "=", (target, _Node("literal", new))), e)
        thrown += err
        values += [(e2, new if prefix else n) for e2, _ in written]
    return _cap(values), thrown


def _promised(node: _Node, env: _Env) -> Values:
    """``node``, a call that gives a promise (``_kept``), settled now: on each path the promise with
    its outcome; a rejection's reason waits in the promise, not in the env."""
    ran: list[_Fn] = []
    before = _HANGS[0]
    _RUNNING.append(ran)
    try:
        fulfilled, rejected, thrown = _settle(node, env)
    finally:
        _RUNNING.pop()
    hangs = _HANGS[0] > before
    callee = node.children[0]
    handled = callee.kind == "member" and str(callee.value) in _HANDLERS
    fns = tuple(dict.fromkeys(ran)) if handled or any(_waits(f) for f in ran) else ()
    out: list[tuple[_Env, object]] = [(e, _Promise(True, v, fns, hangs)) for e, v in fulfilled]
    for e in rejected:
        e2, reason = e.caught()
        out.append((e2, _Promise(False, reason, fns, hangs)))
    return out, thrown


_RUNNING: list[list[_Fn]] = []  # for each promise being settled, the functions that ran for it
_FINAL: list[_Node | None] = [None]  # the script's last statement: nothing runs after it


def _waits(fn: _Fn) -> bool:
    """Is there an ``await`` in ``fn`` itself: does a part of it run later?"""
    todo: list[object] = [fn.body]
    while todo:
        node = todo.pop()
        if isinstance(node, (list, tuple)):
            todo += node
        elif isinstance(node, _Node) and node.kind not in ("function", "fundecl"):
            if node.kind == "unary" and node.value == "await":
                return True
            if node.kind == "forof" and node.children[3]:
                return True
            todo += [node.value, *node.children]
    return False


def _later(env: _Env, promise: _Promise, before: _Env) -> list[tuple[_Env, object]]:
    """A promise that isn't awaited where it's made. Its functions were followed as if they had
    finished at once; really the script goes on after their first ``await``. So what they write is
    unknown from here on, and where they read something that may change until they run, so is what
    comes out of them."""
    if not promise.fns:
        return [(env, promise)]
    fns = list(promise.fns)
    steady = _steady(env, fns)
    env = _touch(env, fns)
    if steady:
        return [(env, _Promise(promise.ok, promise.value, (), promise.hangs))]
    _lose(promise.value)
    ends = [env] if env.failed == before.failed else [env, replace(env, failed=before.failed)]
    return [(e, _Promise(ok, UNKNOWN, (), promise.hangs)) for e in ends for ok in (True, False)]


def _steady(env: _Env, fns: list[_Fn]) -> bool:
    """Do ``fns`` (and the functions they can call) only read names that keep their value?"""
    todo, seen = list(fns), set()
    while todo:
        fn = todo.pop()
        if id(fn) in seen:
            continue
        seen.add(id(fn))
        for cell in fn.scope.values():
            value = env.names.get(cell, UNDEFINED)
            if isinstance(value, _Context) and cell.name == "context":
                continue
            if cell in _LOOSE or value is _UNSET:
                return False
            if cell.word not in ("const", "self") and cell.name in _REWRITTEN:
                return False
            objects, inner = _reach([value])
            if objects:
                return False
            todo += inner
        if any(name in env.names for name in _mentions(fn.node) if isinstance(name, str)):
            return False  # a global the script made
    return True


def _rebind(name: str, assigned: list[tuple[_Env, object]]) -> Values:
    """``name = value`` on each path: throws for a const, and may for a let that hasn't run yet
    (like reading it)."""
    values: list[tuple[_Env, object]] = []
    thrown: list[_Env] = []
    for e, v in assigned:
        cell = e.scope.get(name)
        if cell is not None and cell.word == "self":
            values.append((e, v))  # a function expression's own name: the write does nothing
            continue
        if cell is not None and (cell.word == "const" or e.names.get(cell) is _UNSET):
            thrown.append(e)
        if cell is None or cell.word != "const":
            values.append((e.with_name(name, v), v))
    return values, thrown


def _assign(node: _Node, env: _Env) -> Values:
    target, value = node.children
    if node.value != "=":
        return _assign_op(str(node.value)[:-1], target, value, env)
    path = _callee_path(target)
    if target.kind in ("member", "index") and not (
        path
        and len(path) >= 2
        and ((env.get(path[0]) is _MODULE and path[1] == "exports") or env.get(path[0]) is _EXPORTS)
    ):
        return _rooted(target, env, lambda node, e: _write(node, value, e))
    out, thrown = _eval(value, env)
    if target.kind == "name":
        values, refused = _rebind(str(target.value), out)
        return values, thrown + refused
    if path and len(path) >= 2:
        return [(_export(e, path[2:] if path[0] == "module" else path[1:], v), v) for e, v in out], thrown
    raise Unsupported("assignment target")


def _assign_op(op: str, target: _Node, value: _Node, env: _Env) -> Values:
    """``target op= value``: ``||=``, ``&&=`` and ``??=`` write only where the target doesn't
    decide."""
    if not _quiet(target) or target.kind not in ("name", "member", "index"):
        raise Unsupported(f"{op}= on that")  # the key would be evaluated twice
    out, thrown = _eval(target, env)
    values: list[tuple[_Env, object]] = []
    for e, left in out:
        if op in ("||", "&&", "??"):
            stop = _stops(op, left)
            if stop is not False:
                values.append((e, left))
            if stop is not True:
                more, err = _assign(_Node("assign", "=", (target, value)), e)
                values += more
                thrown += err
            continue
        changed, err = _eval(value, e)
        thrown += err
        for e2, right in changed:
            new = _arithmetic(op, left, right) if op in ("+", "-", "*") else UNKNOWN
            if target.kind != "name" and not _quiet(value):
                # The value may have put another object there, and the write goes to the old one.
                values.append((_spoil_all(e2), UNKNOWN))
                continue
            more, err = _assign(_Node("assign", "=", (target, _Node("literal", new))), e2)
            values += more
            thrown += err
    return _cap(values), thrown


def _locate(
    node: _Node, env: _Env, last: bool
) -> tuple[str, list[tuple[_Env, list[object], list[object]]], list[_Env]]:
    """Where ``obj.a[k].b`` is: its root name and, on each path, its keys (index keys are
    evaluated here, left to right) and ``chain``, what the root and each key but the last (or,
    with ``last``, each key) lead to, root's first. Reading a key of undefined or null throws."""
    steps: list[_Node] = []
    root = node
    while root.kind in ("member", "index"):
        steps.append(root)
        root = root.children[0]
    if root.kind != "name":
        raise Unsupported("assignment target")
    steps.reverse()
    states, thrown = _seq([s.children[1] for s in steps if s.kind == "index"], env, lambda vals: vals)
    found: list[tuple[_Env, list[object], list[object]]] = []
    for e, computed in states:
        given = iter(computed)  # type: ignore[call-overload]
        keys = [str(s.value) if s.kind == "member" else _key(next(given)) for s in steps]
        if _undeclared(str(root.value), e):
            thrown.append(e)
        name = str(root.value)
        chain = [_Global((name,)) if name in _FOLLOWED and not e.has(name) else e.get(name, UNKNOWN)]
        try:
            for key in keys if last else keys[:-1]:
                if chain[-1] is UNKNOWN:
                    thrown.append(e)  # it may be undefined
                chain.append(_element(chain[-1], key))
        except _Throw:
            thrown.append(e)
            continue
        found.append((e, chain, keys))
    return str(root.value), found, thrown


def _rooted(node: _Node, env: _Env, then: Callable[[_Node, _Env], Values]) -> Values:
    """``then`` for ``f().a.b``: with what ``f()`` gives under a name of its own."""
    steps: list[_Node] = []
    root = node
    while root.kind in ("member", "index"):
        steps.append(root)
        root = root.children[0]
    if root.kind == "name":
        return then(node, env)
    out, thrown = _eval(root, env)
    cell = _Cell("(object)", "const")
    node = _Node("name", cell.name)
    for step in reversed(steps):
        node = _Node(step.kind, step.value, (node, *step.children[1:]))
    values: list[tuple[_Env, object]] = []
    for e, held in out:
        more, err = then(node, e.opened({cell.name: cell}, held))
        values += [(replace(_without(e2, [cell]), scope=env.scope), v) for e2, v in more]
        thrown += [replace(_without(e2, [cell]), scope=env.scope) for e2 in err]
    return values, thrown


def _write(target: _Node, value: _Node, env: _Env) -> Values:
    """``obj.a.b = value`` (or ``obj[key]``): the keys first, then the value (JavaScript's order),
    then the write (``_put``). A promise worth keeping is kept in the property."""
    root, located, thrown = _locate(target, env, False)
    values: list[tuple[_Env, object]] = []
    for e, chain, keys in located:
        out, err = _eval(value, e)
        thrown += err
        for e2, v in out:
            if chain[-1] is UNKNOWN:
                thrown.append(e2)
            try:
                now = _current(e2, root, chain, keys[:-1])
                values.append((_put(e2, root, now, keys, v), v))
            except _Throw:
                thrown.append(e2)
    return _cap(values), thrown


def _current(env: _Env, root: str, chain: list[object], keys: list[object]) -> list[object]:
    """``chain`` (what ``root`` and each of ``keys`` led to before a value was evaluated) as it is
    now, where evaluating the value wrote to the same objects (``o.x = (o.y = 1, 2)``): their
    newest copies. Where the names lead to other objects now, ``chain`` as it was."""
    now = [env.get(root, UNKNOWN)]
    try:
        for key in keys:
            now.append(_member(now[-1], key))
    except _Throw:
        return chain
    same = all(_origin(a) is _origin(b) for a, b in zip(now, chain, strict=True))
    return now if same else chain


def _delete(target: _Node, env: _Env) -> Values:
    """``delete obj.a.b``: the key goes the way ``_put`` writes one; true."""
    if target.kind not in ("member", "index"):
        raise Unsupported("delete of that")
    root, located, thrown = _locate(target, env, False)
    values: list[tuple[_Env, object]] = []
    for e, chain, keys in located:
        if _is_process(chain[-1]):
            _RESCUED.add("process.exitCode")
        if chain[-1] is None or chain[-1] is UNDEFINED:
            thrown.append(e)  # deleting a property of undefined or null
            continue
        values.append((_change(e, root, chain, keys[:-1], _remove(chain[-1], keys[-1]), UNDEFINED), True))
    return _cap(values), thrown


def _put(env: _Env, root: str, chain: list[object], keys: list[object], value: object) -> _Env:
    """``root.k1.k2 = value``: ``chain`` holds what ``root`` and ``root.k1`` lead to
    (``_change``)."""
    if chain[-1] is None or chain[-1] is UNDEFINED:
        raise _Throw  # setting a property of undefined or null
    if isinstance(chain[-1], _Global) and env.has(root):
        raise Unsupported("a write to core or process under another name")
    if root == "process" and keys == ["exitCode"]:
        return replace(env, failed=isinstance(value, float) and value != 0)
    if isinstance(chain[-1], (str, float, bool)) or chain[-1] is STRANGER:
        return env  # does nothing (and throws in strict mode, see run)
    return _change(env, root, chain, keys[:-1], _set(chain[-1], keys[-1], value), value)


_COPIES: dict[int, tuple[object, object]] = {}  # id of a copy -> (the copy, what it's a copy of)


def _copy(old: object, new: object) -> object:
    """``new``, noted as the same object of the script as ``old`` after a change."""
    _COPIES[id(new)] = (new, _origin(old))
    return new


def _origin(value: object) -> object:
    """The first version of an object that writes have copied: the same one for each copy."""
    noted = _COPIES.get(id(value))
    return value if noted is None else noted[1]


def _set(obj: object, key: object, value: object) -> object:
    """A copy of ``obj`` with ``key`` set: a plain object of the script, or an array with an
    index up to its length (one past the end adds it); None for anything else."""
    if type(obj) in (dict, _Partial) and isinstance(name := _property(key), str):
        if name == "__proto__":
            return None
        _check_hook(name, value)
        return _copy(obj, type(obj)({**obj, name: value}))
    if type(obj) is list and (i := _index(key)) is not None and i <= len(obj):
        return _copy(obj, [*obj[:i], value, *obj[i + 1 :]])
    return None


def _check_hook(name: str, value: object) -> None:
    if name in _HOOKS and (name == "__proto__" or value is UNKNOWN or isinstance(value, _Fn)):
        raise Unsupported("a method JavaScript calls by itself")


def _remove(obj: object, key: object) -> object:
    """A copy of a plain object of the script without ``key``; None for anything else."""
    if type(obj) is dict and isinstance(name := _property(key), str):
        return _copy(obj, {k: v for k, v in obj.items() if k != name})
    return None


def _change(
    env: _Env, root: str, chain: list[object], keys: list[object], new: object, value: object
) -> _Env:
    """``chain[-1]`` (reached from ``root`` through ``keys``) is now ``new``, which holds
    ``value`` (None: a change not followed). Values are shared between paths and names, so the
    change makes new objects up to the root (copy-on-write); that's only right for objects of the
    script nothing else can see (``_alone``). Otherwise every name that can see one of them
    becomes unknown (``_spoil``); a change to anything else (``context``, ``github``, a function)
    makes the name unknown, as before."""
    if chain[-1] is UNKNOWN or new is None:
        _lose(value)
    if chain[-1] is UNKNOWN and _LOST:
        env = _spoil_all(env)  # it may be any object that got lost
    if not env.has(root):
        return env.with_name(root, UNKNOWN)  # github, core, process: not followed after that
    held = chain[0]
    if new is not None and env.get(root) is held and _alone(env, chain, value):
        for o, key in zip(reversed(chain[:-1]), reversed(keys), strict=True):
            new = _set(o, key, new)
            if new is None:
                break
        else:
            return env.with_name(root, new)
    env = _spoil(env, chain)
    return env.with_name(root, UNKNOWN) if env.get(root) is held else env


def _spoil(env: _Env, objects: list[object]) -> _Env:
    """Every name that can see one of ``objects`` becomes unknown."""
    ours = [o for o in objects if isinstance(o, (dict, list, _Collection))]
    if not ours:
        return env
    return _unknown(env, [k for k, v in env.names.items() if _references([v], ours)])


def _spoil_all(env: _Env) -> _Env:
    """Every name that can see an object of the script becomes unknown."""
    return _unknown(env, [k for k, v in env.names.items() if _objects([v])])


def _unknown(env: _Env, cells: Iterable[str | _Cell]) -> _Env:
    names = dict(env.names)
    for k in cells:
        _lose(names[k])
        names[k] = UNKNOWN
    return replace(env, names=names)


def _alone(env: _Env, chain: list[object], value: object) -> bool:
    """Is each object of ``chain`` seen once only (through the one before it), by every value
    the env holds, and not by ``value``? An object bound to two names, kept by an array, another
    object, a Map or Set or a promise is shared, and writing a copy of it would leave the others
    seeing the old one."""
    counts = _references(list(env.names.values()), chain)  # (a path that runs throws nothing)
    return all(n == 1 for n in counts.values()) and not _references([value], chain)


def _references(values: list[object], targets: list[object]) -> dict[int, int]:
    """How often each of ``targets`` (or another copy of it, ``_origin``) is reached from
    ``values``; only the ones reached are in it. What's inside a value reached twice is looked at
    once, which is enough to tell one from more than one: a target inside it is also reached
    through its own parent (or is that value)."""
    wanted = {id(_origin(t)) for t in targets}
    counts: dict[int, int] = {}
    seen: set[int] = set()
    todo = list(values)
    looked = len(todo)
    while todo:
        v = todo.pop()
        origin = id(_origin(v))
        if origin in wanted:
            counts[origin] = counts.get(origin, 0) + 1
        if id(v) in seen:
            continue
        seen.add(id(v))
        todo += (held := _inside(v))
        looked += len(held)
    _spend(looked >> 4)
    return counts


def _inside(value: object) -> list[object]:
    """The values ``value`` holds itself (a function holds names, not values: ``_Fn.scope``)."""
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, list):
        return value
    if isinstance(value, _Promise):
        return [value.value]
    if isinstance(value, _Collection):
        return [x for pair in value.pairs for x in pair]
    return []


_HOLDERS = frozenset({dict, list, _Context, _Partial, _Collection, _Promise, _Args})
"""The types of the values that hold others (see ``_inside``)."""
_REACHING = _HOLDERS | {_Fn}


# --- code that isn't followed -----------------------------------------------------------------------

# An unknown value may be an object or a function of the script that was read with an unknown key,
# kept by a name that became unknown, and so on.
_LOST: set[str] = set()  # not empty: some object of the script may be behind an unknown value
_LOST_FNS: dict[tuple, _Fn] = {}  # the functions that may be, by where and with which names written
# What a function given to code that isn't followed writes: unknown from then on (it may run at
# any time, any number of times).
_LOOSE: set[str | _Cell] = set()
_LOOSE_OUTPUTS: set[str] = set()
_REWRITTEN: set[str] = set()  # names the script (or a file it requires) assigns after declaring


def _reach(values: Iterable[object]) -> tuple[list[object], list[_Fn]]:
    """The objects of the script (not ``context`` and its parts) and the functions reached from
    ``values``, themselves too."""
    objects: list[object] = []
    fns: list[_Fn] = []
    seen: set[int] = set()
    todo = list(values)
    looked = len(todo)
    while todo:
        v = todo.pop()
        if id(v) in seen:
            continue
        seen.add(id(v))
        if isinstance(v, _Fn):
            fns.append(v)
        elif isinstance(v, (dict, list, _Collection)) and (type(v) is not _Context):
            objects.append(v)
        todo += (held := _inside(v))
        looked += len(held)
    _spend(looked >> 4)
    return objects, fns


def _objects(values: Iterable[object]) -> list[object]:
    return _reach(values)[0]


def _lose(value: object) -> None:
    """``value`` goes where it isn't followed: an unknown value may be it, or a part of it."""
    if isinstance(value, (str, float, bool)) or value is UNKNOWN or value is None:
        return
    objects, fns = _reach([value])
    if objects:
        _LOST.add("objects")
    _LOST_FNS.update(((id(f.node), *f.scope.values()), f) for f in fns if not _idle(f))


def _element(obj: object, key: object) -> object:
    """``_member``; with an unknown key, any part of ``obj`` may be behind the unknown result."""
    if key is UNKNOWN:
        for part in _inside(obj):
            _lose(part)
    return _member(obj, key)


def _escape(env: _Env, values: list[object], changes: bool = True) -> _Env:
    """``env`` after code that isn't followed got ``values``: the functions in them may run at any
    time (``_touch``) and, with ``changes``, it may change the objects."""
    objects, fns = _reach(values)
    if any(map(_is_process, values)):
        _RESCUED.add("process.exitCode")
    if fns:
        env = _touch(env, fns)
    if changes and objects:
        env = _spoil(env, objects)
    return env


def _call_unknown(env: _Env, args: list[object], changes: bool = True) -> Values:
    """A call to something unknown: it may throw, change what it's given and be any function
    that got lost."""
    if _LOST_FNS:
        env = _touch(env, list(_LOST_FNS.values()))
    if _LOST and changes:
        env = _spoil_all(env)
    env = _escape(env, args, changes)
    for a in args:
        _lose(a)
    return [(env, UNKNOWN)], [env]


@dataclass
class _Effects:
    """What running a function (or anything inside it) may change, from its text."""

    writes: set[str]  # names it assigns
    own: set[str]  # names declared in it
    changes: bool  # it may change an object it can see
    calls: set[str]  # names it calls
    outputs: set[str]  # core.setOutput
    ends: str | None  # why it can't run at an unknown time
    process: bool = False  # it may set process.exitCode
    hangs: bool = False  # it makes a promise that may never settle


def _idle(fn: _Fn) -> bool:
    """Does running ``fn`` change nothing the rest of the script can see?"""
    e = _effects(fn.node)
    seen = fn.scope.keys()
    return not (
        e.changes
        or e.writes & seen
        or e.writes - e.own
        or e.calls & seen
        or e.outputs
        or e.ends
        or e.process
        or e.hangs
    )


# Globals that don't change the objects they're given.
_GENTLE = {
    "github", "core", "console", "exec", "glob", "io", "process", "require", "JSON", "Math", "Number",
    "String", "Boolean", "Array", "Date", "Promise", "Buffer", "parseInt", "parseFloat", "isNaN",
    "isFinite", "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI", "fetch",
    "setTimeout", "setInterval", "setImmediate", "clearTimeout", "clearInterval", "queueMicrotask",
    "Intl", "RegExp", "Symbol", "BigInt", "crypto", "performance", "URL",
}  # fmt: skip
_GENTLE_OBJECT = {"keys", "values", "entries", "fromEntries", "is", "hasOwn", "getOwnPropertyNames"}
# Methods of arrays, strings, Maps and Sets that change nothing themselves.
_READING = {
    "at", "charAt", "charCodeAt", "codePointAt", "concat", "endsWith", "entries", "every", "filter",
    "find", "findIndex", "findLast", "findLastIndex", "flat", "flatMap", "forEach", "get", "has",
    "hasOwnProperty", "includes", "indexOf", "join", "keys", "lastIndexOf", "localeCompare", "map",
    "match", "matchAll", "normalize", "padEnd", "padStart", "reduce", "reduceRight", "repeat",
    "replace", "replaceAll", "search", "slice", "some", "split", "startsWith", "substr", "substring",
    "test", "toFixed", "toISOString", "toLowerCase", "toReversed", "toSorted", "toSpliced",
    "toString", "toUpperCase", "trim", "trimEnd", "trimStart", "valueOf", "values", "with",
}  # fmt: skip


def _gentle(path: list[str]) -> bool:
    return path[0] in _GENTLE or (path[0] == "Object" and len(path) == 2 and path[1] in _GENTLE_OBJECT)


def _effects(function: _Node) -> _Effects:
    """Worked out once per function."""
    if function.effects is not None:
        return function.effects
    found = _Effects(set(), set(_names(function.children[0])), False, set(), set(), None)
    called: set[int] = set()  # what's called, seen before what's in it
    todo: list[object] = [function.children]
    while todo:
        node = todo.pop()
        if isinstance(node, (list, tuple)):
            todo += node
            continue
        if not isinstance(node, _Node):
            continue
        if node.kind in ("member", "optmember", "index") and _callee_path(node.children[0]) == ["process"]:
            called.add(id(node.children[0]))  # a part of it, not process itself
        if node.kind == "name" and node.value == "process" and id(node) not in called:
            found.process = True
        if node.kind in ("assign", "update") or (node.kind == "unary" and node.value == "delete"):
            target = node.children[0]
            if _root(target) == "process":
                found.process = True
            if target.kind == "name":
                found.writes.add(str(target.value))
            else:
                found.changes = True
        elif node.kind == "declare":
            found.own.update(_names(node.children[0]))
        elif node.kind == "forof":
            found.own.update(_names(node.value))  # type: ignore[arg-type]
        elif node.kind == "function":
            found.own.update(_names(node.children[0]))
        elif node.kind == "fundecl":
            found.own.add(str(node.value))
            found.own.update(_names(node.children[0]))
        elif node.kind == "try" and node.value:
            found.own.add(str(node.value))
        elif node.kind in ("member", "optmember") and node.value == "setOutput" and id(node) not in called:
            found.ends = "core.setOutput under another name in a function that may run at any time"
        elif node.kind == "index" and _callee_path(node.children[0]) == ["core"]:
            found.ends = "core.setOutput under another name in a function that may run at any time"
        elif _callee_path(node) == ["process", "exit"] and id(node) not in called:
            found.ends = "process.exit under another name in a function that may run at any time"
        elif node.kind == "pattern" and any(key in ("setOutput", "exit") for key, _, _ in node.value[0]):  # type: ignore[index]
            found.ends = "core.setOutput under another name in a function that may run at any time"
        elif node.kind in ("call", "new"):
            callee, *args = node.children
            called.add(id(callee))
            path = _callee_path(callee)
            if node.kind == "new" and path == ["Promise"]:
                found.hangs |= not (args and args[0].kind == "function" and _always_settles(args[0]))
            if path == ["process", "exit"]:
                found.ends = "process.exit in a function that may run at any time"
            elif path and path[-1] == "setOutput":
                if args and args[0].kind == "literal" and isinstance(args[0].value, str):
                    found.outputs.add(args[0].value)
                else:
                    found.ends = "an unknown output in a function that may run at any time"
            if path and len(path) == 1:
                found.calls.add(path[0])
            reads = callee.kind in ("member", "optmember") and callee.value in _READING
            if not reads and not (path and _gentle(path)) and (args or callee.kind != "name"):
                found.changes = True
        todo += [node.value, *node.children]
    function.effects = found
    return found


def _rewritten(program: list[_Node]) -> set[str]:
    """The names ``program`` writes other than by declaring them once."""
    names: set[str] = set()
    todo: list[object] = [program]
    while todo:
        node = todo.pop()
        if isinstance(node, (list, tuple)):
            todo += node
        elif isinstance(node, _Node):
            if node.kind in ("assign", "update") and node.children[0].kind == "name":
                names.add(str(node.children[0].value))
            elif node.kind == "declare" and node.children[1] == "var":
                names.update(_names(node.children[0]))
            elif node.kind == "forof" and node.children[2] == "var":
                names.update(_names(node.value))  # type: ignore[arg-type]
            todo += [node.value, *node.children]
    return names


# Not empty: code that may run at any time may set process.exitCode to 0, whatever failed.
_RESCUED: set[str] = set()


def _is_process(value: object) -> bool:
    return isinstance(value, _Global) and value.path == ("process",)


def _touch(env: _Env, fns: list[_Fn]) -> _Env:
    """``env`` when ``fns`` (and the functions they can call) may run now or at any later time:
    what they write is unknown from here on."""
    todo, seen = list(fns), set()
    while todo:
        fn = todo.pop()
        if id(fn) in seen:
            continue
        seen.add(id(fn))
        if _idle(fn):
            continue
        effects = _effects(fn.node)
        if effects.ends is not None:
            raise Unsupported(effects.ends)
        _LOOSE_OUTPUTS.update(effects.outputs)
        if effects.process or (
            effects.changes and any(_is_process(env.names.get(c)) for c in fn.scope.values())
        ):
            _RESCUED.add("process.exitCode")
        if effects.hangs:
            _stop(env)  # whoever runs it may wait for it
        loose: set[str | _Cell] = set()
        for name in effects.writes:
            cell = fn.scope.get(name)
            if cell is not None:
                if cell.word not in ("const", "self"):
                    loose.add(cell)
            elif name not in effects.own:
                loose.add(name)
        held: list[object] = []
        for name, cell in fn.scope.items():
            if cell not in env.names:
                continue
            value = env.names[cell]
            held.append(value)
            # Can it get another value later: one the function would change or call?
            fixed = value is not _UNSET and (
                cell.word in ("const", "self") or (cell.name not in _REWRITTEN and value is not UNDEFINED)
            )
            if (effects.changes and (_objects([value]) or not fixed)) or (
                name in effects.calls and not fixed
            ):
                loose.add(cell)
        objects, inner = _reach(held)
        todo += inner
        if effects.changes:
            env = _spoil(env, objects)
        _LOOSE.update(loose)
        if changed := [c for c in loose if env.names.get(c, _UNSET) not in (_UNSET, UNKNOWN)]:
            env = _unknown(env, changed)
    if _LOOSE_OUTPUTS:
        env = replace(env, outputs={**env.outputs, **dict.fromkeys(sorted(_LOOSE_OUTPUTS), UNKNOWN)})
    return env


# Names that are there without a declaration: github-script's own, Node's and JavaScript's.
_SCRIPT_NAMES = {"github", "octokit", "context", "core", "exec", "glob", "io", "getOctokit"}
_GLOBAL_NAMES = _GENTLE | {
    "Object", "Map", "Set", "WeakMap", "WeakSet", "WeakRef", "Error", "TypeError", "RangeError",
    "SyntaxError", "ReferenceError", "URIError", "EvalError", "AggregateError", "Function", "Proxy",
    "Reflect",
    "Infinity", "NaN", "globalThis", "global", "__filename", "__dirname", "module", "exports",
    "URLSearchParams", "TextEncoder", "TextDecoder", "AbortController", "AbortSignal", "Uint8Array",
    "ArrayBuffer", "structuredClone", "btoa", "atob", "clearImmediate", "Headers", "Request", "Response",
    "FormData", "Blob", "arguments", "__original_require__", "escape", "unescape", "eval",
}  # fmt: skip


def _undeclared(name: str, env: _Env) -> bool:
    """May reading ``name`` throw because nothing declares it? (For a name that isn't known to be
    a global, or github-script's own names in a required file: it may still be there.)"""
    if env.has(name):
        return False
    if name in _SCRIPT_NAMES:
        return _EXPORTED in env.scope and name not in ("exec", "glob", "io", "core", "github")
    return name not in _GLOBAL_NAMES


def _callee_path(node: _Node) -> list[str] | None:
    parts = []
    while node.kind == "member":
        parts.append(str(node.value))
        node = node.children[0]
    if node.kind != "name":
        return None
    parts.append(str(node.value))
    return parts[::-1]


def _names(target: _Node) -> list[str]:
    """The names a binding target (a name, ``pattern`` or ``apattern``) declares."""
    if target.kind == "name":
        return [str(target.value)]
    if target.kind == "pattern":
        pairs, rest = target.value  # type: ignore[misc]
        subs = [sub for _, sub, _ in pairs]
    else:
        items, rest = target.value  # type: ignore[misc]
        subs = [item[0] for item in items if item is not None]
    if rest is not None:
        subs.append(rest)
    return [name for sub in subs for name in _names(sub)]


def _hoisted(body: object) -> tuple[set[str], set[str]]:
    """The names a function's (or the script's) body declares for all of it, wherever they stand:
    ``var`` and function statements; and which of them are function statements inside a block."""
    names: set[str] = set()
    nested: set[str] = set()
    top = list(body) if isinstance(body, list) else []
    todo = list(top)
    while todo:
        node = todo.pop()
        if isinstance(node, (list, tuple)):
            todo += node
            continue
        if not isinstance(node, _Node) or node.kind == "function":
            continue  # a nested function's names are its own
        if node.kind == "fundecl":
            if node.children[3] and not any(node is stmt for stmt in top):
                continue  # an async one in a block is the block's own (_declared)
            names.add(str(node.value))
            if not any(node is stmt for stmt in top):
                nested.add(str(node.value))
            continue
        if node.kind == "declare" and node.children[1] == "var":
            names.update(_names(node.children[0]))
        elif node.kind == "forof" and node.children[2] == "var":
            names.update(_names(node.value))  # type: ignore[arg-type]
        todo += [node.value, *node.children]
    return names, nested


def _enter(env: _Env, params: set[str], body: list[_Node]) -> _Env:
    """``env`` (with ``params`` in sight) where the body of a function, the script or a required
    file starts: every name it declares is there, ``var`` undefined, ``const``/``let`` unset."""
    hoisted, nested = _hoisted(body)
    lexical = _declared(body)
    if nested & (params | set(lexical)):
        raise Unsupported("a function statement in a block with the name of another")
    env = env.opened(_cells(hoisted - params), UNDEFINED)
    return env.opened(_cells(lexical), _UNSET)


def _leave(env: _Env, scope: dict[str, _Cell], mark: int, value: object = None) -> _Env:
    """``env`` back in ``scope``, without the cells made since ``mark`` (a number) that nothing
    can see any more: not ``scope``, nor a function reached from another cell, from what is
    thrown or from ``value`` (what the block or function gives)."""
    own = {c for c in env.names if isinstance(c, _Cell) and c.number > mark} - _PINNED
    own -= set(scope.values())
    if not own:
        return replace(env, scope=scope)
    todo = [v for c, v in env.names.items() if type(v) in _REACHING and c not in own] + [value, env.reason]
    seen: set[int] = set()
    looked = len(env.names) - len(own) + 2
    while todo:
        v = todo.pop()
        kind = type(v)
        if kind not in _REACHING or id(v) in seen:
            continue
        seen.add(id(v))
        if kind is _Fn:
            kept = own.intersection(v.scope.values())
            own -= kept
            todo += [env.names[c] for c in kept]
        else:
            todo += (held := _inside(v))
            looked += len(held)
    _spend(looked >> 4)
    return replace(env, names={c: v for c, v in env.names.items() if c not in own}, scope=scope)


def _mentions(function: _Node) -> set[str]:
    """Every name a function (or anything inside it) mentions; worked out once per function."""
    if function.mentioned is None:
        names: set[str] = set()
        todo: list[object] = [function.children]
        while todo:
            node = todo.pop()
            if isinstance(node, (list, tuple)):
                todo += node
            elif isinstance(node, _Node):
                if node.kind == "name":
                    names.add(str(node.value))
                todo += [node.value, *node.children]
        function.mentioned = names
    return function.mentioned


def _invoke(fn: _Fn, args: list[object], env: _Env) -> Values:
    """Calls ``fn``: its body runs with the names in sight where it was written, its parameters
    and its declarations; afterwards the caller's names are in sight again. What it wrote to
    names outside it stays."""
    if _DEPTH[0] >= _MAX_DEPTH:
        raise Unsupported("calls too deep")
    _DEPTH[0] += 1
    for ran in _RUNNING:
        ran.append(fn)
    _HOME.append(fn.home)
    mark = _fresh()

    def back(after: _Env, value: object = None) -> _Env:
        return _leave(after, env.scope, mark, value)

    try:
        params = set(_names(fn.params))
        inner = replace(env, scope=fn.scope)
        if fn.name is not None:
            inner = inner.opened(_cells({fn.name}, "self"), fn)
        try:
            inner = _bind(fn.params, args, inner.opened(_cells(params), UNKNOWN))
        except _Throw:
            return [], [env]  # a parameter pattern on undefined or null
        values: list[tuple[_Env, object]] = []
        thrown: list[_Env] = []
        if fn.block:
            for end in _block(fn.body, [_enter(inner, params, fn.body)]):
                if end.kind in ("exit_ok", "exit_fail", "break", "continue"):
                    raise Unsupported(f"{end.kind} inside a function")
                if end.kind == "throw":
                    thrown.append(back(end.env))
                else:
                    value = end.value if end.kind == "return" else UNDEFINED
                    values.append((back(end.env, value), value))
        else:
            out, err = _eval_now(fn.body, inner)
            values = [(back(e, v), v) for e, v in out]
            thrown = [back(e) for e in err]
        return values, thrown
    finally:
        _DEPTH[0] -= 1
        _HOME.pop()


def _start(fn: _Fn, args: list[object], env: _Env) -> Values:
    """Calls ``fn`` without awaiting it: an ``async`` one gives a promise and never throws."""
    if not fn.is_async:
        return _invoke(fn, args, env)
    ran: list[_Fn] = []
    before = _HANGS[0]
    _RUNNING.append(ran)
    try:
        out, err = _invoke(fn, args, env)
    finally:
        _RUNNING.pop()
    fns = tuple(dict.fromkeys(ran)) if any(_waits(f) for f in ran) else ()
    fulfilled, rejected = _unwrap(out)
    hangs = _HANGS[0] > before
    values: list[tuple[_Env, object]] = [(e, _Promise(True, v, fns, hangs)) for e, v in fulfilled]
    for e in rejected + err:
        e2, reason = e.caught()
        values.append((e2, _Promise(False, reason, fns, hangs)))
    return values, []


def _parked(out: Values, before: _Env) -> Values:
    """``out`` where nothing awaits a promise in it yet."""
    return [
        late for e, v in out[0] for late in (_later(e, v, before) if isinstance(v, _Promise) else [(e, v)])
    ], out[1]


def _callback(method: str, items: object, fn: _Fn, env: _Env) -> Values:
    """``items.some(fn)`` and the like: ``fn(item, index)`` for each element of a known list, in
    order (``some``, ``every``, ``find`` and ``findIndex`` stop at the answer); on something
    unknown any number of calls, and an unknown result."""
    if items is None or items is UNDEFINED:
        return [], [env]
    if items is not UNKNOWN and not isinstance(items, (list, _Context, _Collection, _Marker, _Global)):
        return [], [env]  # it has no such method
    if type(items) is not list:
        ends, thrown = _any_number(lambda e: _parked(_start(fn, [UNKNOWN, UNKNOWN, UNKNOWN], e), e), [env])
        _lose(items)
        return [(e, UNKNOWN) for e in ends], [*thrown, env]  # it may not have the method
    thrown: list[_Env] = []
    done: list[tuple[_Env, object]] = []
    cell = _Cell("(waiting)", "var")  # the elements and results so far, while fn runs
    states = [replace(env, names={**env.names, cell: [items, []]})]
    unsure = False
    for index in range(len(items)):
        nxt: list[_Env] = []
        for e in states:
            held = e.names[cell]
            if held is UNKNOWN:
                # fn changed the list or what's in it: from here on it's followed as an unknown one
                ends, err = _any_number(
                    lambda e2: _parked(_start(fn, [UNKNOWN, UNKNOWN, UNKNOWN], e2), e2), [e]
                )
                thrown += err
                done += [(e2, UNKNOWN) for e2 in ends]
                continue
            now, results = held  # type: ignore[misc]
            out, err = _parked(_start(fn, [now[index], float(index), now], e), e)
            thrown += err
            for e2, v in out:
                if method == "forEach":
                    e2 = _dropped(e2, v)
                held = e2.names[cell]
                if held is UNKNOWN:
                    _lose(v)
                    nxt.append(e2)
                    continue
                now, results = held  # type: ignore[misc]
                test = _truthy(v)
                if method in ("some", "every", "find", "findIndex") and test is not (method == "every"):
                    unsure |= test is None
                    answer = {"some": True, "every": False, "find": now[index], "findIndex": float(index)}
                    done.append((e2, UNKNOWN if unsure else answer[method]))
                    if unsure and method == "find":
                        _lose(now)
                    if test is not None:
                        continue
                nxt.append(replace(e2, names={**e2.names, cell: [now, [*results, v]]}))
        states = _cap(nxt)
    for e in states:
        held = e.names[cell]
        if held is UNKNOWN:
            done.append((e, UNKNOWN))
            continue
        now, results = held  # type: ignore[misc]
        answer = UNKNOWN if unsure else _combine(method, now, results)
        if answer is UNKNOWN:
            _lose(now)
        done.append((e, answer))
    seen: set[object] = set()
    values: list[tuple[_Env, object]] = []
    for e, v in done:
        e = _without(e, [cell])
        key = e.key(v)
        if key not in seen:
            seen.add(key)
            values.append((e, v))
    return _cap(values), [_without(e, [cell]) for e in thrown]


def _dropped(env: _Env, value: object) -> _Env:
    """``env`` when nothing keeps ``value``: a rejection nobody handles fails the step (a little
    later: not before a ``process.exit``)."""
    if not isinstance(value, _Promise) or value.ok:
        return env
    _UNHANDLED.append(True)
    return replace(env, failed=True)


_UNHANDLED: list[bool] = []  # not empty: some step failed that way


def _any_number(call: Callable[[_Env], Values], envs: list[_Env]) -> tuple[list[_Env], list[_Env]]:
    """The states after ``call`` ran any number of times (also never), and the ones it throws in."""
    history: dict[str | _Cell, set[object]] = {}
    seen: set[object] = set()
    mark = _fresh()
    ends, thrown = list(envs), []
    current = _unseen(_widen(envs, history, mark), seen)
    for _ in range(_MAX_ROUNDS):
        fresh = []
        for e in current:
            out, err = call(e)
            fresh += [e2 for e2, _ in out]
            thrown += err
        ends += fresh
        current = _unseen(_widen(fresh, history, mark), seen)
        if not current:
            return [e.env for e in _dedupe([_End("normal", e) for e in ends])], thrown
    raise Unsupported("a loop that doesn't settle")


def _method_call(obj: object, name: str, args: list[object], env: _Env) -> Values:
    """``obj.name(...args)`` on a value: a function of the script runs, a known method gives its
    result; anything else something unknown, and what it's given is no longer known."""
    if obj is None or obj is UNDEFINED:
        return [], [env]
    if _lacks(obj, name):
        return [], [_escape(env, args)]
    if isinstance(obj, dict) and isinstance(own := obj.get(name), _Fn):
        return _start(own, args, env)
    if isinstance(obj, _Global):
        return _call_known([*obj.path, name], args, env)
    if isinstance(obj, (_Fn, _Promise)):  # call, apply, bind; then in a chain with ?.
        return _call_unknown(env, [obj, *args])
    if name in _CALLBACKS and len(args) == 1 and isinstance(args[0], _Fn) and not isinstance(args, _Args):
        return _callback(name, obj, args[0], env)
    value = UNKNOWN if isinstance(args, _Args) else _method(obj, name, args)
    fns = _reach(args)[1]
    if value is not UNKNOWN and not fns:
        return [(env, value)], []
    if isinstance(obj, (list, str, _Collection)) or obj is STRANGER:
        if name in _READING:
            _lose(obj)
            for a in args:
                _lose(a)
            if any(_effects(f.node).changes for f in fns):
                env = _escape(env, [obj])  # it's given what's in the list, and may change that
            return [(_escape(env, args, False), UNKNOWN)], [env] if fns else []
        return _call_unknown(env, [obj, *args])
    return _call_unknown(env, args, name not in _READING)


# Methods that change an array, a Map or a Set in place; ``_changed`` follows some.
_CHANGES = {
    "push", "unshift", "pop", "shift", "splice", "sort", "reverse", "fill", "copyWithin",
    "set", "add", "delete", "clear",
}  # fmt: skip


def _root(node: _Node) -> str | None:
    """The name ``obj.a[k].b`` starts from, if it starts from one."""
    while node.kind in ("member", "index"):
        node = node.children[0]
    return str(node.value) if node.kind == "name" else None


def _change_call(callee: _Node, arg_nodes: list[_Node], env: _Env) -> Values:
    """``list.push(v)``, ``o.seen.add(v)`` on an array, a Map or a Set reached from a name: the
    object, then the arguments, then the change (``_change``: a Map under two names, say, makes
    both unknown). ``push``/``unshift`` give the new length, ``pop``/``shift`` what they take
    out; other changes leave the names that see it unknown. On anything else the call is
    unknown."""
    method = str(callee.value)
    root, located, thrown = _locate(callee.children[0], env, True)
    values: list[tuple[_Env, object]] = []
    for e, chain, keys in located:
        if chain[-1] is None or chain[-1] is UNDEFINED or chain[-1] is UNKNOWN:
            thrown.append(e)  # reading the method throws before the arguments run
            if chain[-1] is not UNKNOWN:
                continue
        out, err = _seq(list(arg_nodes), e, lambda vals: vals)
        thrown += err
        for e2, args in out:
            now = _current(e2, root, chain, keys)
            items = now[-1]
            if (type(items) is not list and not isinstance(items, _Collection)) or _lacks(items, method):
                more, err = _method_call(items, method, args, e2)  # type: ignore[arg-type]
                values += more
                thrown += err
                continue
            # The arguments put something else under the root: which object changes isn't
            # followed, so the root becomes unknown.
            moved = e2.get(root) is not now[0]
            known = not moved and not isinstance(args, _Args)
            new, result = _changed(items, method, args) if known else (None, UNKNOWN)  # type: ignore[arg-type]
            if new is items:
                values.append((e2, result))  # nothing to change
                continue
            if new is None:
                _lose(items)
                e2 = _escape(e2, args, False)  # type: ignore[arg-type]
            changed = _change(e2, root, now, keys, new, args)
            values.append((changed.with_name(root, UNKNOWN) if moved else changed, result))
    return _cap(values), thrown


def _changed(items: object, method: str, args: list[object]) -> tuple[object, object]:
    """An array, Map or Set after ``items.method(...args)`` (a copy, or None where it isn't
    followed) and what the call gives."""
    new: object = None
    result: object = UNKNOWN
    if isinstance(items, _Collection):
        if method in ("set", "add") and args and (method == "set") == (items.kind == "Map"):
            value = (args[1] if len(args) > 1 else UNDEFINED) if method == "set" else True
            new = items.put(args[0], value)
            if new is UNKNOWN:
                return None, UNKNOWN
            result = new
        elif method in ("delete", "clear"):
            found = items.find(args[0])[0] if args and method == "delete" else True
            if found is None or (method == "delete" and not args):
                return None, UNKNOWN
            if found is False:
                return items, False
            left = (
                () if method == "clear" else tuple(p for p in items.pairs if not _equal(p[0], args[0], True))
            )
            new, result = _Collection(items.kind, left), True if method == "delete" else UNDEFINED
        else:
            return None, UNKNOWN
        _copy(items, new)
        return new, result
    assert isinstance(items, list)
    if method in ("push", "unshift"):
        new = [*items, *args] if method == "push" else [*args, *items]
        result = float(len(new))  # type: ignore[arg-type]
    elif method in ("pop", "shift"):
        new = items[:-1] if method == "pop" else items[1:]
        result = (items[-1] if method == "pop" else items[0]) if items else UNDEFINED
    if new is not None:
        _copy(items, new)
    return new, result


def _surely_settles(args: list[object]) -> bool:
    """Does the function given to ``new Promise`` always call (or pass on to a timer) one of its
    parameters?"""
    if not args or not isinstance(fn := args[0], _Fn):
        return False
    return _always_settles(fn.node)


def _always_settles(function: _Node) -> bool:
    params, body, *_ = function.children
    return _settles(body, set(_names(params)) - _effects(function).writes)


_TIMERS = {"setTimeout", "setImmediate", "queueMicrotask"}


def _settles(node: object, names: set[str]) -> bool:
    """Does running ``node`` always call one of ``names``, before it may return?"""
    if isinstance(node, list):
        for stmt in node:
            if _settles(stmt, names):
                return True
            if _may_leave(stmt):
                return False
        return False
    if not isinstance(node, _Node):
        return False
    if node.kind in ("block", "expr", "return"):
        return _settles(node.value, names)
    if node.kind == "if":
        return all(_settles(branch, names) for branch in node.children)
    if node.kind == "cond":
        return all(_settles(branch, names) for branch in node.children[1:])
    if node.kind != "call" or node.value:
        return False
    callee, *args = node.children
    if callee.kind != "name":
        return False
    if callee.value in names:
        return True
    if callee.value not in _TIMERS or not args:
        return False
    if args[0].kind == "function":
        return _settles(args[0].children[1], names - set(_names(args[0].children[0])))
    return args[0].kind == "name" and args[0].value in names


def _may_leave(node: object) -> bool:
    """May ``node`` return (from the function it's in)?"""
    if isinstance(node, (list, tuple)):
        return any(map(_may_leave, node))
    if not isinstance(node, _Node) or node.kind in ("function", "fundecl"):
        return False
    return node.kind == "return" or _may_leave(node.value) or _may_leave(node.children)


def _new(node: _Node, callee: list[str] | None, env: _Env) -> Values:
    """``new Map(...)`` and ``new Set(...)`` are followed; anything else is unknown."""
    ours = callee is None or env.has(callee[0])
    states, thrown = _seq(list(node.children[0 if ours else 1 :]), env, lambda vals: vals)
    if callee is not None and _undeclared(callee[0], env):
        thrown.append(env)  # before the arguments run
    values: list[tuple[_Env, object]] = []
    for e, args in states:
        made = [UNKNOWN] if ours or isinstance(args, _Args) else _construct(callee, args)  # type: ignore[arg-type]
        if UNKNOWN not in made:
            values += [(e, value) for value in made]
            continue
        out, err = _call_unknown(e, args, ours)  # type: ignore[arg-type]
        thrown += err
        if callee == ["Promise"] and not ours and not _surely_settles(args):  # type: ignore[arg-type]
            out = [(e2, _Promise(ok, UNKNOWN, (), True)) for e2, _ in out for ok in (True, False)]
        values += out
    return values, thrown


def _combine(method: str, items: list[object], results: list[object]) -> object:
    tests = [_truthy(r) for r in results]
    if method == "some":
        return True if True in tests else (UNKNOWN if None in tests else False)
    if method == "every":
        return False if False in tests else (UNKNOWN if None in tests else True)
    if method in ("find", "findIndex"):
        for index, (item, test) in enumerate(zip(items, tests, strict=True)):
            if test is None:
                return UNKNOWN
            if test:
                return item if method == "find" else float(index)
        return UNDEFINED if method == "find" else -1.0
    if method == "filter":
        return UNKNOWN if None in tests else [item for item, test in zip(items, tests, strict=True) if test]
    if method == "map":
        return list(results)
    return UNDEFINED  # forEach


def _call_value(callee: _Node, arg_nodes: list[_Node], env: _Env) -> Values:
    """A call to what an expression gives (``make()(x)``, ``make().run(x)``): a function of the
    script runs, anything else gives something unknown and may throw."""
    member = callee.kind == "member"
    held, thrown = _eval(callee.children[0] if member else callee, env)
    values: list[tuple[_Env, object]] = []
    for e, obj in held:
        if member and (obj is None or obj is UNDEFINED or obj is UNKNOWN):
            thrown.append(e)  # reading the method throws before the arguments run
            if obj is not UNKNOWN:
                continue
        out, err = _seq([_Node("literal", obj), *arg_nodes], e, lambda vals: vals)
        thrown += err
        for e2, given in out:
            fn, args = given[0], type(given)(given[1:])  # type: ignore[index]
            if member:
                more, err = _method_call(fn, str(callee.value), args, e2)
            else:
                more, err = _call_it(fn, args, e2)
            values += more
            thrown += err
    return _cap(values), thrown


def _may_end(callee: _Node) -> bool:
    """Is there a ``?.`` in what's called, so that it may not be?"""
    while callee.kind in ("member", "index", "call", "optmember"):
        if callee.kind == "optmember" or (callee.kind in ("index", "call") and callee.value):
            return True
        callee = callee.children[0]
    return False


def _call_chain(node: _Node, env: _Env) -> Values:
    """A call in a chain with ``?.``: nothing of it runs (the arguments neither) where the chain
    ended before."""
    callee, *arg_nodes = node.children
    member = callee.kind in ("member", "optmember", "index")
    if callee.kind == "index" and callee.children[1].kind != "literal":
        raise Unsupported("a call of a computed key after ?.")
    name = _property(callee.children[1].value) if callee.kind == "index" else callee.value
    optional = callee.kind == "optmember" or (callee.kind == "index" and callee.value)
    out, thrown = _eval(callee.children[0] if member else callee, env)
    values: list[tuple[_Env, object]] = []
    for e, held in out:
        nullish = held is None or held is UNDEFINED
        if held is _SHORT or (nullish and (optional or (node.value and not member))):
            values.append((e, _SHORT))
            continue
        if node.value and member:
            fn = _member(held, name) if not nullish else None
            if fn is UNDEFINED or fn is None and not nullish:
                values.append((e, _SHORT))
                continue
        if member and (nullish or held is UNKNOWN):
            thrown.append(e)  # reading the method throws before the arguments run
            if nullish:
                continue
        if held is UNKNOWN and not _quiet(arg_nodes):
            values.append((e, _SHORT))
        given, err = _seq([_Node("literal", held), *arg_nodes], e, lambda vals: vals)
        thrown += err
        for e2, vals in given:
            fn, args = vals[0], type(vals)(vals[1:])  # type: ignore[index]
            more, err = _method_call(fn, str(name), args, e2) if member else _call_it(fn, args, e2)
            values += more
            thrown += err
    return _cap(values), thrown


def _call_it(fn: object, args: list[object], env: _Env) -> Values:
    if isinstance(fn, _Fn):
        return _start(fn, args, env)
    if isinstance(fn, _Global):
        return _call_known(list(fn.path), args, env)
    return _call_unknown(env, [fn, *args])


def _call(node: _Node, env: _Env) -> Values:
    callee, *arg_nodes = node.children
    if node.value or _may_end(callee):
        return _call_chain(node, env)
    literal_list = len(arg_nodes) == 1 and arg_nodes[0].kind == "array"
    if (callee.kind == "member" and str(callee.value) in _HANDLERS) or (
        literal_list and _callee_path(callee) == ["Promise", "allSettled"]
    ):
        # Awaited (or left to crash the script as an unhandled rejection), a rejection throws.
        fulfilled, rejected, thrown = _settle(node, env)
        return _cap(fulfilled), rejected + thrown
    if (
        callee.kind == "member"
        and str(callee.value) in _CALLBACKS
        and len(arg_nodes) == 1
        and _quiet(arg_nodes)
        and arg_nodes[0].kind != "spread"
        and not _own_method(callee, env)
    ):
        method = str(callee.value)

        def apply(vals: list[object]) -> object:
            return vals

        pairs, thrown = _seq([callee.children[0], arg_nodes[0]], env, apply)
        values: list[tuple[_Env, object]] = []
        for e, (items, fn) in pairs:  # type: ignore[misc]
            if isinstance(fn, _Fn):
                out, err = _callback(method, items, fn, e)
                values += out
                thrown += err
            else:
                more, err = _method_call(items, method, [fn], e)
                values += more
                thrown += [*err, e]
        return _cap(values), thrown
    if (
        callee.kind not in ("name", "member")
        or (callee.kind == "name" and isinstance(env.get(str(callee.value)), _Fn))
        or _own_method(callee, env)
    ):
        return _call_value(callee, arg_nodes, env)
    if callee.kind == "member" and str(callee.value) in _CHANGES and env.has(_root(callee.children[0])):
        return _change_call(callee, arg_nodes, env)
    path = _callee_path(callee)
    if callee.kind == "member" and (path is None or env.has(path[0])) and not _asks(path, env):
        return _call_value(callee, arg_nodes, env)
    out, thrown = _seq(list(arg_nodes), env, lambda vals: vals)
    if _throws_first(path, env):  # type: ignore[arg-type]
        thrown.append(env)
    values = []
    for e, args in out:
        held = e.get(path[0]) if e.has(path[0]) else None  # type: ignore[index]
        if path[0] == "core" and held is UNKNOWN and path[-1] in ("setFailed", "setOutput"):  # type: ignore[index]
            # taken for the real one, but only as something that may be
            more, err = _call_known(path, args, e)  # type: ignore[arg-type]
            more.append((e, UNKNOWN))
        elif len(path) == 1 and e.has(path[0]):  # type: ignore[arg-type,index]
            more, err = _call_it(e.get(path[0]), args, e)  # type: ignore[index]
        else:
            more, err = _call_known(path, args, e)  # type: ignore[arg-type]
        values += more
        thrown += err
    return _cap(values), thrown


def _throws_first(path: list[str], env: _Env) -> bool:
    """May naming what's called throw, before the arguments run?"""
    deep = len(path) > 2 and path[0] != "core" and path[:2] != ["github", "rest"]
    return deep or _undeclared(path[0], env)


def _asks(path: list[str] | None, env: _Env) -> bool:
    """A call of ``github``, ``core`` or ``console`` passed on under its own name (a parameter of
    ``async ({ github, core }) => ...``)."""
    if path is not None and path[0] == "core":
        return env.get("core") is UNKNOWN
    return path is not None and path[0] in ("github", "console")


def _circular(env: _Env, text: object) -> list[_Env]:
    """Where ``JSON.stringify`` throws: on an object that holds itself, which only an unknown value
    can be (``_change`` gives up on such a write)."""
    return [env] if text is UNKNOWN and _LOST else []


def _call_known(path: list[str] | None, args: list[object], env: _Env) -> Values:
    if isinstance(args, _Args):
        if path == ["core", "setOutput"]:
            raise Unsupported("setOutput with an unknown name")
        if path != ["core", "setFailed"]:
            return _call_unknown(env, args, not (path and _gentle(path)))
    if path == ["eval"]:  # it can write every name it sees
        cells = [c for c in env.scope.values() if c.name != "context" and env.names.get(c) is not _UNSET]
        _LOOSE.update(env.scope.values())
        return _call_unknown(_unknown(env, [c for c in cells if c in env.names]), args)
    if path == ["require"] and args == ["@actions/core"]:
        return [(env, _Global(("core",)))], []
    if path == ["core", "group"] and len(args) == 2 and isinstance(args[1], _Fn):
        # It awaits the function: its promise has the outcome of that.
        out, thrown = _start(args[1], [], env)
        settled: list[tuple[_Env, object]] = [
            (e, v if isinstance(v, _Promise) else _Promise(True, v)) for e, v in out
        ]
        for e in thrown:
            e2, reason = e.caught()
            settled.append((e2, _Promise(False, reason)))
        return settled, []
    if path == ["Object", "assign"] and args:
        if args[0] is None or args[0] is UNDEFINED:
            return [], [env]
        _lose(args)
        return [(_spoil(_escape(env, args, False), [args[0]]), UNKNOWN)], []
    if path in (["core", "setFailed"],):
        return [(replace(env, failed=True), UNDEFINED)], []
    if path == ["core", "setOutput"] and args:
        name = args[0]
        if not isinstance(name, str):
            raise Unsupported("setOutput with an unknown name")
        value = args[1] if len(args) > 1 else UNDEFINED
        text = UNKNOWN if name in _LOOSE_OUTPUTS else _output_text(value)
        outputs = {**env.outputs, name: text}
        return [(replace(env, outputs=outputs), UNDEFINED)], _circular(env, _output_text(value))
    if path and path[0] in ("core", "console") and path[-1] in (
        "info", "debug", "warning", "notice", "error", "log", "warn", "startGroup", "endGroup",
    ):  # fmt: skip
        return [(env, UNDEFINED)], []
    if path == ["process", "exit"]:
        raise Unsupported("process.exit inside an expression")
    if path in (["String"],):
        return [(env, _text(args[0]) if args else "")], []
    if path in (["Boolean"],):
        t = _truthy(args[0]) if args else False
        return [(env, UNKNOWN if t is None else t)], []
    if path == ["JSON", "stringify"] and len(args) == 1:
        text = _json(args[0])
        return [(env, text)], _circular(env, text)
    if path == ["Promise", "all"] and args and isinstance(args[0], list):
        # `await` changes nothing here: the calls in the list already ran (and may have thrown);
        # a kept promise in it gives its value, or rejects the whole (with which reason, if two
        # differ, depends on timing).
        if any(isinstance(v, _Promise) and v.hangs for v in args[0]):
            _stop(env)
        reasons = [v.value for v in args[0] if isinstance(v, _Promise) and not v.ok]
        if reasons:
            return [], [env.throwing(_first_reason(reasons))]
        return [(env, [v.value if isinstance(v, _Promise) else v for v in args[0]])], []
    if path in (["Promise", "race"], ["Promise", "any"]):
        if not args or all(isinstance(v, _Promise) and v.hangs for v in _inside(args[0])):
            _stop(env)
    if path == ["Promise", "resolve"]:
        return [(env, args[0] if args else UNDEFINED)], []
    if path == ["Promise", "reject"]:
        return [], [env.throwing(args[0] if args else UNDEFINED)]
    if path == ["Promise", "allSettled"]:
        if args and any(isinstance(v, _Promise) and v.hangs for v in _inside(args[0])):
            _stop(env)
        _lose(args)  # (a literal list is followed in _all_settled)
        return [(_escape(env, args, False), UNKNOWN)], []  # never rejects
    if path and len(path) == 2 and path[0] == "Object" and path[1] in ("keys", "values", "entries"):
        obj = args[0] if args else UNDEFINED
        if isinstance(obj, dict) and not isinstance(obj, _Context):
            if not _ordered(obj):
                _lose(obj)
                return [(env, UNKNOWN)], []
            pairs = list(obj.items())
            listed = {
                "keys": [k for k, _ in pairs],
                "values": [v for _, v in pairs],
                "entries": [[k, v] for k, v in pairs],
            }[path[1]]
            return [(env, listed)], []
        if isinstance(obj, _Context):
            return [(env, UNKNOWN)], []
        if obj is None or obj is UNDEFINED:
            return [], [env]
    if path and path[-1] == "getCollaboratorPermissionLevel" and path[0] == "github":
        request = args[0] if args else UNKNOWN
        user = request.get("username", UNKNOWN) if isinstance(request, dict) else UNKNOWN
        if user is STRANGER:
            asked = replace(env, asked=True)
            values = [(asked, value) for value in _stranger_permission()]
            return values, [asked.throwing(_not_found())]
        return [(env, UNKNOWN)], [env]
    if path == ["require"] and args and isinstance(args[0], str):
        required = _require(args[0], env)
        if required is not None:
            return [required], []
    # Any other call (github.rest..., require, exec): an unknown answer, and it may throw.
    if path and _gentle(path):
        env = _escape(env, args, False)
        if path[0] not in _ANSWERS:
            _lose(args)
        return [(env, _Context() if path[:2] == ["github", "rest"] else UNKNOWN)], [env]
    return _call_unknown(env, args)


_ANSWERS = {"github", "core", "console", "exec", "glob", "io", "JSON"}  # don't give back what they got


# A promise: the paths where it's fulfilled (with its value), the paths where it's rejected, and
# the paths where the expression throws before there is a promise at all.
Settled = tuple[list[tuple[_Env, object]], list[_Env], list[_Env]]

# Calls that answer at once: a throw in them is not a rejection (``Object.keys(null)``).
_SYNC_GLOBALS = {"core", "console", "String", "Boolean", "JSON", "Object", "process"}


def _settle(node: _Node, env: _Env) -> Settled:
    """``node`` as a promise; a kept promise it gives (from a name, a handler or an ``async``
    function) is followed in its place."""
    fulfilled, rejected, thrown = _settle_raw(node, env)
    out, more = _unwrap(fulfilled)
    out2, more2 = _unwrap(out)  # (a promise for a promise)
    return out2, rejected + more + more2, thrown


def _settle_raw(node: _Node, env: _Env) -> Settled:
    """``node`` as a promise, for ``.then``/``.catch``/``.finally`` and ``Promise.allSettled``.

    An API call (or any call not followed), ``Promise.reject`` and an ``async`` function reject
    where they would throw; a throw in their arguments, in a function that isn't ``async`` or
    anywhere in another expression comes before the promise and stays a throw. A value that
    isn't known may be a promise that rejects."""
    if node.kind == "call":
        callee, *arg_nodes = node.children
        if callee.kind == "member" and str(callee.value) in _HANDLERS:
            return _handle(str(callee.value), callee.children[0], arg_nodes, env)
        path = _callee_path(callee)
        if path == ["Promise", "allSettled"] and len(arg_nodes) == 1 and arg_nodes[0].kind == "array":
            return _all_settled(list(arg_nodes[0].children), env)
        if path == ["Promise", "all"] and len(arg_nodes) == 1 and arg_nodes[0].kind == "array":
            return _all(list(arg_nodes[0].children), env)
        held = env.get(path[0]) if path else None
        if (
            callee.kind == "function"
            or (callee.kind == "name" and isinstance(held, _Fn))
            or _own_method(callee, env)
        ):
            return _settle_invoke(callee, arg_nodes, env)
        if (
            path
            and path[0] not in _SYNC_GLOBALS
            and path[-1] not in _CALLBACKS | _HANDLERS | _STRING_METHODS
            and path[-1] not in ("includes", "indexOf", "startsWith", "endsWith")
            and not isinstance(held, (_Fn, _Collection))
            and (not env.has(path[0]) or _asks(path, env))
        ):
            args_out, thrown = _seq(list(arg_nodes), env, lambda vals: vals)
            if _throws_first(path, env):
                thrown.append(env)
            fulfilled: list[tuple[_Env, object]] = []
            rejected: list[_Env] = []
            for e, args in args_out:
                out, err = _call_known(path, args, e)  # type: ignore[arg-type]
                fulfilled += out
                rejected += err
            return fulfilled, rejected, thrown
    out, thrown = _call(node, env) if node.kind == "call" else _eval_now(node, env)
    return out, [e for e, v in out if v is UNKNOWN], thrown


def _kept(node: _Node, env: _Env) -> bool:
    """Does ``node`` give a promise that ``_settle`` follows: a ``github`` API call, a ``Promise``
    call or a ``.then``/``.catch``/``.finally`` chain? (An ``async`` function of the script gives
    one too, see ``_start``; other calls, like ``exec.exec``, are taken as awaited.)"""
    callee = node.children[0]
    if node.value or _may_end(callee):
        return False
    if callee.kind == "member" and str(callee.value) in _HANDLERS:
        return True
    path = _callee_path(callee)
    if not path or len(path) < 2:
        return False
    if (held := env.get(path[0])) is not None and held is not UNKNOWN:
        return False  # a name of the script's own, not the github or Promise global (an
        # unknown value: the global passed on, as in `async ({ github }) => ...`)
    if path[0] == "github":
        # Not every call of Octokit gives a promise: `github.paginate.iterator(...)`,
        # `github.rest.issues.get.endpoint(...)` and what isn't known here may give anything.
        if len(path) == 2:
            return path[1] in _OCTOKIT
        if path[1] == "rest":
            return len(path) == 4
        return len(path) == 3 and path[1] not in _OCTOKIT | {"hook", "log"} and path[2] not in _READING
    return len(path) == 2 and path[0] == "Promise" and path[1] in _KEEP


_OCTOKIT = {"request", "graphql", "paginate"}  # functions, with others on them
_KEEP = {"resolve", "reject", "all", "allSettled"}


def _settle_invoke(callee: _Node, arg_nodes: list[_Node], env: _Env) -> Settled:
    """A call to a function written in the script: an ``async`` one rejects where its body
    throws."""
    fns, thrown = _eval(callee, env)
    fulfilled: list[tuple[_Env, object]] = []
    rejected: list[_Env] = []
    for e, fn in fns:
        args_out, err = _seq(list(arg_nodes), e, lambda vals: vals)
        thrown += err
        for e2, args in args_out:
            out, err2 = _invoke(fn, args, e2)  # type: ignore[arg-type]
            fulfilled += out
            if fn.is_async:  # type: ignore[union-attr]
                rejected += err2
            else:
                thrown += err2
    return fulfilled, rejected, thrown


def _handler(fn: object, args: list[object], env: _Env) -> Settled | None:
    """What ``.then``/``.catch`` makes of an outcome with handler ``fn``: None passes the outcome
    on (no handler, or one that isn't a function)."""
    if isinstance(fn, _Fn):
        out, err = _invoke(fn, args, env)
        return out, err, []  # what the handler throws rejects the new promise
    if fn is UNKNOWN or isinstance(fn, _Global):
        return *_call_it(fn, args, env), []
    return None


def _is_ours(node: _Node, env: _Env) -> bool:
    """Is ``node`` something other than a call of a global: it may not be a promise at all?"""
    if node.kind != "call":
        return True
    path = _callee_path(node.children[0])
    if path is None:
        return not _kept(node, env)
    return env.has(path[0]) and not _asks(path, env) and not _kept(node, env)


def _settle_ours(node: _Node, env: _Env) -> Settled:
    """``_settle`` where ``.then`` is read: of a value that isn't a promise that throws."""
    out, thrown = _call(node, env) if node.kind == "call" else _eval_now(node, env)
    promises = [(e, v) for e, v in out if isinstance(v, _Promise)]
    unknown = [(e, v) for e, v in out if v is UNKNOWN]
    plain = [e for e, v in out if v is not UNKNOWN and not isinstance(v, _Promise)]
    fulfilled, rejected = _unwrap(promises)
    maybe = [e for e, _ in unknown]
    return fulfilled + unknown, rejected + maybe, thrown + maybe + plain


def _handle(method: str, obj: _Node, arg_nodes: list[_Node], env: _Env) -> Settled:
    """``obj.then(ok, fail)``, ``obj.catch(fail)``, ``obj.finally(fn)``."""
    fulfilled, rejected, thrown = _settle_ours(obj, env) if _is_ours(obj, env) else _settle(obj, env)
    out_f: list[tuple[_Env, object]] = []
    out_r: list[_Env] = []

    def add(settled: Settled | None, keep: Settled) -> None:
        nonlocal thrown
        f, r, t = keep if settled is None else settled
        out_f.extend(f)
        out_r.extend(r)
        thrown = thrown + t

    outcomes: list[tuple[_Env, object, bool]] = [(e, v, True) for e, v in fulfilled]
    outcomes += [(*e.caught(), False) for e in rejected]  # the handler gets what was thrown
    for e, value, ok in outcomes:
        handlers_out, err = _seq(list(arg_nodes), e, lambda vals: vals)
        thrown = thrown + err
        for e2, fns in handlers_out:
            fns = list(fns) + [UNDEFINED, UNDEFINED]  # type: ignore[arg-type,operator]
            keep: Settled = ([(e2, value)], [], []) if ok else ([], [e2.throwing(value)], [])
            if method == "finally":
                # The outcome stays (in the env the handler leaves); a throw in it rejects.
                fn = fns[0]
                if isinstance(fn, _Fn):
                    out, err2 = _invoke(fn, [], e2)
                    after = [e3 for e3, _ in out]
                elif fn is UNKNOWN:
                    after, err2 = [e2], [e2]
                else:
                    after, err2 = [e2], []
                if ok:
                    add(([(e3, value) for e3 in after], err2, []), keep)
                else:
                    add(([], [e3.throwing(value) for e3 in after] + err2, []), keep)
                continue
            if method == "then":
                fn = fns[0] if ok else fns[1]
            else:  # catch
                fn = UNDEFINED if ok else fns[0]
            add(_handler(fn, [value], e2), keep)
    return _cap(out_f), out_r, thrown


def _settle_item(items: list[_Node], n: int, env: _Env) -> Settled:
    """``_settle`` for ``items[n]`` of a ``Promise.all([...])``: what's still running in it runs
    while the others do, unless they can't tell."""
    item = items[n]
    ran: list[_Fn] = []
    _RUNNING.append(ran)
    try:
        fulfilled, rejected, thrown = _settle(item, env)
    finally:
        _RUNNING.pop()
    if not ran or all(_quiet(other) for other in items[:n] + items[n + 1 :]):
        return fulfilled, rejected, thrown
    fns = tuple(dict.fromkeys(ran))
    outcomes = [(e, _Promise(True, v, fns)) for e, v in fulfilled]
    for e in rejected:
        e2, reason = e.caught()
        outcomes.append((e2, _Promise(False, reason, fns)))
    after = [late for e, p in outcomes for late in _later(e, p, env)]
    return *_unwrap(after), thrown


def _all_settled(items: list[_Node], env: _Env) -> Settled:
    """``Promise.allSettled([...])``: never rejects; each element is ``{ status: 'fulfilled',
    value }`` or ``{ status: 'rejected', reason }``."""
    states: list[tuple[_Env, list[object]]] = [(env, [])]
    thrown: list[_Env] = []
    for n, item in enumerate(items):
        if item.kind == "spread":
            raise Unsupported("a spread in Promise.allSettled")
        nxt: list[tuple[_Env, list[object]]] = []
        for e, vals in states:
            fulfilled, rejected, err = _settle_item(items, n, e)
            thrown += err
            nxt += [(e2, [*vals, {"status": "fulfilled", "value": v}]) for e2, v in fulfilled]
            for e2 in rejected:
                e3, reason = e2.caught()
                nxt.append((e3, [*vals, {"status": "rejected", "reason": reason}]))
        states = _cap(nxt)
    return [(e, vals) for e, vals in states], [], thrown


def _first_reason(reasons: list[object]) -> object:
    """Why ``Promise.all`` rejects: the reason, or UNKNOWN if two differ (the first to settle
    wins, and that depends on timing)."""
    same = all(r is reasons[0] or _content(r) == _content(reasons[0]) for r in reasons)
    return reasons[0] if same else UNKNOWN


def _all(items: list[_Node], env: _Env) -> Settled:
    """``Promise.all([...])``: the values in order, or rejected when an element rejects (every
    element is still evaluated: the list is built before ``Promise.all`` runs)."""
    states: list[tuple[_Env, list[object], list[object]]] = [(env, [], [])]
    thrown: list[_Env] = []
    for n, item in enumerate(items):
        if item.kind == "spread":
            raise Unsupported("a spread in Promise.all")
        nxt: list[tuple[_Env, list[object], list[object]]] = []
        for e, vals, reasons in states:
            fulfilled, rejected, err = _settle_item(items, n, e)
            thrown += err
            nxt += [(e2, [*vals, v], reasons) for e2, v in fulfilled]
            for e2 in rejected:
                e3, reason = e2.caught()
                nxt.append((e3, vals, [*reasons, reason]))
        states = _cap(nxt)
    fulfilled_all = [(e, vals) for e, vals, reasons in states if not reasons]
    rejected_all = [e.throwing(_first_reason(reasons)) for e, _, reasons in states if reasons]
    return fulfilled_all, rejected_all, thrown


def _exit(node: _Node, env: _Env) -> list[_End] | None:
    """``process.exit(code)`` as a statement of its own."""
    call = node.children[0] if node.kind == "unary" and node.value == "await" else node
    if call.kind != "call" or _callee_path(call.children[0]) != ["process", "exit"]:
        return None
    if env.has("process") or len(call.children) > 2 or any(n.kind == "spread" for n in call.children):
        raise Unsupported("a process.exit of its own")
    out, thrown = _seq(list(call.children[1:]), env, lambda vals: vals[0] if vals else UNDEFINED)
    ends = [_End("throw", e) for e in thrown]
    for e, code in out:
        if code is UNDEFINED:  # the step fails if core.setFailed was called
            ends.append(_End("exit_ok", e))
            if _UNHANDLED:
                ends.append(_End("exit_ok", replace(e, failed=False)))
        elif isinstance(code, float):
            ends.append(_End("exit_ok" if code == 0 else "exit_fail", replace(e, failed=False)))
        else:
            ends += [_End("exit_ok", replace(e, failed=False)), _End("exit_fail", e)]
    return ends


_MISSING = object()


def _dedupe(ends: list[_End]) -> list[_End]:
    if len(ends) < 2:
        return list(ends)  # nothing to compare (the most common case, and keys are slow)
    # Most names hold the very same value on each path: only the others can tell two apart. (Not
    # so for objects: a second name may see the same one on one path and a copy on another.)
    same: dict[str, set[str | _Cell]] = {}  # for the paths that end the same way
    first: dict[str, dict[str | _Cell, object]] = {}
    for end in ends:
        names = end.env.names
        if (known := first.setdefault(end.kind, names)) is not names:
            same[end.kind] = {n for n in same[end.kind] if names.get(n, _MISSING) is known[n]}
        elif end.kind not in same:
            same[end.kind] = {n for n, value in names.items() if type(value) not in _HOLDERS}
    seen, out = set(), []
    for end in ends:
        key = (end.kind, end.env.key(end.value, same[end.kind]))
        if key not in seen:
            seen.add(key)
            out.append(end)
    return _cap(out)


def _block(body: list[_Node], envs: list[_Env], last: bool = False) -> list[_End]:
    """Runs statements from each env: how each path ends (``normal`` if it falls through).
    Function statements are bound first (JavaScript hoists them). ``last``: nothing runs after
    this block, so of a path that ends in it only what the step shows is kept."""
    ends: list[_End] = []
    current = envs
    for stmt in body:
        if stmt.kind == "fundecl":
            name = str(stmt.value)
            word = (
                "let"
                if stmt.children[3] and envs and envs[0].names.get(envs[0].scope.get(name)) is _UNSET
                else "var"
            )  # type: ignore[arg-type]
            if any((cell := e.scope.get(name)) is None or cell.word != word for e in current):
                raise Unsupported("a function statement in a block with the name of another")
            current = [e.with_name(name, _Fn(stmt, e)) for e in current]
    for stmt in body:
        nxt: list[_Env] = []
        for env in current:
            for end in _statement(stmt, env):
                if end.kind == "normal":
                    nxt.append(end.env)
                elif last:
                    ends.append(_End(end.kind, replace(end.env, names={}, reason=UNKNOWN), end.value))
                else:
                    ends.append(end)
        if last:
            ends = _dedupe(ends)
        current = [end.env for end in _dedupe([_End("normal", e) for e in nxt])]
        if not current:
            break
    return _dedupe(ends + [_End("normal", e) for e in current])


def _declared(body: list[_Node], nested: bool = False) -> dict[str, str]:
    """The names a block declares with ``const``/``let`` itself (not the ones of blocks or
    functions inside it), each with that word: they are the block's own (``var`` and function
    statements aren't, but in a ``nested`` block an ``async`` function is)."""
    names: dict[str, str] = {}
    for stmt in body:
        if nested and stmt.kind == "fundecl" and stmt.children[3]:
            names[str(stmt.value)] = "let"
        if stmt.kind != "block":
            continue
        for decl in stmt.value:  # type: ignore[union-attr]
            if decl.kind == "declare" and decl.children[1] != "var":
                names.update(dict.fromkeys(_names(decl.children[0]), decl.children[1]))
    return names


def _body(body: list[_Node], envs: list[_Env]) -> list[_End]:
    """Runs a block (``{ }``, a branch, a loop body, ``try``/``finally``) with its own names."""
    return _scoped(_declared(body, True), envs, lambda inner: _block(body, inner))


def _scoped(names: dict[str, str], envs: list[_Env], run: Callable[[list[_Env]], list[_End]]) -> list[_End]:
    """``run`` with ``names`` its own (new cells): the outer ones of the same spelling are out of
    sight, not gone, and in sight again however ``run`` ends."""
    if not names or not envs:
        return run(envs)
    mark, cells, scope = _fresh(), _cells(names), envs[0].scope
    ends = run([e.opened(cells, _UNSET) for e in envs])
    return _dedupe([_End(end.kind, _leave(end.env, scope, mark, end.value), end.value) for end in ends])


def _statement(stmt: _Node, env: _Env) -> list[_End]:
    if stmt.kind == "expr":
        ends = _exit(stmt.value, env)  # type: ignore[arg-type]
        if ends is not None:
            return ends
    return _statement_inner(stmt, env)


def _statement_inner(stmt: _Node, env: _Env) -> list[_End]:
    kind = stmt.kind
    if kind == "block":
        return _body(stmt.value, [env])  # type: ignore[arg-type]
    if kind == "fundecl":
        return [_End("normal", env)]  # bound when its block started
    if kind in ("break", "continue"):
        return [_End(kind, env)]
    if kind == "forof":
        word = stmt.children[2]
        own = {} if word == "var" else dict.fromkeys(_names(stmt.value), word)  # type: ignore[arg-type]
        return _scoped(own, [env], lambda envs: _for_of(stmt, envs[0], own))
    if kind == "loop":
        init = stmt.children[0]
        own = _declared([init]) if init is not None and init.kind == "block" else {}
        return _scoped(own, [env], lambda envs: _loop(stmt, envs[0], own))
    if kind == "switch":
        return _switch(stmt, env)
    if kind == "expr":
        run_it = _eval_now if stmt is _FINAL[0] else _eval
        out, thrown = run_it(stmt.value, env)  # type: ignore[arg-type]
        if stmt.value.kind in ("call", "chain"):  # type: ignore[union-attr]
            out = [(_dropped(e, v), v) for e, v in out]
        return [_End("normal", e) for e, _ in out] + [_End("throw", e) for e in thrown]
    if kind == "declare":
        target = stmt.children[0]
        if stmt.value is None:
            if stmt.children[1] == "var":
                return [_End("normal", env)]  # undefined since the function started, or as it is
            return [_End("normal", _bind(target, UNDEFINED, env))]
        out, thrown = _eval(stmt.value, env)  # type: ignore[arg-type]
        ends = [_End("throw", e) for e in thrown]
        for e, v in out:
            try:
                ends.append(_End("normal", _bind(target, v, e)))
            except _Throw:
                for name in _names(target):  # the ones before it are set
                    e = e.with_name(name, UNKNOWN)
                ends.append(_End("throw", e))
        return ends
    if kind == "if":
        out, thrown = _eval(stmt.value, env)  # type: ignore[arg-type]
        then, otherwise = stmt.children
        ends = [_End("throw", e) for e in thrown]
        for e, cond in out:
            test = _truthy(cond)
            if test is not False:
                ends += _body(then, [e])
            if test is not True:
                ends += _body(otherwise, [e])
        return ends
    if kind == "return":
        if stmt.value is None:
            return [_End("return", env, UNDEFINED)]
        out, thrown = _eval_now(stmt.value, env)  # type: ignore[arg-type]
        return [_End("return", e, v) for e, v in out] + [_End("throw", e) for e in thrown]
    if kind == "throw":
        out, thrown = _eval(stmt.value, env)  # type: ignore[arg-type]
        return [_End("throw", e.throwing(v)) for e, v in out] + [_End("throw", e) for e in thrown]
    if kind == "try":
        name, (attempt, handler, final) = stmt.value, stmt.children
        ends = _body(attempt, [env])
        if handler is not None:
            caught = [end.env for end in ends if end.kind == "throw"]
            ends = [end for end in ends if end.kind != "throw"]
            own = _declared(handler, True) | ({str(name): "let"} if name else {})
            for e in caught:
                e, reason = e.caught()
                # the catch name is the handler's, like its own const/let
                ends += _scoped(
                    own,
                    [e],
                    lambda envs, r=reason: _block(
                        handler, [envs[0].with_name(str(name), r) if name else envs[0]]
                    ),
                )
        if final is not None:
            finished: list[_End] = []
            for end in ends:
                if end.kind.startswith("exit"):
                    finished.append(end)  # the process is gone
                    continue
                if isinstance(end.value, _Promise) and end.value.fns:
                    raise Unsupported("a finally that runs while a returned promise does")
                env_in, reason = end.env.caught()
                # what's returned or thrown waits, and finally may change it
                cell = _Cell("(waiting)", "var")
                env_in = replace(env_in, names={**env_in.names, cell: [end.value, reason]})
                after = _body(final, [env_in])
                for f in after:
                    held = f.env.names[cell]
                    value, reason = held if isinstance(held, list) else (UNKNOWN, UNKNOWN)
                    f = _End(f.kind, _without(f.env, [cell]), f.value)
                    # finally falls through: the earlier end stands (a throw with what it threw),
                    # with the new state
                    if f.kind == "normal":
                        finished.append(_End(end.kind, f.env.throwing(reason), value))
                    else:
                        finished.append(f)
            ends = finished
        return _dedupe(ends)
    raise Unsupported(kind)


_SUBJECT = "(switch)"  # the name a switch keeps what it compares under (no script can spell it)


def _switch(stmt: _Node, env: _Env) -> list[_End]:
    """``switch (x) { case a: ... default: ... }``: ``x === a`` for one case after the other
    (each may go both ways), ``default`` when none is equal, wherever it stands. From the case
    it starts at, the statements of all later ones run too, until a ``break``. The cases are one
    block: a ``const``/``let`` in one of them is in sight in all."""
    cases = stmt.children
    subject = _Node("name", _SUBJECT)
    default = next((n for n, (test, _) in enumerate(cases) if test is None), len(cases))
    own = _declared([s for _, body in cases for s in body]) | {_SUBJECT: "const"}

    def enter(value: object, envs: list[_Env]) -> list[_End]:
        ends: list[_End] = []
        starts: dict[int, list[_Env]] = {}  # by the case they start at
        current = [e.with_name(_SUBJECT, value) for e in envs]
        for n, (test, _) in enumerate(cases):
            if test is None:
                continue
            unequal = []
            for e in current:
                out, thrown = _eval(_Node("binary", "===", (subject, test)), e)
                ends += [_End("throw", t) for t in thrown]
                for e2, equal in out:
                    if equal is not False:
                        starts.setdefault(n, []).append(e2)
                    if equal is not True:
                        unequal.append(e2)
            current = unequal
        starts.setdefault(default, []).extend(current)
        for n, begun in starts.items():
            for end in _block([s for _, body in cases[n:] for s in body], begun):
                ends.append(_End("normal", end.env) if end.kind == "break" else end)
        return ends

    out, thrown = _eval(stmt.value, env)  # type: ignore[arg-type]
    ends = [_End("throw", e) for e in thrown]
    for e, value in out:
        ends += _scoped(own, [e], lambda envs, v=value: enter(v, envs))
    return _dedupe(ends)


def _for_of(stmt: _Node, env: _Env, own: dict[str, str]) -> list[_End]:
    """``for (const x of items)``: once per element of a known list; otherwise round after
    round with ``x`` unknown until no new state turns up (the loop may end before any round).
    Each round has its own ``x`` (``own``: the names the head declares with const/let). In a
    ``for await`` getting the next element of an unknown one may throw."""
    target = stmt.value
    iterable, body, _, awaits = stmt.children
    out, thrown = _eval(iterable, env)
    ends = [_End("throw", e) for e in thrown]

    def once(envs: list[_Env], item: object) -> list[_End]:
        bound, failed = [], []
        for e in envs:
            try:
                bound.append(_bind(target, item, e))  # type: ignore[arg-type]
            except _Throw:
                failed.append(_End("throw", e))
        return failed + _body(body, bound)

    def each(envs: list[_Env], item: object) -> list[_End]:
        return _scoped(own, envs, lambda inner: once(inner, item))

    for start, value in out:
        try:
            items = _iterate(value)
        except _Throw:
            ends.append(_End("throw", start))
            continue
        starts = [start]
        if awaits and isinstance(items, list) and any(isinstance(x, _Promise) or x is UNKNOWN for x in items):
            raise Unsupported("for await over what may be promises")
        if isinstance(items, list):
            # The list (or Map) waits in a cell: once the body changes it, what comes next isn't
            # known.
            cell = _Cell("(waiting)", "var")
            current = [replace(start, names={**start.names, cell: [items, value]})]
            starts = []
            for n in range(len(items)):
                again: list[_Env] = []
                for e in current:
                    held = e.names[cell]
                    if not isinstance(held, list):
                        starts.append(_without(e, [cell]))
                        continue
                    for end in each([e], held[0][n]):
                        if end.kind in ("normal", "continue"):
                            again.append(end.env)
                            continue
                        kind = "normal" if end.kind == "break" else end.kind
                        ends.append(_End(kind, _without(end.env, [cell]), end.value))
                current = [e.env for e in _dedupe([_End("normal", e) for e in again])]
            for e in current:
                (ends if isinstance(e.names[cell], list) else starts).append(
                    _End("normal", _without(e, [cell]))
                    if isinstance(e.names[cell], list)
                    else _without(e, [cell])
                )
            if not starts:
                continue
        history: dict[str | _Cell, set[object]] = {}
        seen: set[object] = set()
        mark = _fresh()
        current = _unseen(_widen(starts, history, mark), seen)
        ends += [_End("normal", e) for e in starts]
        for _ in range(_MAX_ROUNDS):
            fresh: list[_Env] = []
            if awaits:
                ends += [_End("throw", e) for e in current]
            for end in each(current, UNKNOWN):
                if end.kind in ("normal", "continue"):
                    ends.append(_End("normal", end.env))
                    fresh.append(end.env)
                elif end.kind == "break":
                    ends.append(_End("normal", end.env))
                else:
                    ends.append(end)
            current = _unseen(_widen(fresh, history, mark), seen)
            if not current:
                break
        else:
            raise Unsupported("a loop that doesn't settle")
    return _dedupe(ends)


def _loop(stmt: _Node, env: _Env, own: dict[str, str]) -> list[_End]:
    """``while (test)`` and ``for (init; test; update)``: round after round, a path leaves where
    the test may be false and runs the body (then the update) where it may be true, until no new
    state turns up. Known values run exactly (``i < 3`` three times); a name that keeps taking
    new values (a counter of a long or unknown loop) is widened (``_widen``). ``own``: the names
    the head declares with const/let, new ones for each round (``_renew``)."""
    init, test, update, body = stmt.children
    ends: list[_End] = []
    starts = [env]
    if init is not None:
        starts = []
        for end in _statement(init, env):
            if end.kind == "normal":
                starts.append(end.env)
            else:
                ends.append(end)
    history: dict[str | _Cell, set[object]] = {}
    seen: set[object] = set()
    mark = _fresh()
    current = _unseen(_widen(_renew(starts, own), history, mark), seen)
    for _ in range(_MAX_ROUNDS):
        if not current:
            break
        inside: list[_Env] = []
        for e in current:
            if test is None:
                inside.append(e)
                continue
            out, thrown = _eval(test, e)
            ends += [_End("throw", t) for t in thrown]
            for e2, v in out:
                t = _truthy(v)
                if t is not True:
                    ends.append(_End("normal", e2))
                if t is not False:
                    inside.append(e2)
        after: list[_Env] = []
        for end in _body(body, inside) if inside else []:
            if end.kind in ("normal", "continue"):
                after.append(end.env)
            elif end.kind == "break":
                ends.append(_End("normal", end.env))
            else:
                ends.append(end)
        after = _renew(after, own)
        if update is not None:
            updated: list[_Env] = []
            for e in after:
                out, thrown = _eval(update, e)
                ends += [_End("throw", t) for t in thrown]
                updated += [e2 for e2, _ in out]
            after = updated
        current = _unseen(_widen(after, history, mark), seen)
    else:
        raise Unsupported("a loop that doesn't settle")
    return _dedupe(ends)


def _renew(envs: list[_Env], own: dict[str, str]) -> list[_Env]:
    """The envs with new cells for the names ``own`` of a loop's head, holding the same values,
    where a function kept the ones of the round before (JavaScript makes new ones every round)."""
    if not own or not envs:
        return envs
    old = {envs[0].scope[n] for n in own}
    if not any(old & _held(e) for e in envs):
        return envs
    cells = _cells(own)
    return [
        replace(
            e,
            names={**e.names, **{cell: e.names[e.scope[n]] for n, cell in cells.items()}},
            scope={**e.scope, **cells},
        )
        for e in envs
    ]


def _held(env: _Env) -> set[_Cell]:
    """The cells functions somewhere in ``env`` keep."""
    held: set[_Cell] = set()
    seen: set[int] = set()
    todo = list(env.names.values())
    while todo:
        v = todo.pop()
        if id(v) in seen:
            continue
        seen.add(id(v))
        todo += _inside(v)
        if isinstance(v, _Fn):
            held.update(v.scope.values())
    return held


def _widen(envs: list[_Env], history: dict[str | _Cell, set[object]], mark: int) -> list[_Env]:
    """The envs a loop's next round starts from, with every name that has taken more than
    ``_WIDEN_AFTER`` values at the start of a round (``history``, kept per loop) made UNKNOWN: a
    counter stops counting, a flag that is only ever true or false stays known. (A loop runs
    once per path, so the values are this path's; outputs follow the names they're written
    from.) What functions of earlier rounds kept (cells made since ``mark``) goes once nothing
    can call them."""

    def place(e: _Env, cell: str | _Cell) -> str | _Cell:
        # a name in sight by its spelling: its cell may be a new one each round (_renew)
        return cell.name if isinstance(cell, _Cell) and e.scope.get(cell.name) is cell else cell

    for e in envs:
        for k, v in e.names.items():
            history.setdefault(place(e, k), set()).add(_content(v))
    widened = []
    for e in envs:
        wide = {
            k: UNKNOWN
            for k, v in e.names.items()
            if v is not UNKNOWN and len(history[place(e, k)]) > _WIDEN_AFTER
        }
        if wide:
            e = _unknown(e, wide)
        widened.append(_leave(e, e.scope, mark))
    return widened


def _unseen(envs: list[_Env], seen: set[object]) -> list[_Env]:
    """The envs whose state hasn't started a round of this loop yet (each once); they're now
    seen. What got lost or loose since counts too."""
    fresh = []
    away = (
        bool(_LOST),
        len({id(f.node) for f in _LOST_FNS.values()}),
        len({str(getattr(c, "name", c)) for c in _LOOSE}),
    )
    for e in envs:
        key = (away, e.key())
        if key not in seen:
            seen.add(key)
            fresh.append(e)
    return fresh


def _bind(target: _Node, value: object, env: _Env) -> _Env:
    """``target = value`` for a name or a pattern; raises _Throw where JavaScript throws (an
    object pattern on undefined or null, an array pattern on something not iterable)."""
    if target.kind == "name":
        return env.with_name(str(target.value), value)
    if target.kind == "pattern":
        pairs, rest = target.value  # type: ignore[misc]
        if value is None or value is UNDEFINED:
            raise _Throw
        for key, sub, default in pairs:
            env = _bind(sub, _default(_member(value, key), default, env), env)
        if rest is not None:
            env = _bind(rest, _object_rest(value, {key for key, _, _ in pairs}), env)
        return env
    items, rest = target.value  # type: ignore[misc]
    elements = _iterate(value)
    more = isinstance(value, _Args)  # arguments after an unknown spread
    if more:
        _lose(value)
    for i, item in enumerate(items):
        if item is None:
            continue
        sub, default = item
        if isinstance(elements, list):
            element = UNKNOWN if more else elements[i] if i < len(elements) else UNDEFINED
        else:
            element = UNKNOWN
        env = _bind(sub, _default(element, default, env), env)
    if rest is not None:
        env = _bind(rest, elements[len(items) :] if isinstance(elements, list) and not more else UNKNOWN, env)
    return env


def _default(value: object, default: _Node | None, env: _Env) -> object:
    """``value`` or, where it is undefined, the default; a default that may throw or change
    anything isn't followed."""
    if default is None or (value is not UNDEFINED and value is not UNKNOWN):
        return value
    out, thrown = _eval(default, env)
    if thrown or any(e.key() != env.key() for e, _ in out):
        raise Unsupported("a default that may throw or change something")
    if value is UNKNOWN or len(out) != 1:
        for _, v in out:
            _lose(v)
        return UNKNOWN
    return out[0][1]


def _iterate(value: object) -> object:
    """The elements ``for...of`` and an array pattern go through: a list, or UNKNOWN; raises
    _Throw for something that isn't iterable."""
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return list(value)
    if isinstance(value, _Collection):
        if value.kind == "Map":
            return [[k, v] for k, v in value.pairs]
        return [k for k, _ in value.pairs]
    if value is UNKNOWN or value is STRANGER:
        return UNKNOWN
    raise _Throw  # undefined, null, a number, a plain object, a function


def _object_rest(value: object, taken: set[object]) -> object:
    """``...rest`` in an object pattern: the other keys of a known object."""
    if isinstance(value, dict) and not isinstance(value, _Context):
        return {k: v for k, v in value.items() if k not in taken}
    return UNKNOWN


# --- files of the repository (require) -------------------------------------------------------------


_MODULE, _EXPORTS = _Marker("module"), _Marker("exports")  # a required file's own globals
_EXPORTED = "\x00exports"  # the name that holds what the file exports so far
_LOADED = _Marker("loaded")  # ... once the file has loaded (its exports are in a cell of _MODULES)
_WORKSPACE = "\x02workspace"  # process.env.GITHUB_WORKSPACE: the repository's root
_READ: list[Callable[[str], str | None] | None] = [None]
# path -> (the cell of its exports, every value the file's functions can see after loading), or
# None while its top level runs
_MODULES: dict[str, tuple[_Cell, dict[str | _Cell, object]] | None] = {}
_PINNED: set[_Cell] = set()  # cells of required files: a second require sees them, so they stay
_HOME: list[str] = [""]  # the folder relative requires start from (the root in the workflow)
_EXTENSIONS = ("", ".js")


def resolve(spec: str, home: str) -> str | None:
    """The repository path (relative to its root, with ``/``) that ``require(spec)`` names from a
    file in ``home`` (``""``: the workflow's script, which github-script runs in the
    workspace), or None for a package or a path out of the repository."""
    if spec.startswith(_WORKSPACE + "/"):
        path = spec[len(_WORKSPACE) + 1 :]
    elif spec.startswith(("./", "../")):
        path = posixpath.join(home, spec)
    else:
        return None
    path = posixpath.normpath(path)
    if path == "." or path == ".." or path.startswith(("../", "/")):
        return None
    return path


_REQUIRE = re.compile(
    r"""\brequire\s*\(\s*(?:'([^'\n]*)'|"([^"\n]*)"|`\$\{\s*process\.env\.GITHUB_WORKSPACE\s*\}(/[^`\n$]*)`)\s*\)"""
)


def required(text: str, home: str = "") -> list[str]:
    """The repository paths a script in ``home`` may require (``require('./x')`` may be
    ``x`` or ``x.js``), for reading the files ahead of ``run``."""
    paths: list[str] = []
    for single, double, workspace in _REQUIRE.findall(text):
        spec = _WORKSPACE + workspace if workspace else single or double
        if (path := resolve(spec, home)) is not None:
            paths += [path + ext for ext in _EXTENSIONS]
    return list(dict.fromkeys(paths))


def _require(spec: str, env: _Env) -> tuple[_Env, object] | None:
    """What ``require(spec)`` gives for a file of the repository, with the env that has the
    file's names in it; None for a package, a file that isn't there or no reader."""
    read = _READ[0]
    path = resolve(spec, _HOME[-1])
    if read is None or path is None:
        return None
    for name in (path + ext for ext in _EXTENSIONS):
        if name not in _MODULES:
            text = read(name)
            if text is None:
                continue
            _MODULES[name] = None  # a cycle: Unsupported now, not a RecursionError later
            _MODULES[name] = _load(name, text)
        loaded = _MODULES[name]
        if loaded is None:
            raise Unsupported("a require cycle")
        cell, names = loaded
        if cell in env.names:
            return env, env.names[cell]  # loaded before on this path: as it is now
        # The file was run once, on its own. What else it read (a file it requires, a global)
        # must be the same here.
        if any(c in env.names and _content(env.names[c]) != _content(v) for c, v in names.items()):
            raise Unsupported("a required file that sees something changed")
        return replace(env, names={**env.names, **names}), names[cell]
    return None


def _load(path: str, text: str) -> tuple[_Cell, dict[str | _Cell, object]]:
    """Runs a file's top level (``module``/``exports`` its own; a path that throws is left out:
    the file is taken to load) and gives the cell with what it exports and every value it leaves.
    Its functions keep the file's names."""
    mark = _fresh()
    _HOME.append(posixpath.dirname(path))
    try:
        program = _program(text)
        _REWRITTEN.update(_rewritten(program))
        env = _Env({}, {}, False, False).opened(_cells({"module"}), _MODULE)
        env = env.opened(_cells({"exports"}), _EXPORTS).opened(_cells({_EXPORTED}), {})
        exported = env.scope[_EXPORTED]
        env = _enter(env, {"module", "exports"}, program)
        ends = [end for end in _block(program, [env]) if end.kind != "throw"]
    finally:
        _HOME.pop()
    if not ends or any(
        end.kind not in ("normal", "return") or end.env.failed or end.env.outputs or end.env.asked
        for end in ends
    ):
        raise Unsupported("a required file that doesn't just load")
    if len({_content(end.env.names[exported]) for end in ends}) > 1:
        raise Unsupported("a required file that exports different things")
    exports = ends[0].env.names[exported]
    lefts = [_leave(end.env, {_EXPORTED: exported}, mark).names for end in ends]
    names: dict[str | _Cell, object] = {}
    for c in dict.fromkeys(c for left in lefts for c in left):
        same = len({_content(left.get(c, UNKNOWN)) for left in lefts}) == 1
        names[c] = lefts[0].get(c, UNKNOWN) if same else UNKNOWN  # it depends on the path the file took
    for other in _MODULES.values():
        if other is not None and any(
            c in names and _content(names[c]) != _content(v) for c, v in other[1].items()
        ):
            raise Unsupported("a required file that changes another one")
    names[exported] = _LOADED
    cell = _cells({_EXPORTED})[_EXPORTED]
    names[cell] = exports
    _PINNED.update(c for c in names if isinstance(c, _Cell))
    return cell, names


@lru_cache(maxsize=64)
def _program(text: str) -> list[_Node]:
    """A required file parsed once (``run`` follows a script once per association)."""
    return _Parser(_tokens(text, {})).program()


def _export(env: _Env, keys: list[str], value: object) -> _Env:
    """``module.exports = v`` (no keys) or ``exports.x = v`` / ``module.exports.x = v``."""
    if env.get(_EXPORTED) is _LOADED:
        raise Unsupported("an export written after the file loaded")
    if not keys:
        return env.with_name(_EXPORTED, value)
    current = env.get(_EXPORTED)
    if len(keys) > 1 or not isinstance(current, dict):
        raise Unsupported("an export not followed")
    return env.with_name(_EXPORTED, {**current, keys[0]: value})


def _own_method(callee: _Node, env: _Env) -> bool:
    """``obj.f(...)`` where ``obj`` is an object of the script's own holding a function (``lib.check``
    from a required file)."""
    path = _callee_path(callee) if callee.kind == "member" else None
    if not path or not isinstance(env.get(path[0]), dict):
        return False
    try:
        out, thrown = _eval(callee, env)
    except (Unsupported, _Throw):
        return False
    return not thrown and bool(out) and all(isinstance(v, _Fn) for _, v in out)
