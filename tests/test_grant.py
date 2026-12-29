"""--fix for WG002 and WG003: the permissions written into the file."""

import io

import pytest

from workflow_guard.cli import run
from workflow_guard.grant import grant
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow

JOB = "  {}:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: {}\n"
READS, WRITES = "actions/checkout@v7", "softprops/action-gh-release@v3"


def fix(text, ignore=frozenset()):
    return grant(text, Workflow.parse(text, exact_marks=True), ignore)


def fixed(text):
    result = fix(text)
    assert not result.kept, result.kept
    assert not {"WG002", "WG003"} & {f.rule_id for f in check(Workflow.parse(result.text))}
    again = fix(result.text)
    assert again.text == result.text and not again.fixed
    return result.text


def kept(text):
    result = fix(text)
    assert result.text == text and not result.fixed
    assert len(result.kept) == 1, result.kept
    return result.kept[0].text


def test_one_job():
    text = "on: push\n\njobs:\n" + JOB.format("a", READS)
    assert fixed(text) == text.replace("jobs:", "permissions:\n  contents: read\n\njobs:")
    text = "on: push\njobs:\n" + JOB.format("a", WRITES)
    assert fixed(text) == text.replace("jobs:", "permissions:\n  contents: write\njobs:")


def test_a_job_that_needs_more_gets_its_own():
    text = "on: push\n\njobs:\n" + JOB.format("a", READS) + JOB.format("b", WRITES)
    before = "    steps:\n      - uses: softprops"
    assert fixed(text) == text.replace("jobs:", "permissions:\n  contents: read\n\njobs:").replace(
        before, "    permissions:\n      contents: write\n" + before
    )


def test_no_job_needs_only_to_read():
    text = "on: push\n\njobs:\n" + JOB.format("a", WRITES) + JOB.format("b", "actions/stale@v10")
    new = fixed(text)
    assert "\npermissions: {}\n\njobs:" in new and new.count("    permissions:\n") == 2


def test_nothing_is_needed():
    text = "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: echo\n"
    assert fixed(text) == text.replace("jobs:", "permissions: {}\njobs:")


def test_a_job_with_its_own_stays_as_it_is():
    own = "  b:\n    permissions: {pages: write}\n    runs-on: x\n    steps:\n      - uses: some/action@v1\n"
    text = "on: push\njobs:\n" + JOB.format("a", READS) + own
    assert own in fixed(text)


def test_comments_and_line_breaks_stay():
    text = (
        "# CI\non:\n  push:   # all\n\n# The jobs.\n# All of them.\njobs:\n  # one\n  a:\n    runs-on: x\n"
        "    # what it does\n    steps:\n      - uses: actions/stale@v10\n  b:\n    runs-on: x\n"
        "    steps:\n      - uses: actions/checkout@v7"
    ).replace("\n", "\r\n")
    new = fixed(text)
    assert "\n" not in new.replace("\r\n", "")
    assert (
        "# all\r\n\r\npermissions:\r\n  contents: read\r\n\r\n# The jobs.\r\n# All of them.\r\njobs:" in new
    )
    assert "runs-on: x\r\n    permissions:\r\n      actions: write\r\n" in new
    assert "pull-requests: write\r\n    # what it does\r\n    steps:" in new


def test_write_all_at_the_top_and_in_a_job():
    text = (
        "on: push\npermissions: write-all  # todo\njobs:\n" + JOB.format("a", READS) + JOB.format("b", WRITES)
    )
    new = fixed(text)
    assert "permissions:\n  contents: read  # todo\njobs:" in new
    assert "    permissions:\n      contents: write\n    steps:\n      - uses: softprops" in new
    text = (
        "on: push\npermissions: {}\njobs:\n  a:\n    permissions: 'write-all'\n    steps:\n      - uses: "
        + READS
    )
    assert fixed(text) == text.replace(" 'write-all'", "\n      contents: read")
    text = text.replace(READS, "actions/cache@v5")
    assert fixed(text) == text.replace("'write-all'", "{}")


def test_a_job_that_calls_a_workflow_is_unknown_without_it():
    assert "job 'a'" in kept("on: push\njobs:\n  a:\n    uses: o/r/.github/workflows/x.yml@v1\n")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("on: push\njobs:\n" + JOB.format("a", READS) + JOB.format("b", "some/action@v1"), "job 'b'"),
        ("on: workflow_call\njobs:\n" + JOB.format("a", READS), "reusable"),
        ("{on: push, jobs: {a: {runs-on: x, steps: [{run: x}]}}}", "{...}"),
        ("on: push\njobs:\n  a: &a\n    runs-on: x\n    steps:\n      - uses: actions/stale@v10\n  b: *a\n"
         + JOB.format("c", READS), "alias"),
        ("on: push\njobs:\n  a: {runs-on: x, steps: [{uses: actions/stale@v10}]}\n" + JOB.format("c", READS), "{...}"),
        ("on: push\npermissions:\n  write-all\njobs:\n" + JOB.format("a", READS), "line of its key"),
    ],
)  # fmt: skip
def test_what_isnt_certain_stays(text, why):
    assert why in kept(text)


def test_an_ignored_finding_stays():
    text = "on: push\njobs: # workflow-guard: ignore[WG002]\n" + JOB.format("a", READS)
    assert fix(text).text == text
    text = "on: push\njobs:\n" + JOB.format("a", READS)
    assert fix(text, frozenset({"WG002"})).text == text


def test_the_command_line_fixes_the_checkout_in_the_same_run(tmp_path, monkeypatch):
    path = tmp_path / ".github/workflows/ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text("on: push\njobs:\n" + JOB.format("a", READS), encoding="utf-8", newline="")
    monkeypatch.chdir(tmp_path)
    err = io.StringIO()
    assert run(["--fix", "--ignore", "WG001"], out=io.StringIO(), err=err) == 0, err.getvalue()
    assert path.read_text(encoding="utf-8") == (
        "on: push\npermissions:\n  contents: read\njobs:\n" + JOB.format("a", READS) + "        with:\n"
        "          persist-credentials: false\n"
    )
    assert "WG002 fixed: added permissions: contents: read" in err.getvalue()


def test_a_caller_is_fixed_with_the_workflow_it_calls(tmp_path, monkeypatch):
    folder = tmp_path / ".github/workflows"
    folder.mkdir(parents=True)
    called = "on: workflow_call\npermissions: write-all\njobs:\n" + JOB.format("b", WRITES)
    (folder / "z.yml").write_text(called, encoding="utf-8")
    (folder / "ci.yml").write_text(
        "on: push\njobs:\n  a:\n    uses: ./.github/workflows/z.yml\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    run(["--fix", "--ignore", "WG001"], out=io.StringIO(), err=(err := io.StringIO()))
    first = [(folder / name).read_text(encoding="utf-8") for name in ("ci.yml", "z.yml")]
    assert all("contents: write" in text for text in first) and "not fixed: what job" not in err.getvalue()
    run(["--fix", "--ignore", "WG001"], out=io.StringIO(), err=io.StringIO())
    assert first == [(folder / name).read_text(encoding="utf-8") for name in ("ci.yml", "z.yml")]


def test_an_empty_shell_is_no_crash():
    text = "on: push\njobs:\n  a:\n    steps:\n      - run: x\n        shell: ' '\n        env: {T: '${{ github.token }}'}\n"
    assert fix(text).kept


def test_a_token_that_only_the_checkout_had_isnt_dropped_when_a_step_pushes(tmp_path, monkeypatch):
    path = tmp_path / ".github/workflows/ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "on: push\njobs:\n" + JOB.format("a", READS) + "      - run: git push\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    run(["--fix", "--ignore", "WG001"], out=io.StringIO(), err=io.StringIO())
    text = path.read_text(encoding="utf-8")
    assert "contents: write" in text and "persist-credentials" not in text
