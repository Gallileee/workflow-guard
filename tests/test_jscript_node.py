"""The github-script evaluator against Node: random scripts, and ways it could come out wrong."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import differential  # noqa: E402

from workflow_guard.jscript import Result, run  # noqa: E402

HAVE_NODE = differential.node() is not None
needs_node = pytest.mark.skipif(
    not HAVE_NODE and not os.environ.get("CI"),
    reason="Node isn't on the PATH: the evaluator isn't compared with it",
)


@needs_node
def test_random_scripts_come_out_as_in_node():
    assert HAVE_NODE, "CI has to compare the evaluator with Node"
    report = differential.compare(list(differential.make(seed=1, count=1500)))
    print(report.text())
    shown = "\n\n".join(f"{d.why}\n{d.script}" for d in report.differences[:3])
    assert not report.differences, shown
    # It says something only while most scripts are followed and both answers are common.
    c = report.counts
    assert c["compared"] > 0.85 * c["made"]
    assert min(c["fails"], c["passes"]) > 0.25 * c["made"]


def test_a_seed_always_makes_the_same_scripts():
    assert list(differential.make(1, 20)) == list(differential.make(1, 20))
    assert list(differential.make(1, 20)) != list(differential.make(2, 20))


@pytest.mark.parametrize(
    ("result", "real", "wrong"),
    [
        (Result(True, False, []), {"fails": False, "outputs": {}}, True),
        (Result(True, False, []), {"fails": True, "outputs": {}}, False),
        (Result(False, False, [{"a": "1"}]), {"fails": True, "outputs": {}}, False),
        (Result(False, False, [{"a": "1"}]), {"fails": False, "outputs": {"a": "1"}}, False),
        (Result(False, False, [{"a": "1"}]), {"fails": False, "outputs": {"a": "2"}}, True),
        (Result(False, False, [{"a": "1"}]), {"fails": False, "outputs": {}}, True),
        (Result(False, False, [{}]), {"fails": False, "outputs": {"a": "1"}}, True),
        (Result(False, False, [{"a": differential.UNKNOWN}]), {"fails": False, "outputs": {"a": "2"}}, False),
    ],
)
def test_what_counts_as_a_difference(result, real, wrong):
    assert (differential.difference(result, [{"fails": True, "outputs": {}}, real]) is not None) is wrong


# Ways the evaluator can say "fails" (or give other outputs) where Node passes; most of them did.
SCRIPTS = [
    # A promise is an object: it's true, and what it writes comes later.
    "const allowed = async () => false\nif (!allowed()) core.setFailed('no')",
    "let ok = false\nconst p = (async () => { await 0; return ok })()\nok = true\n"
    "if (!(await p)) core.setFailed('no')",
    "let ok = true\n;(async () => { await 0; ok = false })()\nif (!ok) core.setFailed('no')",
    "let ok = false\nconst f = async () => { throw 1 }\nconst l = [f()]\nok = true\n"
    "try { await l[0] } catch {}\nif (!ok) core.setFailed('no')",
    "zz = 1\nconst p = (async () => { await 0; return zz })()\nzz = 2\n"
    "if ((await p) === 1) core.setFailed('no')",
    # process.exit decides, whatever core.setFailed said.
    "core.setFailed('no')\nprocess.exit(0)",
    "core.setFailed('no')\nprocess.exitCode = 0",
    "try { process.exit(0) } finally { core.setFailed('no') }",
    # Two paths that differ only in which names see the same object.
    "const o = { ok: false }\nlet p\nif (context.payload.flag) p = o\nelse p = { ok: false }\n"
    "p.ok = true\nif (!o.ok) core.setFailed('no')",
    "const o = { ok: false }\nlet p\nif (context.payload.flag) p = { ok: false }\nelse p = o\n"
    "p.ok = true\nif (!o.ok) core.setFailed('no')",
    # What may throw.
    "let ok = false\ntry { null.map(x => x) } catch { ok = true }\nif (!ok) core.setFailed('no')",
    "let ok = false\ntry { [].set() } catch { ok = true }\nif (!ok) core.setFailed('no')",
    "let ok = false\ntry { context.payload.obj.a } catch { ok = true }\nif (!ok) core.setFailed('no')",
    "let ok = false\ntry { context.payload.obj['a'] } catch { ok = true }\nif (!ok) core.setFailed('no')",
    "let ok = false\ntry { 'a' in 'b' } catch { ok = true }\nif (!ok) core.setFailed('no')",
    # A field of an answer or of context that isn't modelled isn't undefined.
    *(
        "let r\ntry { r = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, "
        f"username: context.actor }}) }} catch {{ return }}\nif ({test}) core.setFailed('no')"
        for test in ("r.status !== 200", "!r.data.user.id", "r.data.user.type !== 'User'", "!r.headers")
    ),
    "if (!context.runId || !context.payload.comment.id) core.setFailed('no')",
    "if (core.ExitCode.Success) core.setFailed('no')",
    # process.exitCode set where it isn't known when.
    *(
        f"core.setFailed('no')\n{call}"
        for call in (
            "process.on('exit', () => { process.exitCode = 0 })",
            ";[1].reduce((a, b) => { process.exitCode = 0 }, 0)",
            ";[2, 1].sort(() => { process.exitCode = 0; return 0 })",
            "'abc'.replace(/b/, () => { process.exitCode = 0; return '' })",
            "await new Promise(ok => { process.exitCode = 0; ok() })",
            "Object.assign(process, { exitCode: 0 })",
            "delete process.exitCode",
        )
    ),
    # Naming what's called throws before the arguments run.
    "let bad = false\ntry { nowhere(bad = true) } catch {}\nif (bad) core.setFailed('no')",
    "let bad = false\nconst o = {}\ntry { o.a.b(bad = true) } catch {}\nif (bad) core.setFailed('no')",
    "let bad = false\nconst o = {}\ntry { o.a.push(bad = true) } catch {}\nif (bad) core.setFailed('no')",
    "let bad = false\ntry { new Nowhere(bad = true) } catch {}\nif (bad) core.setFailed('no')",
    "let ok = false\nlet u\ntry { u.then(() => 1) } catch { ok = true }\nif (!ok) core.setFailed('no')",
    # A promise that never settles: Node ends, and the step passes.
    "await new Promise(() => {})\ncore.setFailed('no')",
    "await new Promise(ok => { if (context.payload.flag) return; ok() })\ncore.setFailed('no')",
    "const wait = async () => { await new Promise(() => {}) }\nconst p = wait()\nawait p\n"
    "core.setFailed('no')",
    "await core.group('g', async () => { await new Promise(() => {}) })\ncore.setFailed('no')",
    "let ok = false\nconst o = {}\no.o = o\ntry { JSON.stringify(o) } catch { ok = true }\n"
    "if (!ok) core.setFailed('no')",
    "const o = { ok: false }\n;[o].flatMap(x => { x.ok = true })\nif (!o.ok) core.setFailed('no')",
    "const l = [{ ok: false }]\nl.flatMap(x => { x.ok = true })\nif (!l[0].ok) core.setFailed('no')",
    "const l = [new Promise(() => {}), 1]\nawait Promise.all(l)\ncore.setFailed('no')",
    # A chain with ?. ends as a whole, its arguments don't run.
    "const a = null\nif (a?.b.c === undefined) core.setOutput('x', '1')",
    "let n = 0\nconst a = null\na?.b(n++)\ncore.setOutput('n', n)",
    # core under another name.
    "const { setOutput } = core\nsetOutput('a', '1')",
    "const c = core\nc.setOutput('a', '1')",
    # A list that changes while it's gone through; an object finally changes.
    "const l = [1, 2]\nlet n = 0\nfor (const x of l) { if (x === 1) l.push(3); n++ }\ncore.setOutput('n', n)",
    "const m = new Map([['a', 1]])\nfor (const [k] of m) if (m.size < 3) m.set(k + 'b', 1)\n"
    "core.setOutput('n', m.size)",
    "const o = { a: 1 }\nconst f = () => { try { return o } finally { o.a = 2 } }\n"
    "core.setOutput('a', f().a)",
    # Values.
    "core.setOutput('a', '1' == 1)",
    "core.setOutput('a', 'abc'[0] + 'abcabc'.includes('a', 4))",
    "core.setOutput('a', JSON.stringify({ a: 'é', b: [undefined, NaN] }))",
    "core.setOutput('a', JSON.stringify({ a: 1 }, null, 1))",
    "const o = { 2: 'b', 1: 'a' }\ncore.setOutput('a', o[1])\ncore.setOutput('b', Object.keys(o))",
    "core.setOutput('a', 1e21)\ncore.setOutput('b', '😀'.length)",
    "const f = (x) => x\nif (!f.length) core.setFailed('no')",
    "if (![].push) core.setFailed('no')",
    "let x = 1\nconst c = 1\nc ||= (x = 2)\ncore.setOutput('x', x)",
    "let f = { a: 1 }\nlet ok = false\ntry { f.a += (f = undefined); ok = true } catch {}\n"
    "if (!ok) core.setFailed('no')",
    "let s = 'a'\ns.x = 1\ncore.setOutput('s', s)",
    "core.setOutput('result', 'y')",
    # for await: what the list holds is awaited, and may reject.
    "let n = 0\nfor await (const x of [1, 2]) n += x\ncore.setOutput('n', n)",
    "let ok = true\nfor await (const x of context.payload.list) ok = false\nif (!ok) core.setFailed('no')",
    "let ok = false\nconst f = async () => { for await (const x of [1]) {} ok = true }\nf()\n"
    "if (ok) core.setFailed('no')",
    "let ok = false\ntry { for await (const x of null) {} } catch { ok = true }\n"
    "if (!ok) core.setFailed('no')",
    # switch: where it starts, falls through and ends.
    "let n = 0\nswitch (1) { case 1: n += 1; case 2: n += 10; break; case 3: n += 100 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nswitch (3) { default: n += 1; case 1: n += 10; break; case 2: n += 100 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nswitch (2) { default: n += 1; case 1: n += 10; break; case 2: n += 100 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nswitch (4) { case 1: n += 1 }\ncore.setOutput('n', n)",
    "let n = 0\nswitch ('1') { case 1: n += 1; break; case '1': n += 10 }\ncore.setOutput('n', n)",
    "let n = 0\nswitch (NaN) { case NaN: n += 1; break; default: n += 10 }\ncore.setOutput('n', n)",
    "let n = 0\nconst k = context.payload.key\n"
    "switch (k) { case 'a': n += 1; case 'b': n += 10; break; default: n += 100 }\ncore.setOutput('n', n)",
    "let n = 0\nswitch (1) { case (n++, 0): case (n++, 1): case (n++, 1): }\ncore.setOutput('n', n)",
    "let n = 0\nswitch (n) { case (n = 5): n = 7; break; case 0: n = 9 }\ncore.setOutput('n', n)",
    "let n = 0\nconst o = {}\nswitch (o) { case (o.x = 1, {}): n = 1; break; case o: n = 2 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nfor (const x of [1, 2, 3]) switch (x) { case 1: continue; case 2: break; default: n += x }\n"
    "core.setOutput('n', n)",
    "let n = 0\nfor (const x of [1, 2, 3]) { switch (x) { case 2: continue } n += x }\n"
    "core.setOutput('n', n)",
    "let n = 0\nlet x = 1\nswitch (x) { case 1: let x = 5; n = x }\nn += x\ncore.setOutput('n', n)",
    "let n = 0\nlet x = 1\ntry { switch (2) { case 1: let x; break; case 2: n = x } } catch { n = 9 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nlet x = 1\ntry { switch (1) { case x: let x = 1; n = 1 } } catch { n = 9 }\n"
    "core.setOutput('n', n)",
    "let n = 0\nlet x = 1\nswitch (x) { case 1: { let x = 2; n = x } }\ncore.setOutput('n', n)",
    "let n = 0\ntry { switch (null.a) { default: n = 1 } } catch { n = 9 }\ncore.setOutput('n', n)",
    "let n = 0\nswitch (1) { case 1: var v = 3 }\nn = v\ncore.setOutput('n', n)",
    "let n = 0\nswitch (0) { case 1: var v = 3 }\nn = String(v)\ncore.setOutput('n', n)",
    "let n = 0\nconst fs = []\nswitch (1) { case 1: let y = 1; fs.push(() => y); y = 2 }\nn = fs[0]()\n"
    "core.setOutput('n', n)",
    "let n = 0\nswitch (1) { case 1: try { break } finally { n = 4 } case 2: n = 5 }\ncore.setOutput('n', n)",
    "let n = 0\nswitch ('a') { case /a/.test('a') ? 'a' : 'b': n = 1 }\ncore.setOutput('n', n)",
]


@needs_node
def test_scripts_that_could_come_out_wrong():
    for script, outcomes in zip(SCRIPTS, differential.run_in_node(SCRIPTS), strict=True):
        assert outcomes is not None, script
        result = run(script, {}, "NONE")
        assert result is not None, script
        assert differential.difference(result, outcomes) is None, script


@pytest.mark.parametrize(
    "script",
    [
        # process.exit where its end isn't followed: the script is given up on, not said to fail.
        "core.setFailed('no')\nconst quit = () => process.exit(0)\nquit()",
        "core.setFailed('no')\nconst p = process\np.exit(0)",
        "core.setFailed('no')\nconst { exit } = process\nexit(0)",
        "const c = core\nc.setFailed = () => {}\ncore.setFailed('no')",
        "core.setOutput('a', 010)",
        "for await (const x of [Promise.resolve(1)]) core.setOutput('a', x)",
        "const lib = require('lib')\nconst p = lib.run()\nlet ok = false\n"
        "try { for await (const x of [p]) {} } catch { ok = true }\nif (!ok) core.setFailed('no')",
        "'use strict'\nlet ok = false\ntry { zz = 1 } catch { ok = true }\nif (!ok) core.setFailed('no')",
    ],
)
def test_given_up_on(script):
    assert run(script, {}, "NONE") is None


@pytest.mark.parametrize(
    "script",
    [
        # Still exact: the last statement of the script has nothing after it, and an async function
        # that reads only what stays as it is may run at any time.
        "async function main() { await 0; core.setFailed('no') }\nmain()",
        "async function main() { await 0; throw 1 }\nmain().catch(e => core.setFailed(String(e)))",
        "let no\nno = true\nasync function main() { await 0; if (no) core.setFailed('no') }\nmain()",
        "main().catch(core.setFailed)\nasync function main() { await 0; throw 1 }",
        "const check = async (l) => { await 0; return l === 'admin' }\nconst p = check('read')\n"
        "core.info('x')\nif (!(await p)) core.setFailed('no')",
        "const check = async (l) => { await 0; return l === 'admin' }\n"
        "const [a, b] = await Promise.all([check('read'), check('none')])\n"
        "if (!a && !b) core.setFailed('no')",
        "switch (1) { case true: break; case '1': break; default: core.setFailed('no') }",
        "let s = 'a'\ns += 'b'\nif (s === 'ab') core.setFailed('no')",
        "let x\nx ??= 5\nx &&= 7\nif (x === 7) core.setFailed('no')",
        "if (typeof 'a' === 'string') core.setFailed('no')",
        "const make = () => ({ ok: false })\nconst o = make()\no.ok ||= false\n"
        "if (!o.ok) core.setFailed('no')",
        "const sleep = ms => new Promise(ok => setTimeout(ok, ms))\nawait sleep(5)\ncore.setFailed('no')",
        "await new Promise((ok, no) => { if (context.payload.flag) ok(); else no(1) })\ncore.setFailed('no')",
        "await new Promise(ok => setTimeout(() => { core.info('x'); ok() }, 5))\ncore.setFailed('no')",
        "if (core.ExitCode.Failure) core.setFailed('no')",
        "function f() { return { ok: true } }\nf().ok = false\ncore.setFailed('no')",
    ],
)
def test_still_known(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True
