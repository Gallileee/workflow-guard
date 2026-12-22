"""github-script checks in a file of the repository: ``require('./.github/scripts/check.js')``."""

import pytest

from workflow_guard import rules
from workflow_guard.conditions import UNTRUSTED_ASSOCIATIONS
from workflow_guard.jscript import run
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow

ASK = (
    "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({\n"
    "    ...context.repo,\n"
    "    username: context.actor,\n"
    "  })\n"
)
FAILS = (
    "module.exports = async ({ github, context, core }) => {\n"
    + ASK
    + ("  if (!['admin', 'write'].includes(data.permission)) core.setFailed('no')\n}\n")
)
LETS_READ = (
    "module.exports = async ({ github, context, core }) => {\n"
    + ASK
    + ("  if (data.permission === 'none') core.setFailed('no')\n}\n")
)
CALL = "const check = require('./.github/scripts/check.js')\nawait check({ github, context, core })\n"


def js(script: str, files: dict[str, str]):
    """The result for every association that can't write (they must agree)."""
    results = {repr(run(script, {}, a, "json", files.get)) for a in UNTRUSTED_ASSOCIATIONS}
    assert len(results) == 1
    return run(script, {}, "NONE", "json", files.get)


def decided(script: str, files: dict[str, str]) -> tuple[bool, bool]:
    r = js(script, files)
    assert r is not None
    return r.fails, r.asked


# --- jscript: what require() gives ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("script", "path", "text"),
    [
        (CALL, ".github/scripts/check.js", FAILS),
        # Without the extension, .js is tried.
        (
            "const check = require('./.github/scripts/check')\nawait check({ github, context, core })",
            ".github/scripts/check.js",
            FAILS,
        ),
        # Called where it's required.
        (
            "await require('./.github/scripts/check.js')({ github, context, core })",
            ".github/scripts/check.js",
            FAILS,
        ),
        ("return require('./ci/check.cjs')({ github, context, core })", "ci/check.cjs", FAILS),
        # The workspace written out.
        (
            "const check = require(`${process.env.GITHUB_WORKSPACE}/.github/scripts/check.js`)\n"
            "await check({ github, context, core })",
            ".github/scripts/check.js",
            FAILS,
        ),
        # An object of functions.
        (
            "const { check } = require('./.github/scripts/check.js')\nawait check({ github, context, core })",
            ".github/scripts/check.js",
            "async function check({ github, context, core }) {\n"
            + ASK
            + "  if (data.permission !== 'admin') throw new Error('no')\n}\nmodule.exports = { check }\n",
        ),
        (
            "const lib = require('./.github/scripts/check.js')\nawait lib.check({ github, context, core })",
            ".github/scripts/check.js",
            "exports.check = async ({ github, context, core }) => {\n"
            + ASK
            + "  if (data.permission !== 'admin') core.setFailed('no')\n}\n",
        ),
        (
            "const { check } = require('./.github/scripts/check.js')\nawait check({ github, context, core })",
            ".github/scripts/check.js",
            "module.exports.check = async function ({ github, context, core }) {\n"
            + ASK
            + "  if (data.permission !== 'admin') core.setFailed('no')\n}\n",
        ),
        # A helper of the file, and a package it uses.
        (
            CALL,
            ".github/scripts/check.js",
            "const path = require('path')\nconst ALLOWED = ['admin', 'write']\n"
            "function allowed(p) { return ALLOWED.includes(p) }\n"
            "module.exports = async ({ github, context, core }) => {\n"
            + ASK
            + "  if (!allowed(data.permission)) core.setFailed('no')\n}\n",
        ),
        # The answer handled through a promise kept in a name inside the file.
        (
            CALL,
            ".github/scripts/check.js",
            "module.exports = async ({ github, context, core }) => {\n"
            "  const p = github.rest.repos.getCollaboratorPermissionLevel({\n"
            "    ...context.repo, username: context.actor })\n"
            "  const r = await p.catch(() => null)\n"
            "  if (!r || r.data.permission !== 'admin') core.setFailed('no')\n}\n",
        ),
    ],
)
def test_a_required_check_that_fails_on_a_no(script, path, text):
    assert decided(script, {path: text}) == (True, True)


def test_a_required_check_that_lets_read_through():
    assert decided(CALL, {".github/scripts/check.js": LETS_READ}) == (False, True)


def test_a_file_requires_from_its_own_folder():
    files = {
        ".github/scripts/check.js": "const { level } = require('./lib/level')\n"
        "module.exports = async ({ github, context, core }) => {\n"
        "  if (!['admin', 'write'].includes(await level(github, context))) core.setFailed('no')\n}\n",
        ".github/scripts/lib/level.js": "exports.level = async (github, context) => {\n"
        + ASK
        + "  return data.permission\n}\n",
    }
    assert decided(CALL, files) == (True, True)


def test_a_require_inside_the_exported_function_uses_the_files_folder():
    files = {
        ".github/scripts/check.js": "module.exports = async ({ github, context, core }) => {\n"
        "  const ok = await require('./ok.js')(github, context)\n"
        "  if (!ok) core.setFailed('no')\n}\n",
        ".github/scripts/ok.js": "module.exports = async (github, context) => {\n"
        + ASK
        + "  return data.permission === 'admin'\n}\n",
    }
    assert decided(CALL, files) == (True, True)


def test_the_files_names_dont_leak_into_the_script():
    # `allowed` is the file's; in the workflow's script it's an unknown global, so the call may
    # throw and the check goes both ways: not a decided "fails".
    files = {
        ".github/scripts/check.js": "const allowed = ['admin']\nmodule.exports = async () => {}\n",
    }
    script = (
        "require('./.github/scripts/check.js')\n"
        "const { data } = await github.rest.repos.getCollaboratorPermissionLevel({...context.repo,"
        " username: context.actor})\n"
        "if (!allowed.includes(data.permission)) core.setFailed('no')\n"
    )
    r = js(script, files)
    assert r is not None
    assert r.fails is False


def test_the_scripts_names_dont_shadow_the_files():
    files = {
        ".github/scripts/check.js": "const ALLOWED = ['admin']\n"
        "module.exports = async ({ github, context, core }) => {\n"
        + ASK
        + "  if (!ALLOWED.includes(data.permission)) core.setFailed('no')\n}\n",
    }
    script = "const ALLOWED = ['admin', 'read', 'none']\n" + CALL
    assert decided(script, files) == (True, True)
    # ...and the script's own name is back afterwards.
    script += "if (ALLOWED.length !== 3) core.setFailed('x')\n"
    assert decided(script, files) == (True, True)


@pytest.mark.parametrize(
    "script",
    [
        # Not in the repository: an unknown call, as before.
        "const check = require('./.github/scripts/missing.js')\nawait check({ github, context, core })",
        # Out of the repository.
        "const check = require('../outside.js')\nawait check({ github, context, core })",
        # A package.
        "const check = require('check')\nawait check({ github, context, core })",
    ],
)
def test_files_not_followed_are_unknown(script):
    files = {"../outside.js": FAILS, "outside.js": FAILS, "check": FAILS, "check.js": FAILS}
    r = js(script, files)
    assert r is not None
    assert (r.fails, r.asked) == (False, False)


def test_a_require_cycle_is_not_followed():
    files = {
        ".github/scripts/check.js": "const b = require('./b.js')\nmodule.exports = async () => {}\n",
        ".github/scripts/b.js": "const a = require('./check.js')\nmodule.exports = 1\n",
    }
    assert js(CALL, files) is None


def test_a_file_that_doesnt_parse_is_not_followed():
    assert js(CALL, {".github/scripts/check.js": "module.exports = class {}"}) is None


def test_without_a_reader_require_is_unknown():
    r = run(CALL, {}, "NONE", "json")
    assert r is not None
    assert (r.fails, r.asked) == (False, False)


def test_exports_is_read_back():
    files = {
        ".github/scripts/check.js": "module.exports = { level: 'admin' }\nmodule.exports.extra = 1\n",
    }
    script = (
        "const lib = require('./.github/scripts/check.js')\n"
        "if (lib.level !== 'admin' || lib.extra !== 1) core.setFailed('x')\n"
    )
    assert js(script, files).fails is False
    assert js(script.replace("'admin' ||", "'write' ||"), files).fails is True


# --- WG010: the files come from the repository ---------------------------------------------------

WORKFLOW = """\
on:
  issue_comment:
    types: [created]
permissions: {{}}
jobs:
  test:
    runs-on: x
    steps:
      - uses: actions/checkout@{sha}
      - uses: actions/github-script@{sha}
        with:
          script: |
            const check = require('./.github/scripts/{name}')
            await check({{ github, context, core }})
      - uses: actions/checkout@{sha}
        with:
          ref: refs/pull/${{{{ github.event.issue.number }}}}/head
          persist-credentials: false
"""


def wg010_in(tmp_path, name: str, text: str | None):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "scripts").mkdir()
    if text is not None:
        (tmp_path / ".github" / "scripts" / "check.js").write_text(text, encoding="utf-8")
    wf = tmp_path / ".github" / "workflows" / "x.yml"
    wf.write_text(WORKFLOW.format(sha="a" * 40, name=name), encoding="utf-8")
    found = check(Workflow.parse(wf.read_text(encoding="utf-8"), str(wf)))
    return [f for f in found if f.rule_id == "WG010"]


def test_wg010_follows_a_check_in_the_repository(tmp_path):
    assert wg010_in(tmp_path, "check.js", FAILS) == []


def test_wg010_reports_a_check_in_the_repository_that_lets_read_through(tmp_path):
    found = wg010_in(tmp_path, "check.js", LETS_READ)
    assert len(found) == 1
    assert "asks for the commenter's permission but doesn't fail on a no" in found[0].message


def test_wg010_without_the_file_reports(tmp_path):
    assert len(wg010_in(tmp_path, "check.js", None)) == 1


def test_wg010_never_reads_out_of_the_repository(tmp_path):
    (tmp_path / "outside.js").write_text(FAILS, encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    assert len(wg010_in(repo, "../../../outside.js", None)) == 1


def test_wg010_follows_a_helper_that_only_reports(tmp_path):
    # The shape of a real helper: it writes should_run, and the checkout waits for 'true'.
    text = WORKFLOW.replace(
        "      - uses: actions/github-script", "      - id: check\n        uses: actions/github-script"
    ).replace(
        "persist-credentials: false",
        "persist-credentials: false\n        if: steps.check.outputs.should_run == 'true'",
    )
    helper = (
        "module.exports = async ({ github, context, core }) => {\n"
        "  const login = context.payload.comment.user.login\n"
        "  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({\n"
        "    ...context.repo, username: login })\n"
        "  core.setOutput('should_run', ['admin', 'write'].includes(data.permission).toString())\n}\n"
    )
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "scripts").mkdir()
    (tmp_path / ".github" / "scripts" / "check.js").write_text(helper, encoding="utf-8")
    wf = tmp_path / ".github" / "workflows" / "x.yml"
    wf.write_text(text.format(sha="a" * 40, name="check.js"), encoding="utf-8")
    found = [
        f for f in check(Workflow.parse(wf.read_text(encoding="utf-8"), str(wf))) if f.rule_id == "WG010"
    ]
    assert found == []
    # The same helper with a weak answer is reported.
    (tmp_path / ".github" / "scripts" / "check.js").write_text(
        helper.replace("'write'", "'read'"), encoding="utf-8"
    )
    rules._repo_file.cache_clear()
    rules._js_run.cache_clear()
    rules._required_files.cache_clear()
    found = [
        f for f in check(Workflow.parse(wf.read_text(encoding="utf-8"), str(wf))) if f.rule_id == "WG010"
    ]
    assert len(found) == 1


def test_repo_file_stays_in_the_repository(tmp_path):
    (tmp_path / "outside.js").write_text("x", encoding="utf-8")
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "in.js").write_text("y", encoding="utf-8")
    assert rules._repo_file(str(tmp_path / "repo"), "in.js") == "y"
    assert rules._repo_file(str(tmp_path / "repo"), "../outside.js") is None
    assert rules._repo_file(str(tmp_path / "repo"), "missing.js") is None


def test_the_files_names_are_gone_after_a_call():
    files = {".github/scripts/check.js": "const allowed = ['admin']\nmodule.exports = async () => {}\n"}
    script = (
        CALL + "const { data } = await github.rest.repos.getCollaboratorPermissionLevel({...context.repo,"
        " username: context.actor})\n"
        "if (!allowed.includes(data.permission)) core.setFailed('no')\n"
    )
    assert js(script, files).fails is False


def test_github_passed_on_keeps_a_promise_in_a_name():
    # The null from .catch lets the stranger through: not a check.
    files = {
        ".github/scripts/check.js": "module.exports = async ({ github, context, core }) => {\n"
        "  const p = github.rest.repos.getCollaboratorPermissionLevel({\n"
        "    ...context.repo, username: context.actor })\n"
        "  const r = await p.catch(() => null)\n"
        "  if (r && r.data.permission !== 'admin') core.setFailed('no')\n}\n",
    }
    assert decided(CALL, files) == (False, True)


def test_a_method_of_a_required_object_rejects_where_it_throws():
    files = {
        ".github/scripts/check.js": "exports.check = async ({ github, context }) => {\n"
        + ASK
        + "  if (data.permission !== 'admin') throw new Error('no')\n}\n",
    }
    script = (
        "const lib = require('./.github/scripts/check.js')\n"
        "await lib.check({ github, context }).catch(() => core.setFailed('no'))\n"
    )
    assert decided(script, files) == (True, True)


def test_module_exports_is_read_in_the_file():
    files = {
        ".github/scripts/check.js": "module.exports = { a: 1 }\nmodule.exports.b = module.exports.a + 1\n"
    }
    script = "const lib = require('./.github/scripts/check.js')\nif (lib.b !== 2) core.setFailed('x')\n"
    assert js(script, files).fails is False


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # The file's state is shared by its functions: a write to it isn't followed (the
        # step doesn't fail in JavaScript; a write to a copy would leave `check` seeing false).
        ("const lib = require('./.github/scripts/state.js')\nlib.mark()\n"
         "if (!lib.check()) core.setFailed('x')\n", False),
        # An object of the function's own is written as any other.
        ("const lib = require('./.github/scripts/state.js')\n"
         "if (lib.fresh().ok === true) core.setFailed('x')\n", True),
    ],
)  # fmt: skip
def test_writes_in_a_required_file(script, fails):
    files = {
        ".github/scripts/state.js": "const state = { ok: false }\n"
        "exports.mark = () => { state.ok = true }\n"
        "exports.check = () => state.ok\n"
        "exports.fresh = () => { const o = { ok: false }; o.ok = true; return o }\n"
    }
    r = js(script, files)
    assert r is not None and r.fails is fails


def test_a_throw_elsewhere_in_a_required_file_is_no_check(tmp_path):
    # The script runs nothing that asks; the file has the API and a throw in an unused helper.
    utils = (
        "exports.level = async (github, context) => (await github.rest.repos"
        ".getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })).data.permission\n"
        "exports.parse = (s) => { if (!s) throw new Error('empty'); return s }\n"
        "exports.run = async () => {}\n"
    )
    assert len(wg010_in(tmp_path, "check.js", utils.replace("exports.run =", "module.exports.x ="))) == 1


def test_an_unknown_github_of_the_script_keeps_its_promise():
    script = (
        "const github = getOctokit(process.env.TOKEN)\n"
        "const p = github.rest.repos.getCollaboratorPermissionLevel({\n"
        "  ...context.repo, username: context.actor })\n"
        "const r = await p.catch(() => null)\n"
        "if (r && r.data.permission !== 'admin') core.setFailed('no')\n"
    )
    assert decided(script, {}) == (False, True)


STATEFUL = {
    "s.js": "let n = 0\nexports.up = () => ++n\nexports.get = () => n\n",
    "user.js": "const s = require('./s.js')\nexports.up = () => s.up()\n",
    "eager.js": "require('./s.js').up()\nexports.x = 1\n",
    "late.js": "exports.set = () => { exports.flag = true }\n",
    "swap.js": "exports.swap = () => { module.exports = { on: true } }\n",
    "either.js": "let ok = false\nif (process.env.FORCE) ok = true\nfunction get() { return ok }\n"
    "module.exports = { get }\n",
    "names.js": "const level = 'file'\nexports.level = () => level\nexports.call = f => f()\n",
}


@pytest.mark.parametrize(
    ("script", "fails"),
    [
        # What a file's functions write to the file's names stays, for every require of it.
        ("const s = require('./s.js')\ns.up()\nif (s.up() === 2) core.setFailed('x')", True),
        ("require('./s.js').up()\nif (require('./s.js').get() === 1) core.setFailed('x')", True),
        (
            "const u = require('./user.js')\nu.up()\nif (require('./s.js').get() === 1) core.setFailed('x')",
            True,
        ),
        # The object a file exports is the same one for every require.
        (
            "const s = require('./s.js')\ns.get = () => 'new'\n"
            "if (require('./s.js').get() === 0) core.setFailed('x')",
            False,
        ),
        # A name that depends on the path the file took is unknown.
        ("if (!require('./either.js').get()) core.setFailed('x')", False),
        ("if (require('./either.js').get()) core.setFailed('x')", False),
        # A callback of the script keeps the script's names inside the file's function.
        (
            "const { call } = require('./names.js')\nconst level = 'script'\n"
            "if (call(() => level) === 'script') core.setFailed('x')",
            True,
        ),
    ],
)
def test_state_in_a_required_file(script, fails):
    r = js(script, STATEFUL)
    assert r is not None and r.fails is fails


@pytest.mark.parametrize(
    "script",
    [
        # An export written after the file loaded, a file that changes another one's state while
        # it loads, or that would load after that state changed.
        "const l = require('./late.js')\nl.set()\nif (!l.flag) core.setFailed('x')",
        "require('./swap.js').swap()\nif (!require('./swap.js').on) core.setFailed('x')",
        "require('./eager.js')\nif (require('./s.js').get() === 0) core.setFailed('x')",
        "require('./s.js').up()\nrequire('./user.js').up()",
    ],
)
def test_state_in_a_required_file_not_followed(script):
    assert js(script, STATEFUL) is None
