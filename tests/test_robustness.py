"""One file must not stop the check of the others: neither what it contains, nor a character the
output can't show."""

import io
import json
import os
import sys

import pytest

from workflow_guard import cli
from workflow_guard.cli import run
from workflow_guard.model import Finding, Severity
from workflow_guard.rules import check
from workflow_guard.sarif import to_sarif
from workflow_guard.workflow import Workflow

HEAD = "on: push\npermissions: {}\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
SURROGATE = HEAD + '      - uses: "x/y@\\ud800"\n'
CZECH = HEAD + "      - uses: x/y@větev-→\n"
GOOD = HEAD + "      - uses: x/other@v1\n"


def repo_with(tmp_path, monkeypatch, **files):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / f"{name}.yml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def call(*args, encoding="utf-8"):
    """Like a real console: a strict text stream over bytes."""
    out = io.TextIOWrapper(io.BytesIO(), encoding=encoding, newline="")
    err = io.TextIOWrapper(io.BytesIO(), encoding=encoding, newline="")
    code = run(list(args), out, err)
    texts = []
    for stream in (out, err):
        stream.flush()
        texts.append(stream.buffer.getvalue().decode(encoding))
    return code, *texts


@pytest.mark.parametrize("encoding", ["utf-8", "cp1250", "cp1252", "ascii"])
@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github"])
@pytest.mark.parametrize("text", [SURROGATE, CZECH])
def test_every_format_on_every_console(tmp_path, monkeypatch, fmt, encoding, text):
    repo_with(tmp_path, monkeypatch, a=text, b=GOOD)
    code, out, err = call("--format", fmt, encoding=encoding)
    assert code == 1
    assert "x/other@v1" in out  # the other file's finding
    if fmt in ("json", "sarif"):
        json.loads(out)
    else:
        assert "2 finding(s) in 2 file(s)" in err


@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github"])
def test_output_file_with_a_lone_surrogate(tmp_path, monkeypatch, fmt):
    repo_with(tmp_path, monkeypatch, a=SURROGATE, b=GOOD)
    code, _, _ = call("--format", fmt, "--output", "report")
    assert code == 1
    report = (tmp_path / "report").read_text(encoding="utf-8")
    assert "x/other@v1" in report
    if fmt in ("json", "sarif"):
        # Strict JSON parsers refuse half a character, also as an escape.
        json.dumps(json.loads(report), ensure_ascii=False).encode("utf-8")


def test_what_is_shown_for_a_character_that_cannot_be(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=SURROGATE)
    assert r"'x/y@\ud800'" in call()[1]
    data = json.loads(call("--format", "json")[1])
    assert r"'x/y@\ud800'" in data["findings"][0]["message"]


def test_a_character_the_console_has_is_not_escaped(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=CZECH)
    assert "větev-→" in call()[1]
    assert r"větev-\u2192" in call(encoding="cp1250")[1]


def test_two_halves_written_apart_are_one_character(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=HEAD + '      - uses: "x/y@\\ud83d\\ude00"\n')
    assert "x/y@\U0001f600" in call()[1]


def test_a_value_cannot_start_a_new_line_in_the_text_output(tmp_path, monkeypatch):
    """In a GitHub Actions log such a line could be a command (``::add-mask::``)."""
    text = HEAD.replace("jobs:\n  a:", 'jobs:\n  "a\\n::add-mask::x\\e[2J":').replace("permissions: {}\n", "")
    repo_with(tmp_path, monkeypatch, a=text + "      - run: echo hi\n")
    _, out, _ = call()
    assert len(out.splitlines()) == 1
    assert r"a\x0a::add-mask::x\x1b[2J" in out


def test_baseline_with_a_lone_surrogate(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=SURROGATE)
    assert call("--write-baseline", encoding="cp1250")[0] == 0
    assert call("--baseline", ".github/workflow-guard-baseline.json")[0] == 0


def test_sarif_of_a_file_name_that_is_not_utf8():
    name = os.fsdecode(b"ci-\xff.yml") if os.name == "posix" else "ci-\ud800.yml"
    log = to_sarif([Finding(name, 1, 1, "WG001", Severity.LOW, "m")], [(name, "broken")])
    json.dumps(log, ensure_ascii=False).encode("utf-8")


def steps(line):
    return HEAD + line


ALIASES = "x0: &x0 [a, a]\n" + "".join(f"x{i}: &x{i} [*x{i - 1}, *x{i - 1}]\n" for i in range(1, 40))
BROKEN = {
    "no such character": steps('      - run: "\\UFFFFFFFF"\n'),
    "huge YAML version": "%YAML 1." + "9" * 5000 + "\n---\n" + GOOD,
    "deep list": steps("      - run: " + "[" * 5000 + "]" * 5000 + "\n"),
    "alias inside its own anchor": steps("      - &s\n        run: x\n        env: *s\n"),
    "aliases that double": ALIASES + HEAD + "      - run: x\n        env: *x39\n",
    "deep condition": "on: issue_comment\npermissions: {}\njobs:\n  a:\n    runs-on: x\n    if: "
    + '"'
    + "(" * 5000
    + "1"
    + ")" * 5000
    + '"\n    steps:\n      - run: gh pr checkout 1\n',
}


@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github"])
@pytest.mark.parametrize("text", BROKEN.values(), ids=BROKEN)
def test_a_file_that_cannot_be_checked_does_not_stop_the_others(tmp_path, monkeypatch, text, fmt):
    repo_with(tmp_path, monkeypatch, a=text, b=GOOD)
    code, out, err = call("--format", fmt)
    assert code == 2
    assert "x/other@v1" in out
    assert ".github/workflows/a.yml: error: " in err


def test_aliases_are_fine(tmp_path, monkeypatch):
    shared = HEAD + "      - &s\n        run: echo hi\n" + "      - *s\n" * 500
    repo_with(tmp_path, monkeypatch, a=shared)
    assert call()[0] == 0


@pytest.mark.parametrize("uses", ["./a\\0b", "./a\\ud800b", "./a\\0.yml", "./\\ud800.yml"])
def test_a_local_path_no_file_can_have(tmp_path, monkeypatch, uses):
    job = f'  b:\n    uses: "{uses}"\n' if uses.endswith(".yml") else ""
    repo_with(tmp_path, monkeypatch, a=GOOD + f'      - uses: "{uses}"\n' + job)
    assert call()[0] == 1


def test_a_bug_in_a_rule_costs_one_file(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=GOOD, b=GOOD)
    real = cli.check

    def check(wf, ignore):
        if wf.path.endswith("a.yml"):
            raise KeyError("oops")
        return real(wf, ignore)

    monkeypatch.setattr(cli, "check", check)
    code, out, err = call()
    assert code == 2
    assert "b.yml" in out
    assert "a.yml: error: " in err and "KeyError" in err


def test_a_caller_that_cannot_be_followed(tmp_path, monkeypatch):
    """The called workflow is then checked as if anyone could call it."""
    callee = "on:\n  workflow_call:\n    inputs: {t: {type: string}}\npermissions: {}\njobs:\n  a:\n"
    callee += "    runs-on: x\n    steps:\n      - run: echo ${{ inputs.t }}\n"
    caller = "on: push\npermissions: {}\njobs:\n  a:\n    uses: ./.github/workflows/called.yml\n"
    repo_with(tmp_path, monkeypatch, called=callee, caller=caller, b=GOOD)
    monkeypatch.setattr("workflow_guard.calls.Tracker", lambda wf: 1 / 0)
    code, out, _ = call()
    assert code == 1
    assert "WG004 [medium]" in out and "x/other@v1" in out


def test_fix_with_a_file_that_cannot_be_written(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=GOOD, b=GOOD)

    class Resolver:
        def resolve(self, repo, ref):
            return "a" * 40

    path = tmp_path / ".github" / "workflows" / "a.yml"
    path.chmod(0o444)
    if os.access(path, os.W_OK):
        pytest.skip("running as root")
    out, err = io.StringIO(), io.StringIO()
    try:
        assert run(["--fix"], out, err, Resolver()) == 2
    finally:
        path.chmod(0o644)
    assert "a.yml: error: cannot write" in err.getvalue()
    assert "a" * 40 in (path.parent / "b.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize("event", ["issue_comment", "pull_request_target", "workflow_run"])
def test_jobs_that_need_each_other_in_layers(tmp_path, monkeypatch, event):
    """Each job needs the eight before it: billions of ways from the last to the first."""
    jobs = "".join(
        f"  a{i}:\n    runs-on: x\n    needs: [{', '.join(f'a{n}' for n in range(max(0, i - 8), i))}]\n"
        f"    if: needs.a{i - 1}.outputs.x\n    steps:\n      - run: gh pr checkout 1\n"
        for i in range(40)
    )
    repo_with(tmp_path, monkeypatch, a=f"on: {event}\npermissions: {{}}\njobs:\n{jobs}", b=GOOD)
    code, out, _ = call()
    assert code == 1
    assert "x/other@v1" in out


@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github"])
def test_a_file_name_that_is_not_utf8(tmp_path, monkeypatch, fmt):
    repo_with(tmp_path, monkeypatch, b=GOOD)
    name = os.fsdecode(b"\xff.yml") if os.name == "posix" else "\ud800.yml"
    try:
        (tmp_path / ".github" / "workflows" / name).write_text(GOOD, encoding="utf-8")
    except OSError:
        pytest.skip("this file system has no such name")
    assert call("--format", fmt)[0] == 1
    assert call("--format", fmt, "--output", "report")[0] == 1
    report = (tmp_path / "report").read_text(encoding="utf-8")
    assert report.count("x/other@v1") == 2
    if fmt in ("json", "sarif"):
        json.dumps(json.loads(report), ensure_ascii=False).encode("utf-8")


def test_the_reason_is_named(tmp_path, monkeypatch):
    repo_with(tmp_path, monkeypatch, a=BROKEN["deep list"], c=BROKEN["deep condition"])
    err = call()[2]
    assert "a.yml: error: nested too deeply\n" in err
    assert "c.yml: error: nested too deeply to check\n" in err


def test_a_large_file_without_aliases_is_checked(tmp_path, monkeypatch):
    monkeypatch.setattr("workflow_guard.workflow._MAX_ALIASED", 5)
    repo_with(tmp_path, monkeypatch, a=GOOD)
    assert call()[0] == 1


def test_an_answer_about_one_event_is_not_used_for_another(tmp_path, monkeypatch):
    """The job keeps the pull requests of forks out, but not the runs those started."""
    text = """\
on:
  pull_request_target:
  workflow_run:
    workflows: [CI]
permissions: {}
jobs:
  a:
    if: github.event_name != 'pull_request_target'
    runs-on: x
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
          ref: ${{ github.event.pull_request.head.sha || github.event.workflow_run.head_sha }}
"""
    repo_with(tmp_path, monkeypatch, a=text)
    out = call()[1]
    assert "WG009 [high]" in out and "WG005" not in out


CHECKOUT = "      - uses: actions/checkout@v4\n        with:\n          ref: refs/pull/1/head\n"
JOB = "  j{}:\n    runs-on: x\n    steps:\n      - run: echo\n" + CHECKOUT


@pytest.mark.parametrize(
    "build",
    [
        lambda n: "on: issue_comment\n" + HEAD.split("\n", 1)[1] + CHECKOUT * n,
        lambda n: "on: issue_comment\njobs:\n" + "".join(JOB.format(i) for i in range(n)),
    ],
    ids=["steps", "jobs"],
)
def test_twice_as_many_steps_or_jobs_are_twice_the_work(build):
    """Every reported step used to ask about all others again: 3,000 of them took 25 seconds.
    (Function calls are counted: time would depend on the machine.)"""

    def work(n):
        wf, calls = Workflow.parse(build(n)), []
        sys.setprofile(lambda _frame, event, _arg: calls.append(1) if event == "call" else None)
        try:
            found = check(wf)
        finally:
            sys.setprofile(None)
        assert len([f for f in found if f.rule_id == "WG010"]) == n
        return len(calls)

    work(5)  # fills the caches that don't depend on the file
    assert work(160) < 2.3 * work(80)
