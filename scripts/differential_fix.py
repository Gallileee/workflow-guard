"""Do scripts still do the same after ``--fix`` moved their ``${{ }}`` into variables?

Random bash and github-script code is run for real, three times:

1. as written, with a harmless value pasted for each expression, as GitHub does;
2. after the fix, with the same values in variables: it must print the same;
3. after the fix, with hostile values: it must print them as they are and run nothing of them.

    python scripts/differential_fix.py --seed 7 --count 3000

Every command prints its arguments one by one (``<a><b c>``), so a word that got split shows.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from workflow_guard.expressions import find_expressions
from workflow_guard.quoting import Unclear, in_javascript, in_shell

HOSTILE = [
    "$(touch PWNED)",
    "`touch PWNED`",
    '"; touch PWNED; "',
    "'; touch PWNED; '",
    "a  b * ~ $HOME ${HOME}",
    "x\ntouch PWNED\nEOF\ntouch PWNED\n",
    "' + require('fs').writeFileSync('PWNED', '') + '",
    '"); require("fs").writeFileSync("PWNED", ""); ("',
    "${require('fs').writeFileSync('PWNED', '')}",
    "`); require('fs').writeFileSync('PWNED', ''); (`",
    "Q\\nQ\\",
    "*/ require('fs').writeFileSync('PWNED', '') /*",
]


def bash() -> str | None:
    """Git's bash on Windows, where plain ``bash`` may be WSL's."""
    if os.name == "nt":
        git = shutil.which("git")
        found = [p / "bin" / "bash.exe" for p in Path(git).parents] if git else []
        return next((str(p) for p in found if p.is_file()), None)
    return shutil.which("bash")


# --- random scripts -------------------------------------------------------------------------------


class Bash:
    def __init__(self, r: random.Random) -> None:
        self.r, self.n, self.depth = r, 0, 0

    def expr(self) -> str:
        self.n += 1
        return f"${{{{ v{self.n - 1} }}}}"

    def part(self) -> str:
        """A piece of a word."""
        r, e = self.r, self.expr
        choices: list[Callable[[], str]] = [
            lambda: r.choice(["a", "b1", "-x", "k=", "a.b", "/", "_"]),
            lambda: r.choice(["\\'", '\\"', "\\$", "\\ ", '"$A"', "${A}", "$'t\\''", "'#'", "a#b"]),
            e,
            lambda: f'"{self.double()}"',
            lambda: f'"{self.double()}"',
            lambda: "'" + "".join(r.choice(["q ", '"', "$A", "\\", "{", e(), e()]) for _ in range(3)) + "'",
        ]
        if self.depth < 2:
            choices.append(lambda: f'"$({self.nested()})"')
        return r.choice(choices)()

    def double(self) -> str:
        r, e = self.r, self.expr
        # Not "$A" before an expression: the pasted text would become a part of the variable's name.
        parts = ["w ", "'", '\\"', "$A ", "${A}", "1", "[", "\\\\", "(", ")"]
        out = [r.choice([*parts, e(), e(), e()]) for _ in range(r.randint(1, 4))]
        if self.depth < 2 and r.random() < 0.2:
            out.append(f"$({self.nested()})")
        return "".join(out)

    def nested(self) -> str:
        self.depth += 1
        text = self.r.choice(
            [
                lambda: f"show {self.word()}",
                lambda: f"show {self.word()} | cat",
                lambda: f"case a in a) show {self.word()};; esac",
                lambda: f"cat <<EOF\n{self.double()}\nEOF\n",
            ]
        )()
        self.depth -= 1
        return text

    def word(self) -> str:
        return "".join(self.part() for _ in range(self.r.choice([1, 1, 2, 3])))

    def words(self) -> str:
        return " ".join(self.word() for _ in range(self.r.randint(1, 3)))

    def statement(self) -> str:
        r = self.r
        return r.choice(
            [
                lambda: f"show {self.words()}",
                lambda: f"show {self.words()}",
                lambda: f"show {self.words()} \\\n  {self.word()} | cat",
                lambda: f'B={self.word()}\nshow "$B"',
                lambda: f'export B={self.word()}; show "$B"',
                lambda: f"B={self.word()} show {self.word()}",
                lambda: f"if [ {self.word()} = {self.word()} ]; then show y; else show {self.word()}; fi",
                lambda: f"[[ {self.word()} == a ]] && show y || show {self.word()}",
                lambda: f"case {self.word()} in\n  a | b) show 1 ;;\n  *) show {self.word()} ;;\nesac",
                lambda: f"cat <<EOF\n{self.double()}\n{self.double()}\nEOF",
                lambda: f"cat <<-'E F' | cat; show {self.word()}\n\tit's\n\tE F",
                lambda: f"cat <<EOF | cat\n'{self.double()}\nEOF\nshow {self.word()}",
                lambda: f"cat <<< {self.word()}",
                lambda: f"show {self.word()} > out.txt 2>&1; cat out.txt",
                lambda: f"# it's {self.expr()} \"\nshow {self.word()} # {self.expr()}'",
                lambda: f'f() {{ show "$1" {self.word()}; }}\nf {self.word()}',
                lambda: f"(show {self.word()}; show {self.word()})",
                lambda: f"{{ show {self.word()}; }} | cat",
                lambda: f"for i in 1 2; do show $i {self.word()}; done",
                lambda: f'for i in {self.word()}; do show "$i"; done',
                lambda: f'C=({self.words()})\nshow "${{C[@]}}"',
                lambda: f"cat <(show {self.word()})",
                lambda: f"show $((1 + 2)) {self.word()}",
                lambda: f"! show {self.word()} || show {self.word()}",
            ]
        )()

    def script(self) -> str:
        return "\n".join(self.statement() for _ in range(self.r.randint(1, 4))) + "\n"


class JavaScript:
    def __init__(self, r: random.Random) -> None:
        self.r, self.n, self.depth = r, 0, 0

    def expr(self) -> str:
        self.n += 1
        return f"${{{{ v{self.n - 1} }}}}"

    def value(self) -> str:
        r, e = self.r, self.expr
        text = ["a ", "\\n", "\\\\", "//", "/*", "{", "}", "1", e(), e(), e()]

        def parts(more: list[str]) -> str:
            return "".join(r.choice([*text, *more]) for _ in range(r.randint(1, 4)))

        self.depth += 1
        choices: list[Callable[[], str]] = [
            lambda: f"'{e()}'",
            lambda: f'"{e()}"',
            lambda: "'" + parts(['"', "\\'"]) + "'",
            lambda: '"' + parts(["'", '\\"', "`"]) + '"',
            lambda: "`" + parts(["'", '"', "\\`", "\n", "${A}", "$ "]) + "`",
            lambda: "/['\"`/]/.test('a')",
            lambda: "6 / 2 / 1",
        ]
        if self.depth < 4:
            choices += [
                lambda: "`" + parts(["'"]) + "${" + self.value() + "}`",
                lambda: f"{{a: {self.value()}, 'b': {self.value()}}}.a",
                lambda: f"[{self.value()}, {self.value()}].length",
                lambda: f"({self.value()} ? {self.value()} : {self.value()})",
                lambda: f"({self.value()} + {self.value()})",
                lambda: f"({self.value()}).length",
            ]
        out = r.choice(choices)()
        self.depth -= 1
        return f"({out})" if out.startswith("{") else out

    def statement(self) -> str:
        return self.r.choice(
            [
                lambda: f"show({self.value()});",
                lambda: f"const x{self.n} = {self.value()}; // it's {self.expr()}",
                lambda: f'/* " {self.expr()} */ show({self.value()}, {self.value()})',
                lambda: f"if ({self.value()} === 'a') {{ show(1) }} else {{ show({self.value()}) }}",
            ]
        )()

    def script(self) -> str:
        return "\n".join(self.statement() for _ in range(self.r.randint(1, 4))) + "\n"


# --- the fix, and running it ------------------------------------------------------------------------


@dataclass
class Case:
    script: str
    fixed: str
    names: list[str]
    """The variable of each expression that was moved."""
    kept: list[tuple[int, int]]
    """The expressions that were left in ``fixed``: which one, and how many there are."""
    hostile: dict[str, str]


@dataclass
class Report:
    made: int = 0
    unclear: int = 0
    compared: int = 0
    attacked: int = 0
    moved: int = 0
    kept: int = 0
    differences: list[str] = field(default_factory=list)

    def text(self) -> str:
        return (
            f"{self.made} scripts, {self.unclear} unclear; {self.moved} expressions moved, {self.kept} kept;"
            f" {self.compared} compared, {self.attacked} attacked, {len(self.differences)} differences"
        )


def harmless(name: str) -> str:
    return f"v-{name}.0"


def paste(script: str) -> str:
    """What GitHub makes of the expressions, for harmless values."""
    for expr in reversed(list(find_expressions(script))):
        script = script[: expr.start] + harmless(expr.inner.strip()) + script[expr.end :]
    return script


def make(language: str, seed: int, count: int, report: Report) -> list[Case]:
    r = random.Random(seed)
    grammar, places_in = (Bash, in_shell) if language == "bash" else (JavaScript, in_javascript)
    cases = []
    for _ in range(count):
        script = grammar(r).script()
        exprs = list(find_expressions(script))
        report.made += 1
        try:
            places = places_in(script, exprs)
        except Unclear:
            report.unclear += 1
            continue
        edits, names, kept = set(), [], []
        for i, (expr, place) in enumerate(zip(exprs, places, strict=True)):
            if place.refusal(True):
                kept.append((i, len(exprs)))
                continue
            names.append(expr.inner.strip().upper())
            edits |= set(place.edits(names[-1]))
        fixed = script
        for start, end, text in sorted(edits, reverse=True):
            fixed = fixed[:start] + text + fixed[end:]
        report.moved += len(names)
        report.kept += len(kept)
        cases.append(Case(script, fixed, names, kept, {n: r.choice(HOSTILE) for n in names}))
    return cases


_BASH = """cd "$1"; A='a  $z'; show() { printf '<%s>' "$@"; echo; }
run() { ( [ ! -f "$1.env" ] || . "./$1.env"; . "./$2" ) > "$3" 2>&1 < /dev/null; echo "= $?" >> "$3"; }
for f in *.old; do n=${f%.old}
  run none "$n.old" "$n.out1"; run "$n.a" "$n.new" "$n.out2"
  [ ! -f "$n.b.env" ] || run "$n.b" "$n.new" "$n.out3"
  if [ -f PWNED ]; then echo > "$n.pwned"; rm PWNED; fi
done"""

_NODE = """const fs = require('fs'), dir = process.argv[2]; process.chdir(dir);
const A = 'a $z', run = (code, env) => { const out = []; Object.assign(process.env, env);
  try { new Function('show', 'A', 'require', code)((...a) => out.push(a), A, require) }
  catch (e) { out.push(e instanceof SyntaxError ? 'SyntaxError' : String(e)) }
  return JSON.stringify(out) };
for (const c of JSON.parse(fs.readFileSync('cases.json', 'utf8'))) {
  const out = [run(c.old, {}), run(c.new, c.a), c.b && run(c.new, c.b)];
  const pwned = fs.existsSync('PWNED'); if (pwned) fs.unlinkSync('PWNED');
  console.log(JSON.stringify([...out, pwned])) }"""


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def run_bash(cases: list[Case], folder: Path) -> list[tuple[str, str, str | None, bool]]:
    def write(name: str, text: str) -> None:
        (folder / name).write_bytes(text.encode())

    for i, c in enumerate(cases):
        write(f"{i}.old", paste(c.script))
        write(f"{i}.new", paste(c.fixed))
        write(f"{i}.a.env", "".join(f"export {n}={_quoted(harmless(n.lower()))}\n" for n in c.names))
        if not c.kept:
            write(f"{i}.b.env", "".join(f"export {n}={_quoted(v)}\n" for n, v in c.hostile.items()))
    write("run.sh", _BASH)
    subprocess.run([bash(), "run.sh", "."], cwd=folder, check=True, capture_output=True)

    def read(name: str) -> str:
        return (folder / name).read_bytes().decode("utf-8", "replace")

    return [
        (
            read(f"{i}.out1").replace(f"{i}.old", "FILE"),
            read(f"{i}.out2").replace(f"{i}.new", "FILE"),
            None if c.kept else read(f"{i}.out3").replace(f"{i}.new", "FILE"),
            (folder / f"{i}.pwned").exists(),
        )
        for i, c in enumerate(cases)
    ]


def run_node(cases: list[Case], folder: Path) -> list[tuple[str, str, str | None, bool]]:
    data = [
        {
            "old": paste(c.script),
            "new": paste(c.fixed),
            "a": {n: harmless(n.lower()) for n in c.names},
            "b": None if c.kept else c.hostile,
        }
        for c in cases
    ]
    (folder / "cases.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "run.cjs").write_text(_NODE, encoding="utf-8")
    done = subprocess.run(
        [shutil.which("node"), "run.cjs", "."], cwd=folder, check=True, capture_output=True, encoding="utf-8"
    )
    return [tuple(json.loads(line)) for line in done.stdout.splitlines()]


def compare(language: str, seed: int, count: int) -> Report:
    report = Report()
    cases = make(language, seed, count, report)
    with tempfile.TemporaryDirectory() as folder:
        results = (run_bash if language == "bash" else run_node)(cases, Path(folder))
    for case, (old, new, attacked, pwned) in zip(cases, results, strict=True):
        shown = f"--- before\n{case.script}--- after\n{case.fixed}"
        if not case.names or "syntax error" in old or "SyntaxError" in old or "here-document" in old:
            continue  # nothing to compare, or the random script isn't one bash or Node reads
        report.compared += 1
        if old != new:
            report.differences.append(f"{shown}--- printed\n{old}--- now\n{new}")
        if pwned:
            report.differences.append(f"{shown}--- ran the value: {case.hostile}")
        if attacked is None:
            continue
        report.attacked += 1
        # A value may change which branch runs or how long a text is, but not what it is.
        for name, value in case.hostile.items():
            shown_value = json.dumps(value)[1:-1] if language != "bash" else value
            for form in (shown_value, shown_value.rstrip("\n")):  # $(...) drops the last line break
                attacked = attacked.replace(form, harmless(name.lower()))
        if language == "bash" and _loose(attacked) != _loose(new):
            report.differences.append(f"{shown}--- with {case.hostile}\n{attacked}--- expected\n{new}")
    return report


def _loose(text: str) -> str:
    """Without what tells the values apart, and the line breaks ``$(...)`` cuts off."""
    out = text.replace("\n", "")
    while (at := out.find("v-v")) != -1:
        end = out.index(".0", at) + 2
        out = out[:at] + "V" + out[end:]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--language", choices=("bash", "javascript"), default="bash")
    args = parser.parse_args()
    report = compare(args.language, args.seed, args.count)
    print(report.text())
    for difference in report.differences[:5]:
        print("\n" + difference)
    return 1 if report.differences else 0


if __name__ == "__main__":
    sys.exit(main())
