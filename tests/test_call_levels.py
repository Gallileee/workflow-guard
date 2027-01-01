"""Files that call each other twice a level: 2^levels ways through a few small files. Each answer is
worked out once, and is still the one of the call that asks.

The tests count what is worked out and stop at a limit, so they fail fast instead of hanging."""

from itertools import permutations

import pytest

from workflow_guard import permissions, taint
from workflow_guard.calls import link_local_calls
from workflow_guard.permissions import needs_of, text_of
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow

LEVELS = 40
TITLE = "${{ github.event.issue.title }}"


@pytest.fixture
def limit(monkeypatch):
    def count(owner, name, most):
        real, calls = getattr(owner, name), []

        def counted(*args, **kwargs):
            calls.append(1)
            assert len(calls) <= most, f"{name} ran more than {most} times"
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, counted)
        return calls

    return count


def linked(files):
    """The files by name: ``w*`` are workflows, the others actions."""
    parsed = {
        name: Workflow.parse(
            text, f".github/workflows/{name}.yml" if name[0] == "w" else f".github/actions/{name}/action.yml"
        )
        for name, text in files.items()
    }
    link_local_calls(list(parsed.values()))
    return parsed


def calling(*names, on="workflow_call"):
    jobs = "".join(f"  j{i}:\n    uses: ./.github/workflows/{name}.yml\n" for i, name in enumerate(names))
    return f"on: {on}\njobs:\n{jobs}"


def job(*steps, on="workflow_call"):
    body = "".join(f"      - {step}\n" for step in steps)
    return f"on: {on}\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n{body}"


def action(*steps, output="", inputs="{x: {}}"):
    body = "".join(f"    - {step}\n" for step in steps)
    declared = f"outputs:\n  o:\n    value: {output}\n" if output else ""
    return f"inputs: {inputs}\n{declared}runs:\n  using: composite\n  steps:\n{body}"


def use(name, step_id="s", x=""):
    given = f", with: {{x: '{x}'}}" if x else ""
    return f"{{uses: ./.github/actions/{name}, id: {step_id}{given}}}"


def with_env(step, token):
    return f"{step[:-1]}, env: {{GH_TOKEN: '{token}'}}}}"


def messages(wf, rule_id):
    return [f.message for f in check(wf) if f.rule_id == rule_id]


# --- what a job needs ---


def test_called_workflows_are_read_once(limit):
    release = job("uses: actions/checkout@v4", "uses: softprops/action-gh-release@v2")
    files = {f"w{i}": calling(f"w{i + 1}", f"w{i + 1}") for i in range(LEVELS)} | {f"w{LEVELS}": release}
    limit(permissions, "needs_of", 10 * LEVELS)
    wfs = linked(files)
    for wf in wfs.values():
        (advice,) = (f.advice for f in check(wf) if f.rule_id == "WG002")
        assert "need contents: write" in advice or "needs contents: write" in advice
    assert needs_of(wfs["w0"], "j0").why["contents"] == (4, "./.github/workflows/w1.yml")


def test_everybody_calls_everybody(limit):
    names = [f"w{i}" for i in range(20)]
    limit(permissions, "needs_of", 5_000)
    for name, wf in linked({n: calling(*(m for m in names if m != n)) for n in names}).items():
        (advice,) = (f.advice for f in check(wf) if f.rule_id == "WG002")
        assert "can't be worked out" in advice, name


def test_a_loop_of_calls_is_unknown_wherever_it_is_entered():
    wfs = linked(
        {
            "w0": calling("w1", "w2", "w3", on="push"),
            "w1": calling("w3", "w2"),
            "w2": calling("w3", "w1"),
            "w3": job("uses: actions/checkout@v4"),
        }
    )
    for name, job_id in (("w0", "j0"), ("w0", "j1"), ("w1", "j1"), ("w2", "j1")):
        assert "isn't known" in needs_of(wfs[name], job_id).unknown[0][1]
    for name, job_id in (("w0", "j2"), ("w1", "j0"), ("w2", "j0")):
        found = needs_of(wfs[name], job_id)
        assert not found.unknown and text_of(found.scopes) == "contents: read"


def test_local_actions_are_followed_once_for_the_needs(limit):
    files = {f"a{i}": action(use(f"a{i + 1}"), use(f"a{i + 1}")) for i in range(LEVELS)}
    files[f"a{LEVELS}"] = action("{run: git push, shell: bash}")
    files["w"] = job("uses: actions/checkout@v4", use("a0"), on="push")
    limit(taint.Tracker, "__init__", 20 * LEVELS)
    limit(permissions, "_local", 10 * LEVELS)
    found = needs_of(linked(files)["w"], "a")
    assert not found.unknown and text_of(found.scopes) == "contents: write"


@pytest.mark.parametrize("name", ["w0", "w1", "w2"])
def test_what_is_said_about_a_loop_does_not_depend_on_who_asked_before(name):
    files = {"w0": calling("w1", "w2", on="push"), "w1": calling("w2"), "w2": calling("w1")}
    alone = needs_of(linked(files)[name], "j0").unknown[0]
    for order in permutations(files):
        wfs = linked(files)
        for other in order:
            needs_of(wfs[other], "j0")
        assert needs_of(wfs[name], "j0").unknown[0] == alone


TOKEN = "${{ github.token }}"
PUSH = "{run: git push, shell: bash}"
COMMENT = "{run: gh issue comment 1 -b hi, shell: bash}"
GIVEN = "{run: gh issue comment 1 -b hi, shell: bash, env: {GH_TOKEN: '${{ inputs.x }}'}}"


@pytest.mark.parametrize(
    ("inner", "steps", "scope"),
    [
        (PUSH, [use("in"), "uses: actions/checkout@v4", use("in")], "contents"),
        (
            COMMENT,
            [use("in"), f"{{run: 'gh auth login --with-token <<< {TOKEN}', shell: bash}}", use("in")],
            "issues",
        ),
        (COMMENT, [use("in"), with_env(use("in"), TOKEN)], "issues"),
        (COMMENT, [with_env(use("in"), "none"), with_env(use("in"), TOKEN)], "issues"),
        (GIVEN, [use("in"), use("in", x=TOKEN)], "issues"),
    ],
)
def test_the_same_action_again_with_more_to_see(inner, steps, scope):
    """Both calls are in an action, so they are on one line for the workflow."""
    files = {"in": action(inner), "w": job(use("out"), on="push")}
    before = needs_of(linked(files | {"out": action(*steps[:-1])})["w"], "a")
    after = needs_of(linked(files | {"out": action(*steps)})["w"], "a")
    assert before.scopes.get(scope) != "write" and after.scopes[scope] == "write", after.unknown


# --- untrusted text in outputs ---


def passing(levels, last):
    """Actions that hand their input down through two calls and back up as their output."""
    both = "${{ steps.p.outputs.o }}${{ steps.q.outputs.o }}"
    files = {
        f"a{i}": action(
            use(f"a{i + 1}", "p", "${{ inputs.x }}"), use(f"a{i + 1}", "q", "${{ inputs.x }}"), output=both
        )
        for i in range(levels)
    }
    return files | {f"a{levels}": last}


def test_outputs_of_local_actions_are_followed_once(limit):
    files = passing(LEVELS, action("{run: 'true', shell: bash}", output="${{ inputs.x }}"))
    files["w"] = job(use("a0", x=TITLE), "run: echo ${{ steps.s.outputs.o }}", on="issues")
    limit(taint.Tracker, "__init__", 20 * LEVELS)
    limit(permissions, "_local", 10 * LEVELS)
    (message,) = messages(linked(files)["w"], "WG004")
    assert message.count("with.x in ") == message.count("outputs.o of ") == LEVELS + 1


def test_each_call_tells_its_own_way():
    echo = action("{run: 'true', shell: bash}", output="${{ inputs.x }}")
    steps = [
        use("echo", "one", TITLE),
        use("echo", "two", "${{ github.head_ref }}"),
        use("echo", "three", "fixed"),
        "run: echo ${{ steps.one.outputs.o }}",
        "run: echo ${{ steps.two.outputs.o }}",
        "run: echo ${{ steps.three.outputs.o }}",
    ]
    one, two = messages(linked({"echo": echo, "w": job(*steps, on="issues")})["w"], "WG004")
    assert "github.event.issue.title" in one and "w.yml:6" in one and "steps.one.outputs.o" in one
    assert "github.head_ref" in two and "w.yml:7" in two and "steps.two.outputs.o" in two


@pytest.mark.parametrize("order", list(permutations(["a", "b", "c", "w"])))
def test_a_loop_cut_in_one_place_is_not_the_answer_for_another(order):
    """Inside ``a``, the others can't go back to it, so their output is clean there and only there."""
    files = {
        "a": action(use("b"), output=TITLE),
        "b": action(use("c"), output="${{ steps.s.outputs.o }}"),
        "c": action(use("a"), output="${{ steps.s.outputs.o }}"),
        "w": job(use("a", "one"), use("b", "two"), "run: echo ${{ steps.two.outputs.o }}", on="issues"),
    }
    (message,) = messages(linked({name: files[name] for name in order})["w"], "WG004")
    assert "steps.two.outputs.o" in message
