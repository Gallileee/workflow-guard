"""jscript.py: does an actions/github-script step fail for a commenter who can't write?"""

import time

import pytest

from workflow_guard import jscript
from workflow_guard.conditions import STRANGER, UNKNOWN, UNTRUSTED_ASSOCIATIONS
from workflow_guard.expressions import find_expressions
from workflow_guard.jscript import paste, run

API = (
    "const { data } = await github.rest.repos.getCollaboratorPermissionLevel({\n"
    "  owner: context.repo.owner,\n"
    "  repo: context.repo.repo,\n"
    "  username: context.actor,\n"
    "});\n"
)


def result(script: str, encoding: str = "json", **values: object):
    results = {
        repr(run(script, {int(k[1:]): v for k, v in values.items()}, a, encoding))
        for a in UNTRUSTED_ASSOCIATIONS
    }
    assert len(results) == 1 or "author_association" in script
    return run(script, {int(k[1:]): v for k, v in values.items()}, "NONE", encoding)


@pytest.mark.parametrize(
    "script",
    [
        API + "if (!['admin', 'write'].includes(data.permission)) { core.setFailed('no') }",
        API + "if (data.permission !== 'admin' && data.permission !== 'write') throw new Error(`no`);",
        API + "if (data.role_name === 'read') core.setFailed('read only')\n"
        "else if (data.permission === 'none') throw 1",
        API + "if (!data.user.permissions.push) { core.setFailed('x'); return }",
        API
        + "const ok = ['ADMIN', 'WRITE'].includes(data.permission.toUpperCase())\nif (!ok) process.exit(1)",
        # The answer under another name.
        "const r = await github.rest.repos.getCollaboratorPermissionLevel({...context.repo,"
        " username: context.payload.comment.user.login});\n"
        "const { data: { permission: level } } = r\n"
        "if (level != 'admin') core.setFailed(`${level}`)",
        # The 404 a non-collaborator gets is caught, and then the no is acted on.
        "let allowed = false\ntry {\n" + API + "  allowed = data.user.permissions.triage\n} catch (e) {\n"
        "  core.warning(e.message)\n}\nif (!allowed) core.setFailed('no')",
        "let ok\ntry {\n" + API + "  ok = data.permission === 'admin'\n} catch {\n  ok = false\n} finally {\n"
        "  core.info('done')\n}\nif (!ok) { throw new Error('nope') }",
        "const user = context.payload.sender.login\nconst extra = ['octocat']\n"
        "let can = false\ntry {\n" + API + "  can = data.user.permissions.triage\n} catch (e) {}\n"
        "if (can || extra.includes(user)) { core.info('ok') } else { core.setFailed('no') }",
    ],
)
def test_scripts_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    ("script", "outputs"),
    [
        (API + "return ['admin', 'write'].includes(data.permission)", [{"result": "false"}]),
        (
            API + "core.setOutput('allowed', data.permission === 'admin' ? 'yes' : 'no')",
            [{"allowed": "no", "result": ""}],
        ),
        (
            API + "core.setOutput('level', data.permission)",
            [{"level": "none", "result": ""}, {"level": "read", "result": ""}],
        ),
        (API + "return data.permission", [{"result": '"none"'}, {"result": '"read"'}]),
        (API + "return { ok: false, who: 'x' }", [{"result": '{"ok":false,"who":"x"}'}]),
        # An early return when the comment isn't the command: a path that succeeds.
        (
            "if (!context.payload.comment.body.startsWith('/go')) return;\n"
            + API
            + "if (data.permission !== 'admin')"
            " throw new Error('no')",
            [{"result": ""}],
        ),  # fmt: skip
        # A caught 404 that only reports.
        (
            "try {\n"
            + API
            + "  core.setOutput('ok', String(data.permission === 'write'))\n} catch (error) {\n"
            "  core.setOutput('ok', 'false')\n}",
            [{"ok": "false", "result": ""}],
        ),  # fmt: skip
    ],
)
def test_scripts_that_report(script, outputs):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (False, True)
    assert r.outputs == outputs


def test_result_encoding_string():
    r = result(API + "return data.permission === 'admin'", encoding="string")
    assert r.outputs == [{"result": "false"}]
    r = result(API + "return data.permission", encoding="string")
    assert r.outputs == [{"result": "none"}, {"result": "read"}]


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        (
            "const a = context.payload.comment.author_association\n"
            "if (a !== 'OWNER' && a !== 'MEMBER') core.setFailed('x')",
            True,
        ),
        ("if (context.payload.comment.author_association === 'NONE') core.setFailed('x')", False),
        ("if (context.actor !== 'octocat') { throw new Error('only octocat') }", True),
        ("if (context.actor === 'spam-bot') { throw new Error('no bots') }", False),
        ("if (context.eventName === 'issue_comment') core.setFailed('comments are off')", True),
        # A template with the login alone is the login; with text around it, unknown text.
        ("const who = `${context.actor}`\nif (who !== 'a') core.setFailed('x')", True),
        ("const who = `@${context.actor}`\nif (who !== '@a') core.setFailed('x')", False),
        (
            "const ok = ['OWNER', 'MEMBER'].includes(context.payload.comment.author_association)\n"
            "if (!ok) core.setFailed('x')",
            True,
        ),
        ("const user = context.actor.toLowerCase()\nif (user !== 'octocat') core.setFailed('x')", True),
        ("const o = context.payload.comment ?? {}\nif (o.author_association !== 'OWNER') throw 'x'", True),
        ("const login = context.payload.comment?.user?.login\nif (login !== 'a') throw 'x'", True),
    ],
)
def test_checks_without_the_api(script, fails):
    r = run(script, {}, "CONTRIBUTOR")
    assert r is not None and r.fails is fails and r.asked is False


def test_another_users_permission_is_not_followed():
    script = (
        API.replace("context.actor", "'octocat'") + "if (data.permission !== 'admin') core.setFailed('x')"
    )
    r = result(script)
    assert r is not None and r.asked is False and r.fails is False


@pytest.mark.parametrize(
    "script",
    [
        "for (const k in {a: 1}) {}",
        "for await (let i = 0; i < 1; i++) {}",
        "do { core.info(1) } while (false)",
        "o[f()]++",
        "[a, b] = [1, 2]",
        "const { [k]: v } = {}",
        "function f() { return f() }\nf()",
        "function f() { process.exit(1) }\nf()",
        "break",
        "outer: for (const x of [1]) { break outer }",
        "switch (context.actor) { case 1: function f() {} }",
        "switch (1) { default: default: }",
        "switch (1) { core.info(1) }",
        "switch (1) { case 1: core.info(1)",
        "class A {}",
        "function f(a = core.setFailed('x')) {}\nf()",
        "const { b = lookup() } = {}",
        "const { 'a' } = {}",
        "const { ...[a] } = {}",
        "core.setOutput(context.actor, 'x')",
        "const x = cond ? process.exit(1) : 0",
        "let s = 'unclosed",
        "const t = `${unclosed`",
        "/* unclosed",
        "x = /unclosed",
        "const s = '\\u{zz}'",
    ],
)
def test_scripts_it_doesnt_follow(script):
    assert run(script, {}, "NONE") is None


def pasted(script: str) -> str:
    return paste(script, [(e.start, e.end) for e in find_expressions(script)])


def test_pasted_expressions():
    script = pasted(
        "const a = '${{ github.event.comment.author_association }}'\n"
        "if (a !== 'OWNER') core.setFailed(`${{ github.actor }}`)"
    )
    assert run(script, {0: "NONE", 1: STRANGER}, "NONE").fails is True
    assert run(script, {0: UNKNOWN, 1: STRANGER}, "NONE").fails is False
    bare = pasted("const n = ${{ github.event.issue.number }}\nif (n) core.setFailed('x')")
    assert run(bare, {0: "7"}, "NONE").fails is True
    mixed = pasted("const t = 'by ${{ github.actor }}'\nif (t !== 'by x') core.setFailed('x')")
    assert run(mixed, {0: STRANGER}, "NONE").fails is False
    template = pasted("const t = `${{ github.actor }}`\nif (t !== 'x') core.setFailed('x')")
    assert run(template, {0: STRANGER}, "NONE").fails is True


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # Values and operators.
        ("if (1 + 1 !== 2) core.setFailed('x')", False),
        ("if ('a' + 1 === 'a1') core.setFailed('x')", True),
        ("if (null == undefined) core.setFailed('x')", True),
        ("if (null === undefined) core.setFailed('x')", False),
        ("if ([1, 2].length === 2 && 'ab'.length === 2) core.setFailed('x')", True),
        ("if (['a', 'b'].indexOf('b') === 1) core.setFailed('x')", True),
        (
            "if ('abc'.startsWith('a') && 'abc'.endsWith('c') && ' a '.trim() === 'a') core.setFailed('x')",
            True,
        ),
        ("if (JSON.stringify({a: [1, true, null]}) === '{\"a\":[1,true,null]}') core.setFailed('x')", True),
        ("if (Boolean('') || String(false) !== 'false') core.setFailed('x')", False),
        ("let x = 1\nx = 2\nif (x === 2) core.setFailed('x')", True),
        ("let x = 1\nx += 1\nif (x === 1) core.setFailed('x')", False),
        ("const o = {a: 1}\no.a = 2\nif (o.a === 1) core.setFailed('x')", False),
        ("if (typeof x === 'string') core.setFailed('x')", False),
        ("if (void 0 === undefined && -(1) === -1 && !0) core.setFailed('x')", True),
        ("const a = null\nconst b = a.c\ncore.setFailed('x')", True),  # throws
        ("const a = null\nconst b = a?.c\nif (b === undefined) core.setFailed('x')", True),
        ("if (null ?? 'd') core.setFailed('x')", True),
        ("if ([...context.labels].length) core.setFailed('x')", False),
        ("const {a, b: {c}} = {a: 1, b: {c: 2}}\nif (a + c === 3) core.setFailed('x')", True),
        ("// a comment\n/* another */ if (1) core.setFailed('x');;", True),
        ("if (/x/.test('x')) core.setFailed('x')", False),  # a regex: unknown
        ("if (0x10 === 16 && 1_000 === 1000 && .5 === 0.5) core.setFailed('x')", True),
        ("const a = 1, b = 2\nif (a < b) core.setFailed('x')", True),  # two numbers compare
        ("if (1 < '2') core.setFailed('x')", False),  # a number and a string: not followed
        ("if ('a' in {a: 1} || ('x', 0)) core.setFailed('x')", False),
        ("new Error('x')\ncore.setFailed('x')", True),
        ("if (`a${1}b` === 'a1b') core.setFailed('x')", True),
        ("return\ncore.setFailed('x')", False),
        ("process.exit(0)", False),
        ("await process.exit(2)", True),
        ("process.exit(code)", False),
    ],
)
def test_expressions(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # The 404 (or any other call's error) goes to catch, which may let the script pass.
        (
            "let ok = false\ntry {\n"
            + API
            + "  ok = data.permission === 'admin'\n} catch (e) {\n  ok = true\n}\n"
            "if (!ok) core.setFailed('x')",
            False,
        ),  # fmt: skip
        (
            "let ok = false\ntry {\n  await github.rest.issues.get({})\n} catch (e) {\n  ok = true\n}\n"
            "if (!ok) core.setFailed('x')",
            False,
        ),  # fmt: skip
        (
            "let ok = false\ntry {\n  const b = null.c\n} catch (e) {\n  ok = true\n}\n"
            "if (!ok) core.setFailed('x')",
            False,
        ),
        # finally runs either way.
        ("let x\ntry {\n  x = 1\n} finally {\n  core.setFailed('x')\n}", True),
        # A login is never empty.
        ("if (context.actor) core.setFailed('x')", True),
        # A list with an unknown element may hold anything.
        ("if (![context.payload.comment.body].includes('/go')) core.setFailed('x')", False),
        # || and ? : on an unknown value go both ways.
        ("const v = context.payload.comment.body || 'none'\nif (v === 'none') core.setFailed('x')", False),
        ("const v = context.payload.comment.body ? 'a' : 'b'\nif (v === 'a') core.setFailed('x')", False),
        # After ...context.repo the other keys are unknown.
        ("const o = {...context.repo, a: 1}\nif (o.b === undefined && o.a === 1) core.setFailed('x')", False),
    ],
)
def test_paths(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_set_output_writes_json_for_anything_but_text():
    r = result(API + "core.setOutput('ok', data.permission === 'admin')\ncore.setOutput('n', null)")
    assert r.outputs == [{"ok": "false", "n": "", "result": ""}]


# --- functions, callbacks, loops ------------------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        API + "if (!['admin', 'write'].some(p => p === data.permission)) core.setFailed('x')",
        API + "if (!['admin', 'write'].some((p) => { return p === data.permission })) throw new Error('x')",
        API + "if (['none', 'read'].find(p => p === data.permission)) core.setFailed('x')",
        API + "if (!['admin'].every(p => p === data.permission)) core.setFailed('x')",
        API + "if (['admin'].filter(p => p === data.permission).length === 0) core.setFailed('x')",
        API + "if (!['ADMIN'].map(p => p.toLowerCase()).includes(data.permission)) core.setFailed('x')",
        API + "if (['admin', 'write'].findIndex(p => p === data.permission) === -1) core.setFailed('x')",
        # A function declared after it's called (hoisted), async, with a default.
        "if (!(await allowed(context.actor))) core.setFailed('no')\n"
        "async function allowed(user, levels = ['admin', 'write']) {\n"
        "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel(\n"
        "    {...context.repo, username: user})\n"
        "  return levels.includes(data.permission)\n}",
        # An arrow in a const, an IIFE.
        "const check = async (user) => {\n"
        "  try {\n"
        "    const r = await github.rest.repos.getCollaboratorPermissionLevel(\n"
        "      {...context.repo, username: user})\n"
        "    return r.data.permission === 'admin'\n"
        "  } catch (e) { return false }\n}\n"
        "if (!(await check(context.actor))) core.setFailed('no')",
        "(() => { core.setFailed('always') })()",
        # A loop over the allowed levels.
        API + "let ok = false\nfor (const level of ['admin', 'write']) {\n"
        "  if (data.permission === level) { ok = true; break }\n}\n"
        "if (!ok) core.setFailed('x')",
        # A Map cache in front of the API.
        "const cache = new Map()\nasync function can(user) {\n"
        "  if (cache.has(user)) return cache.get(user)\n"
        "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel(\n"
        "    {...context.repo, username: user})\n"
        "  const ok = ['admin', 'write'].includes(data.permission)\n  cache.set(user, ok)\n  return ok\n}\n"
        "if (!(await can(context.actor))) core.setFailed('x')\n"
        "if (!(await can(context.payload.comment.user.login))) core.setFailed('y')",
        API + "if (!new Set(['admin', 'write']).has(data.permission)) core.setFailed('x')",
    ],
)
def test_functions_and_callbacks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A function's parameters and declarations are its own.
        (
            "const ok = false\nfunction f(ok) { const x = 1; return ok }\nf(true)\n"
            "if (!ok) core.setFailed('x')",
            True,
        ),
        ("let n = 'a'\nfunction f() { n = 'b' }\nf()\nif (n === 'b') core.setFailed('x')", True),
        ("let n = 'a'\nfunction f() { let n = 'b' }\nf()\nif (n === 'b') core.setFailed('x')", False),
        ("const f = x => x\nif (f('a') === 'a') core.setFailed('x')", True),
        ("function f(a = 'd') { return a }\nif (f() === 'd' && f('e') === 'e') core.setFailed('x')", True),
        # A throw inside a function goes to the caller's catch.
        (
            "function f() { throw new Error('x') }\nlet ok = false\ntry { f() } catch (e) { ok = true }\n"
            "if (ok) core.setFailed('x')",
            True,
        ),  # fmt: skip
        # Callbacks on an unknown list: an unknown result.
        ("if (context.payload.issue.labels.some(l => l.name === 'ok')) core.setFailed('x')", False),
        ("if (!context.payload.issue.labels.some(l => l.name === 'ok')) core.setFailed('x')", False),
        # ... and a side effect may happen or not.
        ("context.payload.issue.labels.forEach(l => core.setFailed('x'))", False),
        ("[1, 2].forEach(n => core.setFailed('x'))", True),
        ("[].forEach(n => core.setFailed('x'))", False),
        # A callback that isn't a function.
        ("if ([1].some(cb)) core.setFailed('x')", False),
        # for...of over an unknown list runs any number of times.
        (
            "let n = 0\nfor (const x of context.payload.issue.labels) { n = 1 }\n"
            "if (n === 1) core.setFailed('x')",
            False,
        ),
        ("for (const x of context.payload.issue.labels) { core.setFailed('x') }", False),
        ("for (const x of [1, 2]) { continue\ncore.setFailed('x') }", False),
        ("for (const x of ['a', 'b']) { if (x === 'b') core.setFailed('x') }", True),
        # Maps and Sets.
        ("const m = new Map([['a', 1]])\nif (m.get('a') === 1 && !m.has('b')) core.setFailed('x')", True),
        ("const s = new Set()\ns.add('a')\nif (s.has('a')) core.setFailed('x')", True),
        (
            "const m = new Map()\nm.set('a', 1)\nm.set('a', 2)\nif (m.get('a') === 2) core.setFailed('x')",
            True,
        ),
        ("const m = new Map()\nif (m.get('a') === undefined) core.setFailed('x')", True),
        # A stranger's login as a key may be another stranger's.
        (
            "const m = new Map([[context.actor, 1]])\n"
            "if (m.has(context.payload.sender.login)) core.setFailed('x')",
            False,
        ),
        # Escapes.
        ("if ('\\u0041\\x42\\u{43}' === 'ABC') core.setFailed('x')", True),
    ],
)
def test_functions_callbacks_loops(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A function's own new names don't reach the caller.
        ("function f() { const leaked = true }\nf()\nif (leaked) core.setFailed('x')", False),
        # A callback on an unknown list may run (and change things) or not.
        (
            "let ok = false\ncontext.payload.issue.labels.forEach(l => { ok = true })\n"
            "if (!ok) core.setFailed('x')",
            False,
        ),
        # An element with an unknown test makes .some and .filter unknown.
        ("if (!['a', context.payload.comment.body].some(x => x === 'go')) core.setFailed('x')", False),
        (
            "if ([context.payload.comment.body].filter(x => x === 'go').length === 0) core.setFailed('x')",
            False,
        ),
        # break ends a loop over a known list.
        ("for (const x of ['a', 'b']) {\n  if (x === 'a') break\n  core.setFailed('x')\n}", False),
    ],
)
def test_more_functions_and_loops(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


PERMISSION = "github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })"
THREW = "let threw = false\ntry { %s } catch { threw = true }\nif (!threw) core.setFailed('x')"
HIT = "let hit = false\nawait %s.catch(() => { hit = true })\n"


@pytest.mark.parametrize(
    "script",
    [
        # Two calls at once, the answers taken apart by position.
        "const [perm, issue] = await Promise.all([\n  " + PERMISSION + ",\n"
        "  github.rest.issues.get({ ...context.repo, issue_number: 1 }),\n])\n"
        "if (!['admin', 'write'].includes(perm.data.permission)) core.setFailed('no')",
        # An array pattern in a callback's parameters, over Object.entries.
        "const levels = { admin: true, maintain: true, write: true, read: false }\n"
        "const { data } = await " + PERMISSION + "\n"
        "const ok = Object.entries(levels).some(([level, yes]) => yes && level === data.permission)\n"
        "if (!ok) core.setFailed('no')",
        # for...of over a Map's entries.
        "const { data } = await " + PERMISSION + "\nlet ok = false\n"
        "for (const [level, yes] of new Map([['admin', true], ['write', true]])) {\n"
        "  if (yes && data.permission === level) ok = true\n}\nif (!ok) core.setFailed('no')",
        # A default in a nested object pattern.
        "const { data: { permission = 'none' } = {} } = await " + PERMISSION + "\n"
        "if (permission !== 'admin') core.setFailed(permission)",
        # A function that takes its options apart.
        "async function level({ username, fallback = 'none' }) {\n"
        "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel(\n"
        "    { ...context.repo, username },\n  )\n"
        "  return data.permission ?? fallback\n}\n"
        "if ((await level({ username: context.actor })) !== 'admin') core.setFailed('no')",
    ],
)
def test_patterns_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # Positions, holes, defaults and the rest.
        ("const [a, , b = 3, ...r] = [1, 2]\nif (a === 1 && b === 3 && !r.length) core.setFailed('x')", True),
        ("const [, second] = ['a', 'b']\nif (second === 'b') core.setFailed('x')", True),
        ("const [x, ...r] = [1, 2, 3]\nif (r.length === 2 && r[1] === 3) core.setFailed('x')", True),
        ("const [[x], { y }] = [[1], { y: 2 }]\nif (x === 1 && y === 2) core.setFailed('x')", True),
        ("const [c] = 'ab'\nif (c === 'a') core.setFailed('x')", True),
        ("const [a = 5] = [null]\nif (a === null) core.setFailed('x')", True),
        # Taken from something unknown: unknown, whatever the default.
        ("const [a] = context.payload.comment.body.split(' ')\nif (a === '/go') core.setFailed('x')", False),
        ("const { a = 5 } = context.payload.issue\nif (a === 5) core.setFailed('x')", False),
        ("const [a = 5] = context.payload.issue.labels\nif (a === 5) core.setFailed('x')", False),
        # Object patterns: defaults, quoted keys and the rest.
        ("const { a = 5 } = {}\nif (a === 5) core.setFailed('x')", True),
        ("const { 'a-b': c } = { 'a-b': 1 }\nif (c === 1) core.setFailed('x')", True),
        (
            "const { a, ...others } = { a: 1, b: 2 }\n"
            "if (Object.keys(others).length === 1 && others.b === 2) core.setFailed('x')",
            True,
        ),
        # JavaScript throws for these.
        ("try { const [a] = null } catch { core.setFailed('x') }", True),
        ("try { const {} = null } catch { core.setFailed('x') }", True),
        ("try { const [a] = { a: 1 } } catch { core.setFailed('x') }", True),
        ("try { for (const x of null) {} } catch { core.setFailed('x') }", True),
        ("try { for (const [a] of [1]) {} } catch { core.setFailed('x') }", True),
        ("function f({ a }) { return a }\ntry { f() } catch { core.setFailed('x') }", True),
        ("try { Object.keys(null) } catch { core.setFailed('x') }", True),
        # ... and only there: a path that doesn't throw doesn't fail.
        (THREW % "for (const [a] of [1]) {}", False),
        (THREW % "const [a] = null", False),
        (THREW % "Object.keys(null)", False),
        # Parameters: patterns, defaults and the rest.
        ("function count(...xs) { return xs.length }\nif (count(1, 2) === 2) core.setFailed('x')", True),
        ("const f = (a, ...r) => r[0]\nif (f(1, 2) === 2) core.setFailed('x')", True),
        ("const f = ([a, b] = [1, 2]) => b\nif (f() === 2) core.setFailed('x')", True),
        # A rest parameter is the function's own name.
        ("let r = 1\nfunction f(...r) { r = 2 }\nf()\nif (r === 1) core.setFailed('x')", True),
        ("const f = ({ a } = {}) => a\nif (f() === undefined) core.setFailed('x')", True),
        # Sets and Maps are iterable; callbacks get the list as their third argument.
        ("for (const x of new Set(['a'])) { if (x === 'a') core.setFailed('x') }", True),
        ("for (const [k, v] of new Map([['a', 1]])) { if (k === 'a' && v === 1) core.setFailed('x') }", True),
        ("if (![1, 2].every((x, i, all) => all.length === 2)) core.setFailed('x')", False),
        # Object.values and a for...of pattern on objects.
        ("for (const { n } of [{ n: 1 }]) { if (n === 1) core.setFailed('x') }", True),
        ("if (Object.values({ a: 1 })[0] === 1) core.setFailed('x')", True),
        ("const [[k, v]] = Object.entries({ a: 1 })\nif (k === 'a' && v === 1) core.setFailed('x')", True),
        ("if (Object.keys(context.repo).length === 2) core.setFailed('x')", False),
        # A for...of pattern's names stay in the function.
        ("function f() { for (const [x] of [[1]]) {} }\nf()\nif (x === 1) core.setFailed('x')", False),
    ],
)
def test_array_and_object_patterns(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_a_call_in_promise_all_may_throw():
    # Without the 404 path the step would fail on every path.
    script = (
        "let threw = false\ntry {\n  const [p] = await Promise.all([" + PERMISSION + "])\n"
        "  core.info(p.data.permission)\n} catch {\n  threw = true\n}\nif (!threw) core.setFailed('x')"
    )
    r = result(script)
    assert r is not None and r.asked is True and r.fails is False


@pytest.mark.parametrize(
    "script",
    [
        # The 404 becomes null and the no is acted on either way.
        f"const res = await {PERMISSION}.catch(() => null)\n"
        "if (!res || res.data.permission !== 'admin') core.setFailed('no')",
        f"const level = await {PERMISSION}.then(r => r.data.permission, () => 'none')\n"
        "if (level !== 'write') throw new Error('no')",
        f"const level = await {PERMISSION}.then(r => r.data.permission).catch(e => 'none')\n"
        "if (!['admin', 'write'].includes(level)) core.setFailed('no')",
        f"const [p] = await Promise.allSettled([{PERMISSION}])\n"
        "if (p.status !== 'fulfilled' || p.value.data.permission !== 'admin') core.setFailed('no')",
        f"const r = await {PERMISSION}.finally(() => core.info('asked'))\n"
        "if (r.data.permission !== 'admin') core.setFailed('no')",
        f"async function level() {{ const {{ data }} = await {PERMISSION}; return data.permission }}\n"
        "const lvl = await level().catch(() => 'none')\nif (lvl !== 'admin') core.setFailed('no')",
        f"const ok = await (async () => {{ await {PERMISSION}; return false }})().catch(() => false)\n"
        "if (!ok) core.setFailed('no')",
    ],
)
def test_promise_handlers_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A rejection that is handled doesn't throw ...
        ("await Promise.reject(new Error('x')).catch(() => 1)", False),
        ("await github.rest.issues.get({}).catch(() => {})", False),
        ("await github.rest.issues.get({}).then(null, () => {})", False),
        ("await Promise.allSettled([github.rest.issues.get({}), Promise.reject(1)])", False),
        # ... one that isn't does (awaited, or left as an unhandled rejection).
        ("await Promise.reject(1)", True),
        ("Promise.reject(1).then(() => 2)", True),
        ("await Promise.reject(1).finally(() => {})", True),
        ("await Promise.reject(1).catch(e => { throw e })", True),
        ("await Promise.resolve(1).then(() => { throw new Error('x') })", True),
        ("await Promise.resolve(1).finally(() => { throw new Error('x') })", True),
        ("await Promise.reject(1).then(() => 1, 'not a function')", True),
        # ... and only there (a path that vanished would fail these too).
        (THREW % "await Promise.resolve(1).finally(() => { throw 1 })", False),
        (THREW % "await Promise.reject(1).finally(() => {})", False),
        (THREW % "await Promise.resolve(1).finally(handle)", False),
        (THREW % "await Promise.allSettled([undefined.x])", False),
        ("let list = []\n" + THREW % "await Promise.allSettled(list)", True),
        # A handler's throw rejects the next promise, which can be handled again.
        (THREW % "await Promise.resolve(1).then(() => { throw 1 }).catch(() => 2)", True),
        # A throw before there is a promise isn't a rejection.
        ("await github.rest.issues.get(undefined.x).catch(() => 1)", True),
        ("function f() { throw new Error('x') }\nawait f().catch(() => 1)", True),
        ("await Object.keys(null).catch(() => 1)", True),
        # An async function rejects instead.
        ("async function f() { throw new Error('x') }\nawait f().catch(() => 1)", False),
        ("const f = async () => { throw 1 }\nawait f().catch(() => 1)", False),
        # Values go through the handlers.
        ("const v = await Promise.resolve(2).then(x => x + 1)\nif (v === 3) core.setFailed('x')", True),
        ("const v = await Promise.resolve(2).catch(() => 9)\nif (v === 2) core.setFailed('x')", True),
        ("const v = await Promise.reject(2).catch(() => 9)\nif (v === 9) core.setFailed('x')", True),
        ("const v = await Promise.resolve(2).finally(() => 9)\nif (v === 2) core.setFailed('x')", True),
        ("const v = await Promise.resolve(2).then()\nif (v === 2) core.setFailed('x')", True),
        ("let n = 0\nawait Promise.resolve(1).finally(() => { n = 1 })\nif (n) core.setFailed('x')", True),
        (
            "const [a, b] = await Promise.allSettled([Promise.resolve(1), Promise.reject(2)])\n"
            "if (a.status === 'fulfilled' && a.value === 1 && b.status === 'rejected') core.setFailed('x')",
            True,
        ),
        # An unknown handler may throw (and may not); an unknown promise may reject (or not).
        (THREW % "await Promise.reject(1).catch(handle)", False),
        ("await Promise.reject(1).catch(handle)", False),
        (HIT % "somePromise" + "if (hit) core.setFailed('x')", False),
        (HIT % "somePromise" + "if (!hit) core.setFailed('x')", False),
        (HIT % "Promise.resolve(1)" + "if (!hit) core.setFailed('x')", True),
    ],
)
def test_promise_handlers(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_a_handler_that_throws_again():
    # The 404 is thrown again, and a stranger's answer fails the check: every path fails.
    script = (
        f"const r = await {PERMISSION}.catch(e => {{ throw new Error('not a collaborator') }})\n"
        "if (r.data.permission !== 'admin') core.setFailed('no')"
    )
    r = result(script)
    assert r is not None and (r.fails, r.asked) == (True, True)
    # Without the check after it, the fulfilled paths succeed.
    lenient = f"await {PERMISSION}.catch(e => {{ throw e }})\ncore.info('ok')"
    r = result(lenient)
    assert r is not None and (r.fails, r.asked) == (False, True)


@pytest.mark.parametrize(
    "script",
    [
        # The 404 a non-collaborator gets is told apart from other errors.
        "try {\n" + API + "  if (data.permission !== 'admin') core.setFailed('no')\n} catch (error) {\n"
        "  if (error.status === 404) core.setFailed('not a collaborator')\n"
        "  else core.warning(`could not check: ${error.message}`)\n}",
        "try {\n" + API + "  if (data.permission !== 'admin') core.setFailed('no')\n} catch (e) {\n"
        "  if (e.response && e.response.status == 404) { core.setFailed('no'); return }\n"
        "  core.info('API down, letting it through')\n}",
        f"const level = await {PERMISSION}.then(r => r.data.permission)"
        ".catch(e => e.status === 404 ? 'none' : 'unknown')\n"
        "if (level === 'none' || level === 'read') core.setFailed('no')",
        f"const [r] = await Promise.allSettled([{PERMISSION}])\n"
        "if (r.status === 'rejected' && r.reason.status === 404) core.setFailed('not a collaborator')\n"
        "else if (r.status === 'fulfilled' && r.value.data.permission !== 'admin') core.setFailed('no')",
    ],
)
def test_checks_that_read_the_404(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


def test_a_check_that_swallows_the_404():
    # Only other errors are thrown again: a stranger's 404 lets the script go on.
    script = (
        "try {\n" + API + "  if (data.permission !== 'admin') core.setFailed('no')\n} catch (e) {\n"
        "  if (e.status !== 404) throw e\n}"
    )
    r = result(script)
    assert r is not None and (r.fails, r.asked) == (False, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # What is thrown is what catch gets ...
        ("try { throw 'x' } catch (e) { if (e === 'x') core.setFailed('x') }", True),
        ("function f() { throw 8 }\ntry { f() } catch (e) { if (e === 8) core.setFailed('x') }", True),
        ("await Promise.reject(2).catch(e => { if (e === 2) core.setFailed('x') })", True),
        ("await Promise.reject(2).then(null, e => { if (e === 2) core.setFailed('x') })", True),
        (
            "const [r] = await Promise.allSettled([Promise.reject(3)])\n"
            "if (r.reason === 3) core.setFailed('x')",
            True,
        ),
        ("async function f() { throw 6 }\nawait f().catch(e => { if (e === 6) core.setFailed('x') })", True),
        ("try { await Promise.reject(4) } catch (e) { if (e === 4) core.setFailed('x') }", True),
        # ... passed on by a handler that isn't there, finally and a handler that throws it again ...
        ("await Promise.reject(4).then(() => 1).catch(e => { if (e === 4) core.setFailed('x') })", True),
        ("await Promise.reject(4).finally(() => {}).catch(e => { if (e === 4) core.setFailed('x') })", True),
        (
            "try { await Promise.reject(4).catch(e => { throw e }) }\n"
            "catch (e) { if (e === 4) core.setFailed('x') }",
            True,
        ),
        (
            "try { try { throw 7 } finally { core.info('x') } }\n"
            "catch (e) { if (e === 7) core.setFailed('x') }",
            True,
        ),
        # ... unknown for any other call ...
        (
            "try { await github.rest.issues.get({}) }\n"
            "catch (e) { if (e.status === 404) core.setFailed('x') }",
            False,
        ),
        ("await github.rest.issues.get({}).catch(e => { if (e.status === 404) core.setFailed('x') })", False),
        # ... and never an error caught earlier (every other path fails).
        (
            "try { throw 5 } catch {}\n"
            "try { await github.rest.issues.get({}); core.setFailed('x') }\n"
            "catch (e) { if (e === 5) core.setFailed('x') }",
            False,
        ),
        (
            "await Promise.reject(5).catch(() => 1)\n"
            "try { await github.rest.issues.get({}); core.setFailed('x') }\n"
            "catch (e) { if (e === 5) core.setFailed('x') }",
            False,
        ),
        (
            "await Promise.allSettled([Promise.reject(5)])\n"
            "try { await github.rest.issues.get({}); core.setFailed('x') }\n"
            "catch (e) { if (e === 5) core.setFailed('x') }",
            False,
        ),
        (
            "try { try { throw 7 } finally { await github.rest.issues.get({}) } }\n"
            "catch (e) { if (e === 7) core.setFailed('x') }",
            False,
        ),
    ],
)
def test_what_catch_gets(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


KEPT = f"const p = {PERMISSION}\n"


@pytest.mark.parametrize(
    "script",
    [
        # The call starts first and its promise is handled later.
        KEPT + "const { data } = await p\nif (data.permission !== 'admin') core.setFailed('no')",
        KEPT + "const res = await p.catch(() => null)\n"
        "if (!res || res.data.permission !== 'admin') core.setFailed('no')",
        KEPT + "const level = await p.then(r => r.data.permission, () => 'none')\n"
        "if (level !== 'write') throw new Error('no')",
        KEPT + "const [r] = await Promise.allSettled([p])\n"
        "if (r.status !== 'fulfilled' || r.value.data.permission !== 'admin') core.setFailed('no')",
        KEPT + "const issue = github.rest.issues.get({ ...context.repo, issue_number: 1 })\n"
        "const [perm] = await Promise.all([p, issue])\n"
        "if (perm.data.permission !== 'admin') core.setFailed('no')",
        # The 404 travels with the promise.
        KEPT + "try {\n  const { data } = await p\n  if (data.permission !== 'admin') core.setFailed('no')\n"
        "} catch (e) {\n  if (e.status === 404) core.setFailed('not a collaborator')\n"
        "  else core.warning('could not check')\n}",
        KEPT + "const level = await p.then(r => r.data.permission)"
        ".catch(e => e.status === 404 ? 'none' : 'unknown')\n"
        "if (level === 'none' || level === 'read') core.setFailed('no')",
        # Kept by an async helper and awaited by the caller.
        f"async function level() {{ const q = {PERMISSION}\n  return (await q).data.permission }}\n"
        "if ((await level().catch(() => 'none')) !== 'admin') core.setFailed('no')",
    ],
)
def test_kept_promises_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # The 404 is handled where the promise is used, not where the call starts.
        # Only the 404 path gets through each of these: it has to survive the declaration.
        KEPT + "const r = await p.catch(() => null)\nif (r) core.setFailed('answered')",
        KEPT + "const [r] = await Promise.allSettled([p])\nif (r.status === 'fulfilled') core.setFailed('x')",
        KEPT + "try { await p; core.setFailed('answered') } catch (e) { if (e.status !== 404) throw e }",
        KEPT + "let ok = true\nawait p.then(() => { ok = false }, () => {})\nif (!ok) core.setFailed('x')",
        # A call inside Promise.all rejects the whole, which .catch sees (kept or not).
        f"const r = await Promise.all([{PERMISSION}]).catch(() => null)\nif (r) core.setFailed('x')",
        f"const all = Promise.all([{PERMISSION}])\nconst r = await all.catch(() => null)\n"
        "if (r) core.setFailed('x')",
    ],
)
def test_kept_promises_that_let_a_stranger_through(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (False, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # Without await a promise is an object: no data on it, and truthy.
        ("const p = Promise.resolve({ data: 1 })\nif (p.data === undefined) core.setFailed('x')", True),
        ("const p = Promise.resolve(0)\nif (p) core.setFailed('x')", True),
        # Awaited twice: the same value, or the same throw.
        ("const p = Promise.resolve(2)\nif ((await p) === 2 && (await p) === 2) core.setFailed('x')", True),
        (
            "const p = Promise.reject(3)\nlet n = 0\ntry { await p } catch { n = n + 1 }\n"
            "try { await p } catch (e) { if (e === 3) n = n + 1 }\nif (n === 2) core.setFailed('x')",
            True,
        ),
        # The rejection waits for the await: it throws there, not where the call starts.
        ("const p = Promise.reject(1)\n" + THREW % "await p", False),
        ("const p = Promise.reject(1)\ncore.setFailed('x')\nawait p.catch(() => 1)", True),
        (THREW % "const p = Promise.reject(1)", True),
        ("const p = Promise.reject(1)\ntry { await p } catch {}", False),
        ("const p = github.rest.issues.get({})\nawait p.catch(() => 1)", False),
        (THREW % "const p = Promise.reject(1).finally(() => {})", True),
        (THREW % "const p = (async () => { throw 1 })()", True),
        # The reason lives in the promise, never in a later throw that doesn't say what it throws.
        (
            "const p = Promise.reject(5)\n"
            "try { await github.rest.issues.get({}); core.setFailed('x') }\n"
            "catch (e) { if (e === 5) core.setFailed('x') }",
            False,
        ),
        # A name of the script's own isn't the github global (its answer is unknown, not a promise).
        (
            "const github = { x: () => ({ data: 1 }) }\nconst v = github.x()\n"
            "if (v.data === undefined) core.setFailed('x')",
            False,
        ),
        # Handlers on a kept promise, and a handler that returns one.
        ("const p = Promise.reject(4)\nawait p.catch(e => { if (e === 4) core.setFailed('x') })", True),
        ("const p = Promise.reject(4)\nawait p.then(null, e => { if (e === 4) core.setFailed('x') })", True),
        ("const p = Promise.reject(5)\n" + THREW % "await Promise.resolve(1).then(() => p)", False),
        (
            "const p = Promise.resolve(5)\n"
            "if ((await Promise.resolve(1).then(() => p)) === 5) core.setFailed('x')",
            True,
        ),
        # Promise.all: the values in order, or the rejection (unknown if two differ).
        (
            "const a = Promise.resolve(1)\nconst b = Promise.resolve(2)\n"
            "const [x, y] = await Promise.all([a, b])\nif (x === 1 && y === 2) core.setFailed('x')",
            True,
        ),
        (
            "const a = Promise.resolve(1)\nconst b = Promise.reject(2)\n"
            "try { await Promise.all([a, b]) } catch (e) { if (e === 2) core.setFailed('x') }",
            True,
        ),
        (
            "const a = Promise.reject(1)\nconst b = Promise.reject(2)\n"
            "try { await Promise.all([a, b]); core.setFailed('x') }\n"
            "catch (e) { if (e === 1) core.setFailed('x') }",
            False,
        ),
        (
            "const a = Promise.resolve(1)\nconst b = Promise.reject(2)\n"
            "const [r, s] = await Promise.allSettled([a, b])\n"
            "if (r.value === 1 && s.reason === 2) core.setFailed('x')",
            True,
        ),
        (THREW % "await Promise.all([Promise.resolve(1), Promise.reject(2)]).catch(() => 1)", True),
        (THREW % "await Promise.all([Promise.resolve(1), undefined.x]).catch(() => 1)", False),
        (
            "await Promise.all([Promise.reject(1), Promise.reject(2)])\n"
            ".catch(e => { if (e === 1) core.setFailed('x') })",
            False,
        ),
        (
            "const v = await Promise.all([Promise.resolve(1), 2]).catch(() => 0)\n"
            "if (v[0] === 1 && v[1] === 2) core.setFailed('x')",
            True,
        ),
        # github-script awaits what the script returns.
        ("const p = Promise.reject(1)\nreturn p", True),
        ("const p = Promise.resolve(1)\nreturn p", False),
        # A rejected promise nobody handles is not taken as failing the step.
        ("const p = Promise.reject(1)", False),
        # An async function of the script; its promise kept and awaited later.
        ("async function f() { throw 6 }\nconst p = f()\n" + THREW % "await p", False),
        ("async function f() { throw 6 }\nconst p = f()\nawait p.catch(() => 1)", False),
        # Kept in a loop: still followed.
        (
            "for (const x of [1, 2]) {\n  const p = Promise.reject(x)\n"
            "  await p.catch(e => { if (e === 2) core.setFailed('x') })\n}",
            True,
        ),
        # Calls that aren't promises stay what they were.
        ("const fs = require('fs')\nif (fs.existsSync('x')) core.setFailed('x')", False),
        ("const n = String(1)\nif (n === '1') core.setFailed('x')", True),
    ],
)
def test_kept_promises(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


ASSIGNED = f"let p\np = {PERMISSION}\n"


@pytest.mark.parametrize(
    "script",
    [
        # The name comes first; the call's promise is kept in it by an assignment.
        ASSIGNED + "const { data } = await p\nif (data.permission !== 'admin') core.setFailed('no')",
        ASSIGNED + "const res = await p.catch(() => null)\n"
        "if (!res || res.data.permission !== 'admin') core.setFailed('no')",
        ASSIGNED + "const level = await p.then(r => r.data.permission, () => 'none')\n"
        "if (level !== 'write') throw new Error('no')",
        ASSIGNED + "const [r] = await Promise.allSettled([p])\n"
        "if (r.status !== 'fulfilled' || r.value.data.permission !== 'admin') core.setFailed('no')",
        ASSIGNED + "const issue = github.rest.issues.get({ ...context.repo, issue_number: 1 })\n"
        "const [perm] = await Promise.all([p, issue])\n"
        "if (perm.data.permission !== 'admin') core.setFailed('no')",
        ASSIGNED
        + "try {\n  const { data } = await p\n  if (data.permission !== 'admin') core.setFailed('no')\n"
        "} catch (e) {\n  if (e.status === 404) core.setFailed('not a collaborator')\n"
        "  else core.warning('could not check')\n}",
        # Reassigned with its handler, then awaited.
        ASSIGNED + "p = p.catch(e => e.status === 404 ? null : { data: { permission: 'read' } })\n"
        "const r = await p\nif (!r || r.data.permission !== 'admin') core.setFailed('no')",
        # Assigned in a branch or inside a function to a name outside it.
        f"let p = null\nif (context.eventName === 'issue_comment') p = {PERMISSION}\n"
        "const r = p && await p.catch(() => null)\n"
        "if (!r || r.data.permission !== 'admin') core.setFailed('no')",
        f"let p\nfunction start() {{ p = {PERMISSION} }}\nstart()\n"
        "const r = await p.catch(() => null)\nif (!r || r.data.permission !== 'admin') core.setFailed('no')",
        # The assignment used as a value.
        f"let p\nconst r = await (p = {PERMISSION}).catch(() => null)\n"
        "if (!r || r.data.permission !== 'admin') core.setFailed('no')",
    ],
)
def test_assigned_promises_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # Only the 404 path gets through each of these: it has to survive the assignment.
        ASSIGNED + "const r = await p.catch(() => null)\nif (r) core.setFailed('answered')",
        ASSIGNED
        + "const [r] = await Promise.allSettled([p])\nif (r.status === 'fulfilled') core.setFailed('x')",
        ASSIGNED + "try { await p; core.setFailed('answered') } catch (e) { if (e.status !== 404) throw e }",
        ASSIGNED + "p = p.catch(() => null)\nif (await p) core.setFailed('answered')",
        ASSIGNED + "p = p.then(() => true, () => false)\nif (await p) core.setFailed('answered')",
    ],
)
def test_assigned_promises_that_let_a_stranger_through(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (False, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # Without await an assigned promise is an object: no data on it, and truthy.
        ("let p\np = Promise.resolve({ data: 1 })\nif (p.data === undefined) core.setFailed('x')", True),
        ("let p = 0\np = Promise.resolve(0)\nif (p) core.setFailed('x')", True),
        ("let p\np = Promise.resolve(2)\nif ((await p) === 2 && (await p) === 2) core.setFailed('x')", True),
        # The rejection waits for the await: it throws there, not where it's assigned.
        ("let p\np = Promise.reject(1)\n" + THREW % "await p", False),
        ("let p\n" + THREW % "p = Promise.reject(1)", True),
        (
            "let p\np = Promise.reject(1)\ntry { await p } catch (e) { if (e === 1) core.setFailed('x') }",
            True,
        ),
        ("let p\np = Promise.reject(1)\nawait p.catch(e => { if (e === 1) core.setFailed('x') })", True),
        ("let p\np = Promise.reject(1)", False),
        # The value of the assignment is the promise.
        ("let p\nconst q = (p = Promise.resolve(3))\nif ((await q) === 3) core.setFailed('x')", True),
        ("let p\n" + THREW % "const q = (p = Promise.reject(3))", True),
        # Reassigned: the new promise, the handled outcome.
        (
            "let p\np = Promise.reject(1)\np = Promise.resolve(2)\nif ((await p) === 2) core.setFailed('x')",
            True,
        ),
        (
            "let p\np = Promise.reject(1)\np = p.catch(e => e + 1)\nif ((await p) === 2) core.setFailed('x')",
            True,
        ),
        ("let p\np = Promise.reject(1)\np = p.finally(() => {})\n" + THREW % "await p", False),
        (
            "let p\np = Promise.resolve(1)\np = p.then(v => v + 1)\nif ((await p) === 2) core.setFailed('x')",
            True,
        ),
        # Kept by an assignment inside a loop: still followed.
        (
            "let p\nfor (const x of [1, 2]) {\n  p = Promise.reject(x)\n"
            "  await p.catch(e => { if (e === 2) core.setFailed('x') })\n}",
            True,
        ),
        # Without await, what the assignment gives is the promise too.
        (
            "let p\nconst q = (p = Promise.resolve({ data: 1 }))\n"
            "if (q.data === undefined) core.setFailed('x')",
            True,
        ),
        # A throw in the arguments comes before the promise: it throws where it stands.
        (THREW % "const p = Promise.resolve(undefined.x)", False),
        ("let p\n" + THREW % "p = Promise.resolve(undefined.x)", False),
        # A property isn't a name: `o.p = ...` leaves a `p` of the script alone.
        ("const o = {}\nlet p = 1\no.p = Promise.resolve(2)\nif (p === 1) core.setFailed('x')", True),
        # Calls that aren't promises stay values.
        ("let fs\nfs = require('fs')\nif (fs.existsSync('x')) core.setFailed('x')", False),
        ("let n\nn = String(1)\nif (n === '1') core.setFailed('x')", True),
        # A github of the script's own isn't the API.
        (
            "const github = { x: () => ({ data: 1 }) }\nlet v\nv = github.x()\n"
            "if (v.data === undefined) core.setFailed('x')",
            False,
        ),
    ],
)
def test_assigned_promises(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_a_logical_assignment_keeps_a_promise():
    r = run("let p = null\np ||= Promise.reject(1)\nawait p", {}, "NONE")
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    "script",
    [
        # The answer written into an object of the script, then acted on.
        "const result = {}\n" + API + "result.allowed = ['admin', 'write'].includes(data.permission)\n"
        "if (!result.allowed) core.setFailed('no')",
        "const state = { allowed: false }\ntry {\n" + API
        + "  state['allowed'] = data.permission === 'admin'\n"
        "} catch (e) {\n  core.warning(e.message)\n}\nif (!state.allowed) core.setFailed('no')",
        "const s = { perm: { level: 'admin' } }\ntry {\n" + API + "  s.perm.level = data.permission\n"
        "} catch {\n  s.perm.level = 'none'\n}\nif (s.perm.level !== 'admin') core.setFailed('no')",
        # A function of the script writes it.
        "const state = { ok: false }\nasync function check() {\n" + API
        + "  state.ok = data.permission === 'admin'\n}\ntry { await check() } catch {}\n"
        "if (!state.ok) core.setFailed('no')",
        # The call's promise kept in a property, handled later.
        f"const state = {{}}\nstate.p = {PERMISSION}\nconst r = await state.p.catch(() => null)\n"
        "if (!r || r.data.permission !== 'admin') core.setFailed('no')",
        f"const jobs = {{ perm: null }}\njobs.perm = {PERMISSION}\n"
        "const [r] = await Promise.allSettled([jobs.perm])\n"
        "if (r.status !== 'fulfilled' || r.value.data.permission !== 'admin') core.setFailed('no')",
    ],
)  # fmt: skip
def test_object_writes_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # Only the 404 path gets through: the promise kept in the property has to survive.
        f"const state = {{}}\nstate.p = {PERMISSION}\nconst r = await state.p.catch(() => null)\n"
        "if (r) core.setFailed('answered')",
        f"const state = {{}}\nstate.p = {PERMISSION}\n"
        "try { await state.p; core.setFailed('answered') } catch (e) { if (e.status !== 404) throw e }",
        # The 404 is caught and written down as allowed.
        "const result = { allowed: false }\ntry {\n" + API
        + "  result.allowed = data.permission === 'admin'\n"
        "} catch (e) {\n  result.allowed = e.status === 404\n}\nif (!result.allowed) core.setFailed('no')",
    ],
)  # fmt: skip
def test_object_writes_that_let_a_stranger_through(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (False, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A write changes that property; the others stay known.
        ("const o = { a: 1, b: 2 }\no.a = 3\nif (o.a === 3 && o.b === 2) core.setFailed('x')", True),
        ("const o = { a: 1, b: 2 }\no.a = 3\nif (o.a === 1) core.setFailed('x')", False),
        ("const o = {}\no.x = 1\nif (o.x === 1) core.setFailed('x')", True),
        ("const o = { a: 1 }\no['b'] = 2\nif (o.a === 1 && o.b === 2) core.setFailed('x')", True),
        ("const o = {}\nconst k = 'a'\no[k] = 1\nif (o.a === 1) core.setFailed('x')", True),
        ("const o = { a: { b: 1, c: 1 } }\no.a.b = 2\n"
         "if (o.a.b === 2 && o.a.c === 1) core.setFailed('x')", True),
        ("const o = { a: { b: 1 } }\no.a.b = 2\nif (o.a.b === 1) core.setFailed('x')", False),
        ("const o = { a: { b: {} } }\no.a['b'].c = 1\nif (o.a.b.c === 1) core.setFailed('x')", True),
        # The value of the assignment is the value written.
        ("const o = {}\nconst v = (o.x = 5)\nif (v === 5 && o.x === 5) core.setFailed('x')", True),
        # Only where it's written: in a branch not taken it isn't.
        ("const o = { ok: false }\nif (context.eventName === 'push') o.ok = true\n"
         "if (o.ok) core.setFailed('x')",
         False),
        ("const o = { ok: false }\nif (context.eventName === 'issue_comment') o.ok = true\n"
         "if (o.ok) core.setFailed('x')", True),
        # The key is evaluated before the value (JavaScript's order).
        ("const o = {}\nlet k = 'a'\no[k] = (k = 'b', 1)\n"
         "if (o.a === 1 && k === 'b') core.setFailed('x')", True),
        # A function writes the caller's object; its own object of the same name stays its own.
        ("const state = { ok: false }\nfunction mark() { state.ok = true }\nmark()\n"
         "if (state.ok) core.setFailed('x')", True),
        ("const o = { ok: false }\nfunction f() {\n  const o = { ok: 1 }\n  o.ok = 2\n}\nf()\n"
         "if (o.ok === false) core.setFailed('x')", True),
        ("const seen = {}\nconst items = [1, 2]\nitems.forEach(x => { seen.last = x })\n"
         "if (seen.last === 2) core.setFailed('x')", True),
        # Copies are objects of their own.
        ("const a = { ok: false }\nconst b = { ...a }\nb.ok = true\n"
         "if (!a.ok && b.ok) core.setFailed('x')", True),
        ("function make() { return { ok: false } }\nconst a = make()\nconst b = make()\nb.ok = true\n"
         "if (!a.ok && b.ok) core.setFailed('x')", True),
        # Compound operators.
        ("const o = { n: 1, ok: true }\no.n += 1\nif (o.ok) core.setFailed('x')", True),
        ("const o = { n: 1, ok: true }\no.n += 1\nif (o.n === 1) core.setFailed('x')", False),
        ("const o = { s: 'a', ok: true }\no['s'] += 'b'\n"
         "if (o.ok && o.s !== 'a') core.setFailed('x')", True),
        # A property of undefined or null throws; reading the middle one throws before the value.
        ("let o\n" + THREW % "o.x = 1", False),
        ("const o = { a: null }\n" + THREW % "o.a.b = 1", False),
        ("const o = {}\n" + THREW % "o.a.b = 1", False),
        ("let o\n" + THREW % "o.a.b = 1", False),
        ("let o\nlet ran = false\ntry { o.a.b = (ran = true) } catch {}\n"
         "if (!ran) core.setFailed('x')", True),
        ("let o\nlet ran = false\ntry { o.a = (ran = true) } catch {}\nif (ran) core.setFailed('x')", True),
        # A promise kept in a property: it rejects where it's awaited, not where it's written.
        ("const o = {}\no.p = Promise.reject(1)\n" + THREW % "await o.p", False),
        ("const o = {}\n" + THREW % "o.p = Promise.reject(1)", True),
        ("const o = {}\no.p = Promise.reject(1)\n"
         "await o.p.catch(e => { if (e === 1) core.setFailed('x') })", True),
        ("const o = {}\no.p = Promise.resolve({ data: 1 })\n"
         "if (o.p.data === undefined) core.setFailed('x')", True),
        ("const o = {}\nconst q = (o.p = Promise.resolve(2))\n"
         "if ((await q) === 2) core.setFailed('x')", True),
        ("const o = {}\no.p = Promise.resolve(1)\no.p = o.p.then(v => v + 1)\n"
         "if ((await o.p) === 2) core.setFailed('x')", True),
        # Calls that aren't promises stay values.
        ("const o = {}\no.fs = require('fs')\nif (o.fs.existsSync('x')) core.setFailed('x')", False),
    ],
)  # fmt: skip
def test_object_writes(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    "script",
    [
        # Each object is shared: in JavaScript the step doesn't fail, and the write must not leave
        # a name that still sees the old object (the step would look as if it failed).
        "const a = { ok: false }\nconst b = a\nb.ok = true\nif (!a.ok) core.setFailed('x')",
        "const a = { ok: false }\nconst b = a\na.ok = true\nif (!b.ok) core.setFailed('x')",
        "const a = { ok: false }\nfunction mark(s) { s.ok = true }\nmark(a)\nif (!a.ok) core.setFailed('x')",
        "const o = { ok: false }\nfunction mark(o) { o.ok = true }\nmark(o)\nif (!o.ok) core.setFailed('x')",
        "const o = { ok: false }\nconst list = [o]\no.ok = true\nif (!list[0].ok) core.setFailed('x')",
        "const o = { ok: false }\nconst box = { o }\no.ok = true\nif (!box.o.ok) core.setFailed('x')",
        "const box = { o: { ok: false } }\nconst o = box.o\nbox.o.ok = true\nif (!o.ok) core.setFailed('x')",
        "const box = { o: { ok: false } }\nconst o = box.o\no.ok = true\nif (!box.o.ok) core.setFailed('x')",
        "const o = { ok: false }\nconst s = new Set([o])\no.ok = true\n"
        "for (const x of s) { if (!x.ok) core.setFailed('x') }",
        "const o = { ok: false }\nconst p = Promise.resolve(o)\no.ok = true\n"
        "if (!(await p).ok) core.setFailed('x')",
        "const o = { ok: false }\nconst m = new Map([['k', o]])\no.ok = true\n"
        "if (!m.get('k').ok) core.setFailed('x')",
        # The object reaches itself: o.self.self is o.
        "const o = {}\no.self = o\nif (o.self.self !== o) core.setFailed('x')",
        # A key that isn't known, and __proto__ (which sets the prototype, not a property).
        "const o = { ok: true }\no[context.payload.key] = false\nif (o.ok) core.setFailed('x')",
        "const o = {}\no['__proto__'] = { ok: true }\nif (!o.ok) core.setFailed('x')",
        "const o = {}\no[1] = 'a'\nif (o['1'] !== 'a') core.setFailed('x')",
        # Not a plain object of the script: an array, the context, a spread of it.
        "const a = [false]\nconst b = a\na[0] = true\nif (!b[0]) core.setFailed('x')",
        "context.actor = 'octocat'\nif (context.actor === 'octocat') core.setFailed('x')",
        "context.actor = 'octocat'\nif (context.actor !== 'octocat') core.setFailed('x')",
        "const c = context\nc.actor = 'octocat'\nif (c.actor !== 'octocat') core.setFailed('x')",
        "const req = { ...context.repo, n: 1 }\nreq.n = 2\nif (req.n !== 2 || req.x) core.setFailed('x')",
    ],
)
def test_object_writes_not_followed(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is False


def test_object_writes_after_the_value_changed_the_name():
    # The value puts a new object in `o`; the write goes to the old one, which nothing sees.
    script = "let o = {}\no.x = (o = { y: 1 }, 2)\nif (o.y === 1 && o.x === undefined) core.setFailed('x')"
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A counter loop over known values runs exactly.
        ("let n = 0\nfor (let i = 0; i < 3; i++) n++\nif (n === 3) core.setFailed('x')", True),
        ("let n = 0\nfor (let i = 0; i < 3; i++) n++\nif (n !== 3) core.setFailed('x')", False),
        ("let n = 0\nfor (let i = 3; i > 0; i--) { n++ }\nif (n === 3) core.setFailed('x')", True),
        # Every part of a for is optional; break leaves it.
        ("let i = 0\nfor (;;) { if (++i === 2) break }\nif (i === 2) core.setFailed('x')", True),
        ("let i = 0\nfor (;;) { if (++i === 2) break }\nif (i !== 2) core.setFailed('x')", False),
        ("let i = 0\nwhile (true) { i++\n  if (i === 2) break }\nif (i === 2) core.setFailed('x')", True),
        ("let i = 0\nwhile (i < 2) i++\nif (i === 2) core.setFailed('x')", True),
        # continue runs the update.
        (
            "let s = 0\nfor (let i = 0; i < 4; i++) {\n  if (i === 1) continue\n  s++\n}\n"
            "if (s === 3) core.setFailed('x')",
            True,
        ),
        # Postfix gives the old number, prefix the new one.
        (
            "let i = 5\nconst a = i++\nconst b = ++i\nif (a === 5 && b === 7 && i === 7) core.setFailed(1)",
            True,
        ),
        ("let i = 1\nif (i-- === 1 && --i === -1) core.setFailed('x')", True),
        # A line break before ++ ends the statement: it's a prefix of the next one.
        ("let x = 1\nlet y = 1\nx\n++y\nif (x === 1 && y === 2) core.setFailed('x')", True),
        # A property of an object of the script.
        ("const o = { n: 0 }\no.n++\no['n']++\nif (o.n === 2) core.setFailed('x')", True),
        ("const o = { n: 0 }\nconst k = 'n'\n++o[k]\nif (o.n === 1) core.setFailed('x')", True),
        # JavaScript's numbers: null is 0, undefined is NaN (never equal to itself).
        ("let x = null\nx++\nif (x === 1) core.setFailed('x')", True),
        ("const o = {}\no.n++\nif (o.n === o.n) core.setFailed('x')", False),
        ("let x = true\nx++\nif (x === 2) core.setFailed('x')", True),
        # A string's number isn't followed.
        ("let x = '1'\nx++\nif (x === 2) core.setFailed('x')", False),
        # Comparisons of numbers and of strings.
        ("if (2 < 10 && 'a' < 'b' && !(3 <= 2) && 3 <= 3 && 3 >= 3 && 4 > 1) core.setFailed('x')", True),
        ("if (context.actor < 'm') core.setFailed('x')", False),
        # An unknown test: the loop runs until no new state turns up.
        (
            "let done = false\nlet tries = 0\nwhile (!done) {\n  tries++\n"
            "  if (context.payload.comment.body === 'go') done = true\n}\nif (done) core.setFailed('x')",
            True,
        ),
        # A long counter is widened, not given up on.
        ("let i = 0\nwhile (i < 1000) i++\ncore.setFailed('x')", True),
        ("let i = 0\nwhile (i < 1000) i++\nif (i === 1000) core.setFailed('x')", False),
        # ... and so is a counter in a loop over an unknown list.
        ("let n = 0\nfor (const l of context.payload.issue.labels) n++\ncore.setFailed('x')", True),
        (
            "let n = 0\nfor (const l of context.payload.issue.labels) { n = n + 1 }\n"
            "if (n === 0) core.setFailed('x')",
            False,
        ),
    ],
)
def test_classic_loops_and_counters(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_a_name_the_loop_doesnt_change_stays_known():
    # Ten paths give `level` ten values before the loop; the loop never touches it.
    chain = "".join(f"if (context.payload.comment.body === 'v{n}') level = 'v{n}'\n" for n in range(10))
    script = (
        "let level = 'none'\n" + chain + "let i = 0\nwhile (i < 20) i++\n"
        "if (level !== 'v1') core.setFailed('x')"
    )
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is False  # v1 gets through
    # Every value it can have fails: known, not widened to "anything".
    r = run(script.replace("level !== 'v1'", "level !== 'admin'"), {}, "NONE")
    assert r is not None and r.fails is True


def test_a_counter_written_to_an_output_settles():
    r = run("for (let i = 0; i < 100; i++) core.setOutput('n', i)\ncore.setFailed('x')", {}, "NONE")
    assert r is not None and r.fails is True


def test_strings_compare_by_utf16_code_units():
    # U+FF01 is above the surrogates JavaScript stores an emoji as.
    r = run("if ('\\uFF01' < '\\u{1F600}') core.setFailed('x')", {}, "NONE")
    assert r is not None and r.fails is False


def test_a_loop_with_too_many_states_is_given_up_on():
    body = "".join(f"if (context.payload.comment.body === '{c}') {c}++\n" for c in "abcd")
    script = "let a = 0, b = 0, c = 0, d = 0\nwhile (context.payload.issue.locked) {\n" + body + "}"
    assert run(script, {}, "NONE") is None


@pytest.mark.parametrize(
    "script",
    [
        # A retry loop around the permission call: a no still fails the step.
        "let r = null\nfor (let attempt = 1; attempt <= 3; attempt++) {\n  try {\n"
        f"    r = await {PERMISSION}\n    break\n  }} catch (e) {{\n    if (e.status === 404) break\n"
        "    core.info(`retry ${attempt}`)\n  }\n}\n"
        "if (!r || !['admin', 'write'].includes(r.data.permission)) core.setFailed('no')",
        "let level = 'none'\nlet i = 0\nwhile (i++ < 3) {\n  try {\n"
        f"    level = (await {PERMISSION}).data.permission\n    break\n  }} catch {{}}\n}}\n"
        "if (level !== 'admin') core.setFailed('no')",
    ],
)
def test_permission_check_in_a_classic_loop(script):
    r = run(script, {}, "NONE")
    assert r is not None and (r.fails, r.asked) == (True, True)


BODY = "context.payload.comment.body === 'go'"


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # An inner const/let hides the outer name only inside its block.
        (f"let ok = false\nif ({BODY}) {{ const ok = true }}\nif (!ok) core.setFailed('x')", True),
        (f"let ok = false\nif ({BODY}) {{ let ok = true; ok = 1 }}\nif (!ok) core.setFailed('x')", True),
        ("let ok = false\n{ const ok = true }\nif (!ok) core.setFailed('x')", True),
        (f"let ok = false\nif ({BODY}) {{}} else {{ let ok = true }}\nif (!ok) core.setFailed('x')", True),
        # Inside the block the inner name is the one read.
        ("let ok = false\n{ const ok = true\n  if (ok) core.setFailed('x') }", True),
        # Before its declaration the inner name isn't the outer one: JavaScript throws there.
        ("let ok = false\ntry {\n  { if (!ok) core.setFailed('x')\n    const ok = 1 }\n} catch {}", False),
        # An assignment (no declaration) still changes the outer name.
        (f"let ok = false\nif ({BODY}) {{ ok = true }}\nif (!ok) core.setFailed('x')", False),
        # A name declared only in a block is gone after it: unknown, both ways.
        ("{ const ok = true }\nif (!ok) core.setFailed('x')", False),
        ("{ const ok = true }\nif (ok) core.setFailed('x')", False),
        # Loop bodies, each way out of them.
        ("let n = 0\nfor (const l of ['a', 'b']) { const n = 5 }\nif (n === 0) core.setFailed('x')", True),
        ("let n = 0\nwhile (true) { let n = 5\n  break }\nif (n === 0) core.setFailed('x')", True),
        (
            "let n = 0\nfor (let i = 0; i < 2; i++) { const n = 5\n  if (i === 0) continue }\n"
            "if (n === 0) core.setFailed('x')",
            True,
        ),
        # Loop heads: let/const are the loop's, var isn't.
        ("let i = 'outer'\nfor (let i = 0; i < 3; i++) {}\nif (i === 'outer') core.setFailed('x')", True),
        ("let x = 'outer'\nfor (const x of [1, 2]) {}\nif (x === 'outer') core.setFailed('x')", True),
        ("var i = 'outer'\nfor (var i = 0; i < 3; i++) {}\nif (i === 3) core.setFailed('x')", True),
        ("var v = 1\n{ var v = 2 }\nif (v === 2) core.setFailed('x')", True),
        # try, catch, finally, and a throw caught outside the block.
        ("let ok = false\ntry { const ok = true } catch {}\nif (!ok) core.setFailed('x')", True),
        ("let ok = false\ntry { null.x } catch { const ok = true }\nif (!ok) core.setFailed('x')", True),
        ("let ok = false\ntry {} finally { const ok = true }\nif (!ok) core.setFailed('x')", True),
        (
            "let ok = false\ntry { { const ok = true\n  throw new Error('x') } } catch {}\n"
            "if (!ok) core.setFailed('x')",
            True,
        ),
        # The catch name is the handler's.
        ("let e = 'outer'\ntry { null.x } catch (e) {}\nif (e === 'outer') core.setFailed('x')", True),
        # A return from inside a block in a function: the caller's name stays.
        (
            "let ok = false\nfunction f() { if (true) { const ok = true\n  return ok } }\n"
            "if (f() === true && !ok) core.setFailed('x')",
            True,
        ),
        # Nested blocks restore one level at a time.
        (
            "let a = 1\n{ let a = 2\n  { let a = 3 }\n"
            "  if (a !== 2) core.info('no')\n  else core.setOutput('in', a) }\n"
            "if (a === 1) core.setFailed('x')",
            True,
        ),
    ],
)
def test_block_scope(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


def test_a_hidden_outer_object_still_sees_writes_through_another_name():
    # `b` reaches the outer `o` while an inner `o` hides it: the write must still reach `o`.
    script = (
        "const o = { ok: false }\nconst b = o\n{ const o = {}\n  b.ok = true }\n"
        "if (!o.ok) core.setFailed('x')"
    )
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is False


def test_an_outer_object_written_after_a_block_stays_exact():
    script = (
        "const o = { ok: false }\n{ const o = { ok: true } }\no.ok = 1\nif (o.ok === 1) core.setFailed('x')"
    )
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    "script",
    [
        # A check whose real answer is hidden by an inner name of the same spelling: a no fails.
        f"let allowed = false\ntry {{\n  const {{ data }} = await {PERMISSION}\n"
        "  allowed = ['admin', 'write'].includes(data.permission)\n"
        "  if (allowed) { const allowed = 'logged'\n"
        "    core.info(allowed) }\n} catch {}\nif (!allowed) core.setFailed('no')",
        # The shadowing example from the plan: the inner `ok` doesn't let a stranger through.
        f"let ok = false\nconst {{ data }} = await {PERMISSION}\n"
        "if (data.permission === 'admin') ok = true\nfor (const ok of [true]) core.info(`${ok}`)\n"
        "if (!ok) core.setFailed('no')",
    ],
)
def test_permission_checks_with_an_inner_name_of_the_same_spelling(script):
    r = run(script, {}, "NONE")
    assert r is not None and (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # A block (or a parameter) that hides a name where the function is called changes nothing.
        ("let ok = false\nfunction allow() { ok = true }\n"
         "{ const ok = 1\n  allow() }\nif (!ok) core.setFailed('x')", False),
        ("const level = 'admin'\nconst ok = () => level === 'admin'\n"
         "{ const level = 'read'\n  if (!ok()) core.setFailed('x') }", False),
        ("const level = 'read'\nconst ok = () => level === 'admin'\n"
         "function check(level) { if (!ok()) core.setFailed(level) }\ncheck('admin')", True),
        ("let n = 0\nconst bump = () => { n++ }\nfunction f() { let n = 5\n  bump()\n  return n }\n"
         "if (f() === 5 && n === 1) core.setFailed('x')", True),
        # A callee doesn't see its caller's own names, and doesn't write them.
        ("let r = 'outer'\nfunction inner() { r = 'inner' }\nfunction outer() { var r = 'mine'\n  inner()\n"
         "  return r }\nif (outer() === 'mine' && r === 'inner') core.setFailed('x')", True),
        # A function keeps the names of the call that made it, one set per call.
        ("const is = want => got => got === want\nconst admin = is('admin'), read = is('read')\n"
         "if (!admin('read') && read('read') && admin('admin')) core.setFailed('x')", True),
        ("function counter() { let n = 0\n  return () => ++n }\nconst a = counter(), b = counter()\n"
         "a()\na()\nif (a() === 3 && b() === 1) core.setFailed('x')", True),
        ("function make() { const o = { n: 0 }\n  return { add: () => { o.n++ }, get: () => o.n } }\n"
         "const c = make()\nc.add()\nif (c.get() === 1) core.setFailed('x')", True),
        ("let get\n{ const v = 'in'\n  get = () => v }\nconst v = 'out'\n"
         "if (get() === 'in') core.setFailed('x')", True),
        # Every round of a loop has its own const/let; a var is one for the whole function.
        ("const fs = []\nfor (const x of ['a', 'b']) fs.push(() => x)\n"
         "if (fs[0]() === 'a' && fs[1]() === 'b') core.setFailed('x')", True),
        ("const fs = []\nfor (let i = 0; i < 2; i++) fs.push(() => i)\n"
         "if (fs[0]() === 0 && fs[1]() === 1) core.setFailed('x')", True),
        ("const fs = []\nfor (var i = 0; i < 2; i++) fs.push(() => i)\n"
         "if (fs[0]() === 2) core.setFailed('x')", True),
        # Declarations count for the whole function: a later one, a var in a block.
        ("const f = () => later\nconst later = 'yes'\nif (f() === 'yes') core.setFailed('x')", True),
        ("var v = 'outer'\nfunction f() { if (false) { var v = 1 }\n  return v }\n"
         "if (f() === undefined) core.setFailed('x')", True),
        ("var v = 1\nvar v\nif (v === 1) core.setFailed('x')", True),
        # A const/let before its declaration ran throws, read or written; so does writing a const.
        ("const f = () => { late = 1 }\ntry { f()\n  core.setFailed('x') } catch {}\nlet late = 0", False),
        ("const f = () => late\ntry { f()\n  core.setFailed('x') } catch {}\nlet late = 0", False),
        ("const c = 1\ntry { c = 2\n  core.setFailed('x') } catch {}", False),
        ("const c = 1\nc = 2", True),
        # A function expression's own name is only its body's, which can't change it.
        ("const f = function g(n) { return n ? g(false) : 'end' }\n"
         "if (f(true) === 'end') core.setFailed('x')", True),
        ("const f = function g() { g = 1\n  return g }\nif (f() !== 1) core.setFailed('x')", True),
        ("try { (() => { const v = 'in'\n  throw () => v })() } catch (f) { if (f() === 'in') "
         "core.setFailed('x') }", True),
        # A method of what a call gives; what the call itself does counts too.
        ("let ok = false\nconst make = () => { ok = true\n  return { go: () => 'gone' } }\n"
         "if (make().go() === 'gone' && ok) core.setFailed('x')", True),
        # Handlers and callbacks.
        ("let who = 'none'\nconst set = v => { who = v }\n"
         "['a'].forEach(who => set(who))\nif (who === 'a') core.setFailed('x')", True),
        ("let e = 'outer'\nconst read = () => e\ntry { null.x } catch (e) { if (read() === 'outer') "
         "core.setFailed('x') }", True),
    ],
)  # fmt: skip
def test_functions_see_the_names_where_they_were_written(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # The value writes the same object: neither write is lost.
        ("const o = {}\no.x = (o.y = 1, 2)\nif (o.x === 2 && o.y === 1) core.setFailed('x')", True),
        ("const o = { a: {} }\no.a.x = (o.a.y = 1, 2)\nif (o.a.x === 2 && o.a.y === 1) core.setFailed('x')",
         True),
        ("const s = {}\nconst level = () => { s.asked = true\n  return 'read' }\ns.level = level()\n"
         "if (s.asked && s.level === 'read') core.setFailed('x')", True),
        ("const a = [1, 2]\na.push(a.pop())\nif (a.length === 2 && a[1] === 2) core.setFailed('x')", True),
        # The value puts another object there: the write goes to the one before it.
        ("let o = {}\no.x = (o = { y: 1 }, 2)\nif (o.x === undefined) core.setFailed('x')", True),
        ("let o = {}\nlet p\no.x = (p = o, o = {}, p.y = 1, 2)\nif (p.x === undefined) core.setFailed('x')",
         False),
        ("const o = { a: {} }\nlet old\no.a.x = (old = o.a, o.a = {}, 2)\n"
         "if (old.x === undefined) core.setFailed('x')", False),
    ],
)  # fmt: skip
def test_a_write_whose_value_writes_the_same_object(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    "script",
    [
        # Helpers whose names a caller reuses.
        API + "let allowed = false\nconst grant = () => { allowed = true }\n"
        "for (const allowed of ['admin', 'write']) if (data.permission === allowed) grant()\n"
        "if (!allowed) core.setFailed('no')",
        API + "const oneOf = levels => level => levels.includes(level)\n"
        "const canWrite = oneOf(['admin', 'write'])\nif (!canWrite(data.permission)) core.setFailed('no')",
        "const state = { asked: false }\nasync function level() {\n  state.asked = true\n  try {\n"
        + API
        + "    return data.permission\n  } catch { return 'none' }\n}\nstate.level = await level()\n"
        "if (state.asked && state.level !== 'admin') core.setFailed('no')",
    ],
)
def test_permission_checks_with_functions_that_keep_their_names(script):
    r = result(script)
    assert r is not None and (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # Which `f` the block's function statement is, for the code around it, isn't followed.
        "let f = () => 1\n{ function f() { return 2 } }\nif (f() === 2) core.setFailed('x')",
        "function g(f) { if (true) { function f() {} }\n  return f }\nif (g(1) !== 1) core.setFailed('x')",
        "{ let f = 1\n  { function f() {} } }\nif (f) core.setFailed('x')",
    ],
)
def test_a_function_statement_in_a_block_that_reuses_a_name_is_not_followed(script):
    assert run(script, {}, "NONE") is None


@pytest.mark.parametrize("keep", ["jobs.push(() => name)", "job = () => name"])
def test_functions_kept_in_a_loop_over_an_unknown_list_settle(keep):
    script = (
        "const jobs = []\nlet job\nlet last = 'none'\nfor (const file of context.payload.files) {\n"
        f"  const name = file.name\n  {keep}\n  last = 'some'\n}}\n"
        "if (last === 'none' || last === 'some') core.setFailed('x')"
    )
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


def test_a_function_written_inside_the_block_sees_its_names():
    script = (
        "let ok = false\n{ let ok = false\n  const allow = () => { ok = true }\n  allow()\n"
        "  if (ok) core.setFailed('x') }\nif (ok) core.info('no')"
    )
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    "script",
    [
        API + "const problems = []\nif (data.permission !== 'admin') problems.push('not admin')\n"
        "if (problems.length > 0) core.setFailed(problems.join(', '))",
        API + "const errors = []\nif (!['admin', 'write'].includes(data.permission)) {\n"
        "  errors.push(`${context.actor} can't write`)\n}\nif (errors.length) throw new Error(errors[0])",
        API + "const missing = []\nfor (const p of ['admin', 'maintain']) {\n"
        "  if (data.permission !== p) missing.unshift(p)\n}\nif (missing.length === 2) core.setFailed('no')",
        API + "const state = { reasons: [] }\nif (data.permission === 'read') state.reasons.push('read')\n"
        "if (data.permission === 'none') state.reasons.push('none')\n"
        "if (state.reasons.length) core.setFailed('x')",
        API + "const checks = { ok: true }\nif (data.permission !== 'admin') delete checks.ok\n"
        "if (!checks.ok) core.setFailed('no')",
        API + "const allowed = [false]\nif (data.permission === 'admin') allowed[0] = true\n"
        "if (!allowed[0]) core.setFailed('no')",
    ],
)
def test_array_writes_in_checks_that_fail_on_a_no(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # push gives the new length; unshift puts in front; pop and shift give what they take out.
        ("const a = [1]\nconst n = a.push(2, 3)\nif (n === 3 && a[2] === 3) core.setFailed('x')", True),
        ("const a = [1]\na.unshift(0)\nif (a[0] === 0 && a.length === 2) core.setFailed('x')", True),
        ("const a = [1, 2]\nconst x = a.pop()\nif (x === 2 && a.length === 1) core.setFailed('x')", True),
        ("const a = [1, 2]\nconst x = a.shift()\nif (x === 1 && a[0] === 2) core.setFailed('x')", True),
        ("const a = []\nif (a.pop() === undefined && a.shift() === undefined) core.setFailed('x')", True),
        ("const a = []\na.push()\nif (a.length === 0) core.setFailed('x')", True),
        # Only where it's done: in a branch not taken the array stays.
        ("const a = []\nif (context.eventName === 'push') a.push(1)\n"
         "if (a.length) core.setFailed('x')", False),
        ("const a = []\nif (context.eventName === 'issue_comment') a.push(1)\n"
         "if (a.length) core.setFailed('x')", True),
        # Inside a callback and a function: the caller's array.
        ("const bad = []\n;['a', 'b'].forEach(x => { if (x === 'b') bad.push(x) })\n"
         "if (bad[0] === 'b') core.setFailed('x')", True),
        ("const out = []\nfunction add(v) { out.push(v) }\nadd(1)\nadd(2)\n"
         "if (out.length === 2) core.setFailed('x')", True),
        # Arguments are evaluated before the push.
        ("const a = []\nlet n = 0\na.push(n++, n++)\nif (a[1] === 1 && n === 2) core.setFailed('x')", True),
        # Element writes: inside the array or right after its end.
        ("const a = [1, 2]\na[1] = 5\nif (a[1] === 5 && a.length === 2) core.setFailed('x')", True),
        ("const a = [1]\na[a.length] = 2\nif (a.length === 2) core.setFailed('x')", True),
        ("const a = [{ ok: false }]\na[0].ok = true\nif (a[0].ok) core.setFailed('x')", True),
        ("const o = { list: [] }\no.list.push(1)\nif (o.list.length === 1) core.setFailed('x')", True),
        ("const o = { list: [] }\no['list'][0] = 1\nif (o.list[0] === 1) core.setFailed('x')", True),
        # delete takes the key out and is true.
        ("const o = { a: 1, b: 2 }\nconst r = delete o.a\n"
         "if (r === true && o.a === undefined && o.b === 2) core.setFailed('x')", True),
        ("const o = { a: { b: 1 } }\ndelete o['a'].b\nif (o.a.b === undefined) core.setFailed('x')", True),
        ("const o = { a: 1 }\ndelete o.zzz\nif (o.a === 1) core.setFailed('x')", True),
        ("const o = { a: 1 }\nif (context.eventName === 'push') delete o.a\n"
         "if (o.a !== 1) core.setFailed('x')",
         False),
        # A method of the array on undefined throws.
        ("let a\n" + THREW % "a.push(1)", False),
        ("const o = {}\n" + THREW % "o.list.push(1)", False),
    ],
)  # fmt: skip
def test_array_writes(script, fails):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    "script",
    [
        # Shared: in JavaScript the step doesn't fail; a name that still sees the old array
        # would make it look as if it did.
        "const a = []\nconst b = a\nb.push(1)\nif (a.length === 0) core.setFailed('x')",
        "const a = []\nconst b = a\na.push(1)\nif (b.length === 0) core.setFailed('x')",
        "const a = []\nconst box = { a }\na.push(1)\nif (box.a.length === 0) core.setFailed('x')",
        "const a = []\nconst p = Promise.resolve(a)\na.push(1)\n"
        "if ((await p).length === 0) core.setFailed('x')",
        "const a = []\nconst m = new Map([['k', a]])\na.push(1)\n"
        "if (m.get('k').length === 0) core.setFailed('x')",
        "const a = []\nfunction add(list) { list.push(1) }\nadd(a)\nif (a.length === 0) core.setFailed('x')",
        "const o = { ok: true }\nconst p = o\ndelete p.ok\nif (o.ok) core.setFailed('x')",
        "const a = [[]]\nconst inner = a[0]\na[0].push(1)\nif (inner.length === 0) core.setFailed('x')",
        # Methods that change the array in place, and Object.assign: not followed.
        "const a = [1, 2]\na.splice(0, 1)\nif (a.length === 2) core.setFailed('x')",
        "const a = [2, 1]\na.sort()\nif (a[0] === 2) core.setFailed('x')",
        "const a = [2, 1]\na.reverse()\nif (a[0] === 2) core.setFailed('x')",
        "const a = [0]\na.fill(1)\nif (a[0] === 0) core.setFailed('x')",
        "const o = { ok: true }\nObject.assign(o, { ok: false })\nif (o.ok) core.setFailed('x')",
        "const o = { ok: true }\nconst p = o\nObject.assign(p, { ok: false })\nif (o.ok) core.setFailed('x')",
        "const cfg = Object.assign({}, { ok: true })\nif (cfg.ok === undefined) core.setFailed('x')",
        # The arguments change the same array: the push goes into the array they changed.
        "const a = [1, 2]\na.push(a.pop())\nif (a.length === 1) core.setFailed('x')",
        "const o = { list: [1, 2] }\no.list.push(o.list.pop())\nif (o.list.length === 1) core.setFailed('x')",
        # A hole, the length, an unknown index.
        "const a = []\na[2] = 1\nif (a.length !== 3) core.setFailed('x')",
        "const a = [1, 2]\na.length = 0\nif (a.length === 2) core.setFailed('x')",
        # Spread arguments; and a value that isn't known to be an array may not have the method.
        "const a = []\na.push(...[1, 2])\nif (a.length === 1) core.setFailed('x')",
        "const u = context.payload.list\ntry { u.push(1); core.setFailed('x') } catch {}",
        "const a = [true]\na[context.payload.i] = false\nif (a[0]) core.setFailed('x')",
        # delete on what isn't the script's own.
        "delete context.actor\nif (context.actor !== undefined) core.setFailed('x')",
        "const a = [1]\ndelete a[0]\nif (a[0] === 1) core.setFailed('x')",
    ],
)
def test_array_writes_not_followed(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is False


def test_delete_of_a_name_is_not_followed():
    assert run("let x = 1\ndelete x\nif (x) core.setFailed('x')", {}, "NONE") is None


NO = "if (!ok) core.setFailed('no')"


@pytest.mark.parametrize(
    "script",
    [
        # A callback given to a call that isn't followed may run.
        "let ok = false\nawait retry('x', async () => { ok = true })\n" + NO,
        "let ok = false\nawait core.group('x', async () => { ok = true })\n" + NO,
        "let ok = false\nnew Runner(() => { ok = true })\n" + NO,
        "let ok = false\n;[1, 2].reduce((a, b) => { ok = true }, 0)\n" + NO,
        "let ok = false\nretry({ each: { run: () => { ok = true } } })\n" + NO,
        # ... through another function, and at any later time.
        "let ok = false\nconst yes = () => { ok = true }\nretry(() => yes())\n" + NO,
        "let ok = false\non('x', () => { ok = true })\nok = false\nawait later()\n" + NO,
        "let yes = () => {}\nlet ok = false\non('x', () => yes())\nyes = () => { ok = true }\n"
        "await later()\n" + NO,
        # ... and change an object it sees, also one that's put there later.
        "const l = []\nretry(() => l.push(1))\nif (l.length === 0) core.setFailed('no')",
        "let o\non('x', () => { o.ok = true })\no = { ok: false }\nconst p = o\nawait later()\n"
        "if (!p.ok) core.setFailed('no')",
        "let out = ''\nawait exec.exec('git', ['log'], { listeners: { stdout: d => { out += d } } })\n"
        "if (out === '') core.setFailed('no')",
        "let o\non('x', () => { o.ok = true })\nconst p = { ok: false }\no = p\nawait 0\n"
        "if (!p.ok) core.setFailed('no')",
        "const o = { ok: false }\nconst p = o\non('x', () => { o.ok = true })\n"
        "if (!p.ok) core.setFailed('no')",
        # A call that isn't followed may change the object it's given.
        "const o = { ok: false }\nrequire('lodash').merge(o, { ok: true })\nif (!o.ok) core.setFailed('no')",
        # An unknown list calls the callback any number of times; some/find stop at the answer.
        "let n = 0\ncontext.payload.l.forEach(() => { n++ })\nif (n < 2) core.setFailed('no')",
        "let n = 0\n;[1, 2].some(x => { n = x; return true })\nif (n === 2) core.setFailed('no')",
        "const l = [{ ok: false }]\nconst m = l.map(x => { l[0].ok = true; return x })\n"
        "if (!m[0].ok) core.setFailed('no')",
        # A function or an object read with an unknown key.
        "let ok = false\nconst f = { a: () => { ok = true } }\nf[context.payload.k]()\n" + NO,
        "const c = { ok: false }\nconst o = { a: c }\no[context.payload.k].ok = true\n"
        "if (!c.ok) core.setFailed('no')",
        # A name nothing declares (any more) throws.
        "let ok = false\ntry { zz } catch (e) { ok = true }\n" + NO,
        "let ok = false\ntry { if (zz) {} } catch (e) { ok = true }\n" + NO,
        "let ok = false\ntry { { const q = 1 } q } catch (e) { ok = true }\n" + NO,
        "let ok = false\ntry { zz.a = 1 } catch (e) { ok = true }\n" + NO,
        # A Map or a Set under another name.
        "const m = new Map()\nconst n = m\nn.set('a', 1)\nif (!m.has('a')) core.setFailed('no')",
        "const m = new Set()\nconst o = { m }\no.m.add('a')\nif (!m.has('a')) core.setFailed('no')",
        "const m = new Set()\nfunction add(s) { s.add('a') }\nadd(m)\nif (!m.has('a')) core.setFailed('no')",
        "const m = new Map()\nm.set('a', 1).set('b', 2)\nif (!m.has('b')) core.setFailed('no')",
        # An object read before a later part of the same expression writes it.
        "const o = { x: 0 }\nconst l = [o, (o.x = 1, 2)]\nif (l[0].x === 0) core.setFailed('no')",
        "const o = { x: 0 }\nconst p = { o, y: (o.x = 1) }\nif (p.o.x === 0) core.setFailed('no')",
        "const o = { x: 0 }\nconst get = (a, b) => a.x\nif (get(o, (o.x = 1)) === 0) core.setFailed('no')",
    ],
)
def test_never_fails_where_node_passes(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is False


@pytest.mark.parametrize(
    "script",
    [
        # core.group runs its function and awaits it.
        "await core.group('check', async () => {\n" + API + "  if (data.permission !== 'admin') throw 1\n})",
        "const ok = await core.group('check', async () => {\n"
        + API
        + "  return data.permission === 'admin'\n})\n"
        + NO,
        # A callback that changes nothing leaves everything known.
        "let ok = false\nconst n = [1, 2].reduce((a, b) => a + b, 0)\n" + NO,
        "let ok = false\nretry('x', () => { const y = 1; return y })\n" + NO,
        "let n = 0\n;[1, 2].some(x => { n = x; return true })\nif (n === 1) core.setFailed('no')",
        # ... and one that writes another name leaves this one.
        "let ok = false\nlet seen\nretry('x', () => { seen = true })\n" + NO,
        # A Map or a Set nothing else sees; delete, clear and size.
        "const o = { m: new Map() }\no.m.set('a', 1)\nif (o.m.get('a') === 1) core.setFailed('no')",
        "const s = new Set(['a', 'a'])\nif (s.size === 1) core.setFailed('no')",
        "const s = new Set(['a', 'b'])\ns.delete('a')\nif (!s.has('a') && s.has('b')) core.setFailed('no')",
        "const s = new Set(['a'])\ns.clear()\nif (s.size === 0) core.setFailed('no')",
        "const l = [...new Set(['a', 'a'])]\nif (l.length === 1) core.setFailed('no')",
        "const a = [1]\nconst add = (x, y) => x + y\nif (add(...a, 2) === 3) core.setFailed('no')",
        # Two people who may be the same one: each is asked about.
        "for (const username of new Set([context.actor, process.env.WHO])) {\n"
        "  if (!username) throw 1\n"
        "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel("
        "{ ...context.repo, username })\n"
        "  if (data.permission !== 'admin') throw 2\n}",
    ],
)  # fmt: skip
def test_still_followed(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


def test_output_of_a_callback_that_may_run_later():
    r = run("on('x', () => core.setOutput('a', '2'))\ncore.setOutput('a', '1')", {}, "NONE")
    assert r is not None and r.outputs == [{"a": UNKNOWN, "result": ""}]


@pytest.mark.parametrize(
    "script",
    ["on('x', () => process.exit(0))\ncore.setFailed('x')", "on('x', () => core.setOutput(name(), 1))"],
)
def test_callback_that_cannot_run_at_an_unknown_time(script):
    assert run(script, {}, "NONE") is None


DOUBLED = "let x = [1]\n" + "x = [x, x]\n" * 30


def test_a_script_that_takes_too_long_is_given_up_on(monkeypatch):
    script = "for (let i = 0; i < 5; i++) {}"
    assert run(script, {}, "NONE") is not None
    monkeypatch.setattr("workflow_guard.jscript._MAX_WORK", 10)
    assert run(script, {}, "NONE") is None


@pytest.mark.parametrize(
    "script",
    [
        # A regex after =>, a comparison or an operator (before, the script was given up on).
        "const l = ['a'].filter(x => /^\\s*[/]\\\\/i.test(x))\ncore.setFailed('no')",
        "const same = context.actor === /x/.source\ncore.setFailed('no')",
        "const s = 'a' + /[\"'`]/g.source\ncore.setFailed('no')",
        # ... and a / that divides.
        "let i = 4\nconst o = { in: 6 }\nconst a = i++ / 2, b = o.in / 3, c = (i) / 2\ncore.setFailed('/')",
        "let a = 4, g = 2\na = a\n/2/g\ncore.setFailed('no')",
    ],
)
def test_regex_or_division(script):
    r = run(script, {}, "NONE")
    assert r is not None and r.fails is True


@pytest.mark.parametrize(
    "script",
    [
        "let x = []\n" + "x = [x]\n" * 1500 + "return x",
        "const a = 0x" + "f" * 300,
        "foo(" + "(1)," * 8000 + "1)",
        "const a = []\n" + "a.push(1)\n" * 5000,
        "let x = [1]\n" + "x = [x, x]\n" * 30 + "return x",
        "let x = [1]\n" + "x = [...x, ...x]\n" * 40,
        DOUBLED + "while (context.payload.flag) x = [x, x]",
        DOUBLED + "await Promise.all([Promise.reject(x), Promise.reject([x, x])]).catch(() => 1)",
        DOUBLED + "context.payload.list.map(() => { x = [...x, x, x] })",
        "let g\nlet b = [1, 2]\ncontext.payload.list.map(() => { g = b.forEach(() => {\n"
        "b = [...b, (g ||= b, b)]; return [1, b] }) })",
        "let s = 'ab'\n" + "s += s\n" * 60 + "return s",
        "(" * 5000,
    ],
    ids=[
        "nested",
        "hex",
        "arguments",
        "push",
        "shared",
        "spread",
        "loop",
        "reasons",
        "callback",
        "nested callbacks",
        "text",
        "parentheses",
    ],
)
def test_a_script_made_to_stall_or_crash_ends_soon(script):
    start = time.process_time()
    r = run(script, {}, "NONE")
    assert r is None or not r.fails
    assert time.process_time() - start < 15  # (about 2 s at most here)


SWITCH = "switch (data.permission) {\n"


@pytest.mark.parametrize(
    "script",
    [
        API + SWITCH + "  case 'admin':\n  case 'write':\n    break\n  default:\n    core.setFailed('no')\n}",
        API + SWITCH + "  default:\n    throw new Error('no')\n  case 'admin':\n  case 'write':\n}",
        API + SWITCH + "  case 'admin': { return }\n  case 'none':\n  case 'read': core.setFailed('no')\n}",
        API + "let ok\nswitch (true) {\n  case data.permission === 'admin': ok = true; break\n"
        "  case ['maintain', 'write'].includes(data.role_name): ok = true; break\n  default: ok = false\n}\n"
        "if (!ok) core.setFailed('no')",
        API + "const can = (level) => { switch (level) { case 'admin': return true } return false }\n"
        "if (!can(data.permission)) core.setFailed('no')",
    ],
)
def test_a_switch_that_stops_a_stranger(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # nothing after the switch acts on the answer
        API + SWITCH + "  case 'admin': core.info('hi'); break\n}",
        # 'read' is let through
        API + SWITCH + "  case 'none': core.setFailed('no'); break\n  case 'read': break\n"
        "  default: core.setFailed('no')\n}",
        # a missing break: the no is only for admins and writers
        API + SWITCH + "  case 'admin': case 'write': core.setFailed('busy'); break\n  default:\n}",
    ],
)
def test_a_switch_that_lets_a_stranger_through(script):
    r = result(script)
    assert r is not None
    assert (r.fails, r.asked) == (False, True)


ITERATE = "for await (const page of github.paginate.iterator(github.rest.issues.listComments, {})) {"


def test_an_awaited_loop_may_throw_in_any_round():
    r = result(
        "const pages = github.paginate.iterator(github.rest.issues.listComments, {})\nlet ok = false\n"
        "try {\nfor await (const page of pages) core.info('x')\n} catch { ok = true }\n"
        "if (!ok) core.setFailed('no')"
    )
    assert r is not None and r.fails is False


def test_a_check_after_an_awaited_loop_still_stops_a_stranger():
    r = result(
        API + "let seen = 0\n" + ITERATE + " seen += page.data.length }\n"
        "if (data.permission !== 'admin') core.setFailed('no')"
    )
    assert r is not None
    assert (r.fails, r.asked) == (True, True)


def test_a_required_file_with_a_shared_value_ends_soon():
    files = {"a.js": DOUBLED + "exports.f = () => 1\nexports.x = x"}
    start = time.process_time()
    r = run("const m = require('./a.js')\nm.f()\ncore.setFailed('no')", {}, "NONE", read=files.get)
    assert r is not None and r.fails
    assert time.process_time() - start < 15


def test_two_equal_reasons_are_one():
    r = result(
        "let no = false\ntry { await Promise.all([Promise.reject({ s: 1 }), Promise.reject({ s: 1 })]) }\n"
        "catch (e) { no = e.s === 1 }\nif (no) core.setFailed('no')"
    )
    assert r is not None and r.fails


@pytest.mark.parametrize(
    "script",
    [
        # what Octokit gives without a promise
        "const labels = []\n" + ITERATE + " labels.push(...page.data) }\n"
        "if (labels.length === 0) core.setFailed('no labels')",
        "const pages = github.paginate.iterator(github.rest.issues.listComments, {})\n"
        "if (!pages.next) core.setFailed('no')",
        "const o = github.rest.issues.get.endpoint({})\nif (!o.url) core.setFailed('no')",
        "const o = github.request.endpoint('GET /')\nif (!o.url) core.setFailed('no')",
        "const o = github.custom({})\nif (!o.url) core.setFailed('no')",
        "const r = github.request.defaults({})\nif (!r.endpoint) core.setFailed('no')",
    ],
)
def test_an_octokit_call_that_gives_no_promise(script):
    r = result(script)
    assert r is not None and r.fails is False


@pytest.mark.parametrize(
    "call",
    [
        "github.rest.issues.get({})",
        "github.issues.listComments({})",
        "github.request('GET /')",
        "github.graphql('query')",
        "github.paginate(github.rest.issues.listComments, {})",
    ],
)
def test_an_octokit_call_that_gives_a_promise(call):
    r = result(f"const answer = {call}\nif (!answer.data) core.setFailed('no await')")
    assert r is not None and r.fails is True


def test_paths_that_differ_only_in_what_is_shared_stay_apart():
    """On one path ``b`` is ``a`` itself, on the other an equal object of its own: only the first
    write is seen through ``a``. Comparing the values alone would drop one of the two."""
    script = """
    const a = { ok: true }
    let b = a
    if (Math.random() > 0.5) { b = { ok: true } }
    b.ok = false
    if (a.ok) { core.setFailed('no') }
    """
    assert result(script).fails is False
    assert result(script.replace("a.ok) {", "!a.ok) {")).fails is False


def test_names_that_are_the_same_on_every_path_are_not_compared(monkeypatch):
    """Each ``if`` compares two paths: by the one name they differ in, not by all of them."""
    looked = []
    original = jscript._shape
    monkeypatch.setattr(jscript, "_shape", lambda value, seen: (looked.append(1), original(value, seen))[1])

    def work(names):
        looked.clear()
        lines = [f"const n{i} = {i}" for i in range(names)]
        lines += [f"let x{i} = 0; if (Math.random() > 0.5) {{ x{i} = 1 }}" for i in range(4)]
        assert result("\n".join([*lines, "core.setFailed('no')"])).fails
        return len(looked)

    assert work(60) == work(10)
