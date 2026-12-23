"""Random github-script steps, run in Node and in the evaluator (``workflow_guard.jscript``).

WG010 says nothing about a step the evaluator says always fails for a stranger, so a wrong
"fails" hides a hole. This makes small random scripts from a seeded grammar, runs each one in Node
(``differential.js``, in a few worlds: what the payload holds, whether API calls work, what a
library does with a callback) and in the evaluator, and reports a script where

- the evaluator says "fails" and Node passes in some world, or
- Node passes with outputs that none of the evaluator's paths has.

The other way round (the evaluator says "may pass", Node fails) is only counted: it's cautious by
design.

Usage: ``python scripts/differential.py [--count 20000] [--seed 1] [--show 5]``. Needs Node on the
PATH and workflow_guard installed. Exits with 1 when it finds a difference, 2 without Node.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from workflow_guard.conditions import STRANGER, UNKNOWN
from workflow_guard.jscript import Result, run

RUNNER = Path(__file__).with_name("differential.js")
WORLDS = 3
_BATCH = 2000


# --- the grammar -----------------------------------------------------------------------------------


@dataclass
class _Scope:
    """The names a place in the script can see, by what they (probably) hold."""

    names: dict[str, str]
    is_async: bool = True
    in_function: bool = False
    in_loop: bool = False
    in_switch: bool = False
    in_block: bool = False
    own: set[str] = field(default_factory=set)  # declared right here: they can't be again

    def inner(self, **changes: bool) -> _Scope:
        return replace(self, names=dict(self.names), own=set(), **{"in_block": True, **changes})

    def of(self, *kinds: str) -> list[str]:
        return [n for n, k in self.names.items() if k in kinds]


class Maker:
    """One random script: ``Maker(random.Random(seed)).script()``."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.size = 0

    def script(self) -> str:
        scope = _Scope({})
        lines = ["const lib = require('lib')"] if self.rng.random() < 0.4 else []
        if lines:
            scope.names["lib"] = "lib"
        for kind in self.rng.sample(["num", "bool", "str", "obj", "list", "map", "set"], 4):
            lines.append(self.declare(scope, kind))
        lines += [self.statement(scope, 2) for _ in range(self.rng.randint(2, 5))]
        for i in range(self.rng.randint(1, 3)):
            lines.append(f"core.setOutput('o{i}', {self.shown(scope)})")
        if self.rng.random() < 0.7:
            lines.append(f"if ({self.test(scope, 1)}) core.setFailed('no')")
        if self.rng.random() < 0.3:
            lines.append(f"return {self.shown(scope)}")
        return "\n".join(lines)

    # -- names

    def pick(self, scope: _Scope, *kinds: str) -> str:
        """A name of one of ``kinds``, sometimes any other, rarely one that isn't there."""
        r = self.rng.random()
        names = scope.of(*kinds)
        if r < 0.01:
            return "nowhere"
        if r < 0.04 or not names:
            names = [n for n in scope.names if n != "lib"]
        return self.rng.choice(names) if names else "nowhere"

    def name(self, scope: _Scope, kind: str) -> str:
        name = self.rng.choice([n for n in "abcdefghijklmnopqrstuvw" if n not in scope.own][:8])
        scope.names[name] = kind
        scope.own.add(name)
        return name

    # -- expressions

    def shown(self, scope: _Scope) -> str:
        """Something to put out: a value with a text of its own."""
        obj = self.pick(scope, "obj")
        many = self.pick(scope, "list")
        return self.rng.choice(
            [
                self.expr(scope, 1),
                self.pick(scope, "num", "bool", "str"),
                self.pick(scope, "num", "bool", "str"),
                f"{obj}.{self.key()}",
                f"{obj}?.a?.b",
                f"{many}.length",
                f"{many}[{self.rng.randint(0, 2)}]",
                f"{self.pick(scope, 'set', 'map')}.size",
                f"JSON.stringify({self.pick(scope, 'obj', 'list')})",
                f"{self.pick(scope, 'map')}.get({self.literal()})",
                f"String({self.pick(scope, 'num', 'bool', 'str')})",
            ]
        )

    def key(self) -> str:
        return self.rng.choice(["a", "b", "ok"])

    def literal(self) -> str:
        return self.rng.choice(["0", "1", "2", "''", "'a'", "'b'", "true", "false", "null", "undefined"])

    def test(self, scope: _Scope, depth: int) -> str:
        r = self.rng.random()
        if r < 0.25:
            return self.pick(scope, "bool", "num", "str")
        if r < 0.4:
            return f"!{self.pick(scope, 'bool', 'obj', 'num')}"
        if r < 0.5:
            return "context.payload.flag"
        if r < 0.75:
            op = self.rng.choice(["===", "!==", "==", "<", ">=", "!="])
            return f"{self.expr(scope, depth - 1)} {op} {self.expr(scope, depth - 1)}"
        if r < 0.85:
            return f"{self.pick(scope, 'list')}.includes({self.literal()})"
        if r < 0.92:
            return f"{self.pick(scope, 'map', 'set')}.has({self.literal()})"
        return f"{self.pick(scope, 'obj')}.{self.key()}"

    def expr(self, scope: _Scope, depth: int) -> str:
        self.size += 1
        rng = self.rng
        if depth <= 0 or self.size > 60:
            return rng.choice(
                [
                    self.literal(),
                    self.pick(scope, "num", "bool", "str"),
                    self.pick(scope, "obj", "list"),
                    f"{self.pick(scope, 'obj')}.{self.key()}",
                ]
            )
        e = lambda: self.expr(scope, depth - 1)  # noqa: E731
        options = [
            lambda: f"({e()} {rng.choice(['+', '&&', '||', '??', '===', '<', '-'])} {e()})",
            lambda: f"({self.test(scope, depth - 1)} ? {e()} : {e()})",
            lambda: f"`{rng.choice(['', 'v'])}${{{e()}}}`",
            lambda: f"[{e()}, {e()}]",
            lambda: f"[...{self.pick(scope, 'list', 'set')}, {e()}]",
            lambda: f"{{ {self.key()}: {e()}, {self.key()}: {e()} }}",
            lambda: f"{{ ...{self.pick(scope, 'obj')}, {self.key()}: {e()} }}",
            lambda: f"({self.write(scope, depth - 1)})",
            lambda: f"({self.write(scope, depth - 1)}, {e()})",
            lambda: f"{self.pick(scope, 'obj')}[{rng.choice(['context.payload.key', repr(self.key())])}]",
            lambda: f"{self.pick(scope, 'list')}[{rng.choice(['0', '1', 'context.payload.n'])}]",
            lambda: f"{self.pick(scope, 'obj')}?.{self.key()}{rng.choice(['', '.b', '?.b'])}",
            lambda: self.change(scope, depth - 1),
            lambda: self.over(scope, depth - 1),
            lambda: self.over(scope, depth - 1),
            lambda: self.call(scope, depth - 1),
            lambda: self.call(scope, depth - 1),
            lambda: self.call(scope, depth - 1),
            lambda: self.promise(scope, depth - 1),
            lambda: self.function(scope, depth - 1),
            lambda: rng.choice(
                [
                    f"new Map([[{self.literal()}, {e()}]])",
                    f"new Set([{e()}, {e()}])",
                    f"typeof {self.pick(scope, 'obj', 'num')}",
                    f"JSON.stringify({self.pick(scope, 'obj')}, null, 1)",
                    f"{self.pick(scope, 'obj')}.{rng.choice(['toString', 'constructor', 'length'])}",
                    self.pick(scope, "list")
                    + rng.choice([".slice(0, 1)", ".concat([3])", ".join()", ".at(0)"]),
                    f"{self.pick(scope, 'list')}.filter((x) => /^[a/]/i.test(x))",
                    f"('a' in {self.pick(scope, 'obj')})",
                    f"-{self.pick(scope, 'num', 'str')}",
                    f"Object.{rng.choice(['keys', 'values', 'entries'])}({self.pick(scope, 'obj')})",
                    f"{self.pick(scope, 'str')}.{rng.choice(['toUpperCase()', 'length', 'trim()'])}",
                    f"{self.pick(scope, 'num')}{rng.choice(['++', '--'])}",
                    "context.payload.n",
                    "context.payload.obj.a",
                    "context.payload.obj['a']",
                    "context.payload.list",
                    "context.actor",
                    rng.choice(["context.runId", "context.payload.comment.id", "core.ExitCode.Success"]),
                    f"({self.pick(scope, 'obj')}?.status === 200)",
                    self.pick(scope, "obj") + "?.data?.user?." + rng.choice(["id", "type", "login"]),
                    f"nowhere({self.write(scope, 0)})",
                    f"{self.pick(scope, 'obj')}.a.b({self.write(scope, 0)})",
                ]
            ),
        ]
        return rng.choice(options)()

    def change(self, scope: _Scope, depth: int) -> str:
        """A method that changes what it's called on."""
        r, e = self.rng.random(), self.expr(scope, depth)
        if r < 0.5:
            many = self.pick(scope, "list")
            return f"{many}.{self.rng.choice(['push', 'push', 'unshift', 'pop', 'shift', 'reverse'])}({e})"
        if r < 0.75:
            return f"{self.pick(scope, 'set')}.{self.rng.choice(['add', 'add', 'delete'])}({e})"
        return f"{self.pick(scope, 'map')}.set({self.literal()}, {e})"

    def over(self, scope: _Scope, depth: int) -> str:
        """An array method with a callback."""
        many = self.rng.choice([self.pick(scope, "list")] * 4 + ["context.payload.list"])
        method = self.rng.choice(
            ["some", "every", "find", "findIndex", "filter", "map", "forEach", "reduce", "flatMap"]
        )
        return f"{many}.{method}({self.function(scope, depth, 1)})"

    def write(self, scope: _Scope, depth: int) -> str:
        rng, e = self.rng, self.expr(scope, depth)
        r = rng.random()
        if r < 0.5:
            op = rng.choice(["=", "=", "=", "=", "+=", "||=", "&&=", "??="])
            return f"{self.pick(scope, 'num', 'bool', 'str', 'obj', 'list')} {op} {e}"
        if r < 0.8:
            return f"{self.pick(scope, 'obj')}.{self.key()} {rng.choice(['=', '=', '=', '||=', '+='])} {e}"
        if r < 0.9:
            return f"{self.pick(scope, 'list')}[{rng.randint(0, 1)}] = {e}"
        return f"{self.pick(scope, 'obj')}.a.b = {e}"

    def function(self, scope: _Scope, depth: int, params: int | None = None) -> str:
        rng = self.rng
        inner = scope.inner(
            is_async=rng.random() < 0.4, in_function=True, in_loop=False, in_switch=False, in_block=False
        )
        count = rng.randint(0, 2) if params is None else params
        names = [self.name(inner, rng.choice(["num", "obj", "bool"])) for _ in range(count)]
        head = f"{'async ' if inner.is_async else ''}({', '.join(names)}) => "
        if rng.random() < 0.4:
            body = self.expr(inner, depth)
            return head + (f"({body})" if body.startswith("{") else body)
        lines = [self.statement(inner, max(depth, 1)) for _ in range(rng.randint(1, 2))]
        if rng.random() < 0.6:
            lines.append(f"return {self.expr(inner, depth)}")
        return head + "{ /*tick*/ " + "; ".join(lines) + " }"

    def call(self, scope: _Scope, depth: int) -> str:
        rng = self.rng
        wait = "await " if scope.is_async and rng.random() < 0.7 else ""
        r = rng.random()
        if r < 0.6 and scope.of("fn"):
            args = ", ".join(self.expr(scope, depth) for _ in range(rng.randint(0, 2)))
            return f"({wait}{self.pick(scope, 'fn')}({args}))"
        if r < 0.7:
            return f"({wait}core.group('g', {self.function(scope, depth, 0)}))"
        if "lib" in scope.names:
            what = rng.choice([self.function(scope, depth), self.pick(scope, "fn", "obj", "list")])
            return f"({wait}lib.{rng.choice(['run', 'run', 'on'])}({what}))"
        return f"({wait}({self.function(scope, depth, 0)})())"

    def promise(self, scope: _Scope, depth: int) -> str:
        rng = self.rng
        wait = "await " if scope.is_async and rng.random() < 0.8 else ""
        api = "github.rest.issues.get({ ...context.repo })"
        ask = "github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })"
        start = rng.choice(
            [api, ask, f"Promise.resolve({self.expr(scope, depth)})", f"Promise.reject({self.literal()})"]
        )
        r = rng.random()
        if r < 0.08 and wait:
            done = rng.choice(
                ["ok()", f"if ({self.test(scope, 0)}) ok(1)", f"if ({self.test(scope, 0)}) return; ok()"]
            )
            return f"({wait}new Promise((ok) => {{ {done} }}))"
        if r < 0.5:
            step = rng.choice(["then", "catch", "finally"])
            return f"({wait}{start}.{step}({self.function(scope, depth, 0 if step == 'finally' else 1)}))"
        if r < 0.7:
            other = self.expr(scope, depth)
            return f"({wait}Promise.{rng.choice(['all', 'allSettled'])}([{start}, {other}]))"
        return f"({wait}{start})"

    # -- statements

    def declare(self, scope: _Scope, kind: str | None = None) -> str:
        rng = self.rng
        word = rng.choice(["let", "let", "const", "let" if scope.in_block else "var"])
        kind = kind or rng.choice(["num", "bool", "str", "obj", "list", "map", "set", "fn", "fn", "any"])
        key, value = self.key(), self.expr(scope, 1)
        made = {
            "num": lambda: rng.choice(["0", "1", "2"]),
            "bool": lambda: rng.choice(["true", "false"]),
            "str": lambda: rng.choice(["''", "'a'", "' b '", "'é'"]),
            "obj": lambda: rng.choice(
                [f"{{ {key}: {value} }}", "{ a: { b: 1 }, ok: false }", "{ ok: false }"]
            ),
            "list": lambda: rng.choice(["[]", "[1, 2]", f"[{value}]", "[{ ok: false }]"]),
            "map": lambda: rng.choice(["new Map()", "new Map([['a', 1]])"]),
            "set": lambda: rng.choice(["new Set()", "new Set(['a', 1])"]),
            "fn": lambda: self.function(scope, 2),
            "any": lambda: self.expr(scope, 2),
        }[kind]()
        if kind == "any":
            kind = rng.choice(["obj", "num", "list"])
            if rng.random() < 0.3:
                pattern = rng.choice(["{{ {0}, ok }}", "[{0}, ...{1}]", "{{ a: {0} = 1 }}"])
                name = self.name(scope, "num")
                return f"{word} {pattern.format(name, 'r' + name)} = {made}"
        return f"{word} {self.name(scope, kind)} = {made}"

    def function_statement(self, scope: _Scope) -> str:
        name = self.name(scope, "fn")
        inner = scope.inner(
            is_async=self.rng.random() < 0.4, in_function=True, in_loop=False, in_switch=False, in_block=False
        )
        param = self.name(inner, self.rng.choice(["obj", "num"]))
        lines = "; ".join(self.statement(inner, 1) for _ in range(self.rng.randint(1, 2)))
        word = "async function" if inner.is_async else "function"
        return f"{word} {name}({param}) {{ /*tick*/ {lines}; return {self.expr(inner, 1)} }}"

    def block(self, scope: _Scope, depth: int, **changes: bool) -> str:
        inner = scope.inner(**changes)
        lines = "; ".join(self.statement(inner, depth - 1) for _ in range(self.rng.randint(1, 3)))
        return "{ " + lines + " }"

    def statement(self, scope: _Scope, depth: int) -> str:
        rng = self.rng
        self.size += 1
        if depth <= 0 or self.size > 60:
            return ";" + self.write(scope, 0)
        r = rng.random()
        if r < 0.17:
            return self.declare(scope)
        if r < 0.2:
            return self.function_statement(scope)
        if r < 0.42:
            return ";" + self.write(scope, 2)
        if r < 0.5:
            return ";" + self.change(scope, 1)
        if r < 0.62:
            return ";" + rng.choice([self.call, self.promise, self.over])(scope, 2)
        if r < 0.72:
            other = f" else {self.block(scope, depth)}" if rng.random() < 0.4 else ""
            return f"if ({self.test(scope, 1)}) {self.block(scope, depth)}{other}"
        if r < 0.82:
            attempt = self.block(scope, depth)
            handler = scope.inner()
            handler.names["e"] = "obj"
            handler.own.add("e")
            parts = [f"try {attempt}"]
            if rng.random() < 0.85:
                parts.append(f"catch (e) {self.block(handler, depth)}")
            if len(parts) == 1 or rng.random() < 0.25:
                parts.append(f"finally {self.block(scope, depth)}")
            return " ".join(parts)
        if r < 0.88:
            return self.loop(scope, depth)
        if r < 0.92:
            return self.switch(scope, depth)
        if r < 0.94 and (scope.in_loop or scope.in_switch):
            word = rng.choice(["break", "continue"]) if scope.in_loop else "break"
            return f"if ({self.test(scope, 1)}) {word}"
        if r < 0.96:
            return f"if ({self.test(scope, 1)}) throw {self.expr(scope, 1)}"
        if r < 0.975:
            put = rng.choice(
                ["core.setOutput", "core.setOutput", "core['setOutput']", "((c) => c.setOutput)(core)"]
            )
            return f";{put}('o{rng.randint(0, 2)}', {self.shown(scope)})"
        if r < 0.98:
            return "core.setFailed('no')"
        if r < 0.983:
            return f";process.exitCode = {rng.choice(['0', '0', '1'])}"
        if r < 0.985:
            return f"process.on('exit', {self.function(scope, 1, 0)})"
        if r < 0.99 and not scope.in_function:
            return f"if ({self.test(scope, 1)}) process.exit({rng.choice(['', '0', '1'])})"
        return f"if ({self.test(scope, 1)}) return {self.expr(scope, 1)}"

    def switch(self, scope: _Scope, depth: int) -> str:
        """The cases see each other's names, also ones whose declaration was jumped over."""
        rng = self.rng
        subject = rng.choice(
            [self.pick(scope, "num", "bool", "str"), "context.payload.key", "true", self.expr(scope, 1)]
        )
        inner = scope.inner(in_switch=True)
        tests = [
            self.test(inner, 1) if subject == "true" else rng.choice([self.literal(), self.expr(inner, 1)])
            for _ in range(rng.randint(1, 3))
        ]
        heads = [f"case {test}:" for test in tests]
        if rng.random() < 0.7:
            heads.insert(rng.randint(0, len(heads)), "default:")
        parts = []
        for head in heads:
            lines = [self.statement(inner, depth - 1) for _ in range(rng.choice([0, 1, 1, 2]))]
            # not right in a case: the evaluator gives up on those
            lines = [f"{{ {x} }}" if x.startswith(("function ", "async function ")) else x for x in lines]
            if rng.random() < 0.6:
                lines.append("break")
            parts.append(f"{head} {'; '.join(lines)}")
        return f"switch ({subject}) {{ {'; '.join(parts)} }}"

    def loop(self, scope: _Scope, depth: int) -> str:
        rng = self.rng
        inner = scope.inner(in_loop=True)
        r = rng.random()
        if r < 0.55:
            items = rng.choice(
                [self.pick(scope, "list", "set"), self.pick(scope, "list"), "context.payload.list"]
            )
            word = "for await" if scope.is_async and rng.random() < 0.25 else "for"
            head = f"{word} ({rng.choice(['const', 'let'])} {self.name(inner, 'obj')} of {items})"
        elif r < 0.85:
            head = f"for (let i = 0; i < {rng.randint(1, 3)}; i++)"
            inner.names["i"] = "num"
        else:
            head = f"while ({self.pick(scope, 'num')}{rng.choice([' < 3', '-- > 0'])})"
        body = "; ".join(self.statement(inner, depth - 1) for _ in range(rng.randint(1, 2)))
        return f"{head} {{ /*tick*/ {body} }}"


def make(seed: int, count: int) -> Iterator[str]:
    """``count`` scripts, always the same ones for a seed (each has a seed of its own)."""
    for n in range(count):
        yield Maker(random.Random(f"{seed}/{n}")).script()


# --- comparing -------------------------------------------------------------------------------------


@dataclass
class Difference:
    script: str
    why: str


@dataclass
class Report:
    counts: Counter[str] = field(default_factory=Counter)
    differences: list[Difference] = field(default_factory=list)

    def text(self) -> str:
        c = self.counts
        share = 100 * c["compared"] / c["made"] if c["made"] else 0
        return (
            f"{c['made']} scripts made, {c['compared']} compared ({share:.0f}%): {c['fails']} said to fail,"
            f" {c['passes']} said to pass or maybe pass ({c['cautious']} of them always fail in Node).\n"
            f"Not compared: {c['given up on']} the evaluator doesn't follow, {c['endless']} don't end,"
            f" {c['invalid']} don't parse.\n"
            f"Differences: {len(self.differences)}"
        )


def node() -> str | None:
    return shutil.which("node")


def run_in_node(scripts: list[str]) -> list[list[dict] | None]:
    """What ``differential.js`` says about each script."""
    done = subprocess.run(
        [node() or "node", "--max-old-space-size=256", str(RUNNER)],
        input=json.dumps({"scripts": scripts, "worlds": WORLDS}),
        capture_output=True,
        encoding="utf-8",
        timeout=600,
    )
    if "heap out of memory" in done.stderr:  # one of them grew a value without end
        if len(scripts) == 1:
            return [[{"endless": True}]]
        half = len(scripts) // 2
        return run_in_node(scripts[:half]) + run_in_node(scripts[half:])
    if done.returncode != 0 or not done.stdout:
        raise RuntimeError(f"node failed ({done.returncode}): {done.stderr[-2000:]}")
    return json.loads(done.stdout)


def _matches(outputs: dict[str, object], real: dict[str, str]) -> bool:
    """Could a path of the evaluator with ``outputs`` be what Node put out?"""
    if any(key not in outputs for key in real):
        return False
    return all(
        value is UNKNOWN or real.get(key) == ("stranger-1" if value is STRANGER else value)
        for key, value in outputs.items()
    )


def difference(result: Result, outcomes: list[dict]) -> str | None:
    """What's wrong with the evaluator's ``result`` for a script Node ran."""
    for n, real in enumerate(outcomes):
        if real["fails"]:
            continue
        if result.fails:
            return f"the evaluator says it fails, Node passes in world {n}"
        if not any(_matches(outputs, real["outputs"]) for outputs in result.outputs):
            return f"Node puts out {real['outputs']} in world {n}, the evaluator {result.outputs}"
    return None


def compare(scripts: list[str]) -> Report:
    report = Report()
    for start in range(0, len(scripts), _BATCH):
        batch = scripts[start : start + _BATCH]
        for script, outcomes in zip(batch, run_in_node(batch), strict=True):
            report.counts["made"] += 1
            if outcomes is None:
                report.counts["invalid"] += 1
                continue
            if any("endless" in real for real in outcomes):
                report.counts["endless"] += 1
                continue
            result = run(script, {}, "NONE")
            if result is None:
                report.counts["given up on"] += 1
                continue
            report.counts["compared"] += 1
            report.counts["fails" if result.fails else "passes"] += 1
            if not result.fails and all(real["fails"] for real in outcomes):
                report.counts["cautious"] += 1
            if why := difference(result, outcomes):
                report.differences.append(Difference(script, why))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=20000, help="how many scripts to make (default 20000)")
    parser.add_argument("--seed", type=int, default=1, help="another seed makes other scripts (default 1)")
    parser.add_argument("--show", type=int, default=5, help="how many differences to print (default 5)")
    args = parser.parse_args(argv)
    if node() is None:
        print("differential: Node isn't on the PATH", file=sys.stderr)
        return 2
    report = compare(list(make(args.seed, args.count)))
    for d in sorted(report.differences, key=lambda d: len(d.script))[: args.show]:
        print(f"--- {d.why}\n{d.script}\n")
    print(report.text())
    return 1 if report.differences else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
