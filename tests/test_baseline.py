"""--baseline / --write-baseline: report only what's new."""

import io
import json
import time
from pathlib import Path

import pytest

from workflow_guard.cli import run

OLD = (
    "on: push\npermissions: {}\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v4\n"
)
BASELINE = Path(".github/workflow-guard-baseline.json")
FLOW = Path(".github/workflows/ci.yml")


@pytest.fixture(autouse=True)
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    FLOW.parent.mkdir(parents=True)
    FLOW.write_text(OLD)
    return tmp_path


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    return run(list(args), out=out, err=err), out.getvalue(), err.getvalue()


def settings(text):
    Path(".github/workflow-guard.yml").write_text(text)


def test_only_new_findings_are_reported():
    code, out, err = cli("--write-baseline")
    assert (code, out) == (0, "")
    assert "2 finding(s) in 1 file(s) written to .github/workflow-guard-baseline.json" in err
    code, out, err = cli("--baseline", str(BASELINE))
    assert (code, out) == (0, "")
    assert "0 finding(s) in 1 file(s), 2 more in the baseline" in err

    FLOW.write_text("# moved down\n" + OLD + "      - uses: evil/action@v1\n")
    code, out, _ = cli("--baseline", str(BASELINE))
    assert code == 1
    assert [line.split()[1] for line in out.splitlines()] == ["WG001"]
    assert "evil/action" in out


def test_the_settings_file_names_it_from_any_folder(repo, monkeypatch):
    settings(f"baseline: {BASELINE.as_posix()}\n")
    assert cli("--write-baseline")[0] == 0
    assert BASELINE.is_file()
    assert cli()[0] == 0
    monkeypatch.chdir(repo / ".github")
    assert cli("workflows")[0] == 0
    assert cli(str(repo / FLOW))[0] == 0


def test_more_of_the_same_shows_them_all():
    cli("--write-baseline", "--ignore", "WG001")
    FLOW.write_text(OLD + "      - uses: actions/checkout@v4\n")
    code, out, err = cli("--baseline", str(BASELINE), "--ignore", "WG001")
    assert code == 1
    assert len(out.splitlines()) == 2
    assert "has 2 WG006 findings with the same message and the baseline 1, so all are shown" in err


def test_the_same_finding_twice_is_counted():
    FLOW.write_text(OLD + "      - uses: actions/checkout@v4\n")
    cli("--write-baseline")
    assert [f["count"] for f in json.loads(BASELINE.read_text(encoding="utf-8"))["findings"]] == [2, 2]
    assert cli("--baseline", str(BASELINE))[0] == 0


def test_a_settings_file_outside_the_github_folder():
    cli("--write-baseline", "--baseline", "ci/accepted.json")
    Path("ci/wg.yml").write_text("baseline: accepted.json\n")
    assert cli("--config", "ci/wg.yml")[0] == 0


def test_a_finding_that_gets_worse_is_new():
    cli("--write-baseline")
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    FLOW.write_text(OLD.replace("permissions: {}", "permissions: write-all"))
    assert "WG003" in cli("--baseline", str(BASELINE))[1]
    for entry in data["findings"]:
        entry["severity"] = "medium"
    BASELINE.write_text(json.dumps(data), encoding="utf-8")
    FLOW.write_text(OLD)
    assert len(cli("--baseline", str(BASELINE))[1].splitlines()) == 2


def test_fixed_findings_are_mentioned_and_dropped():
    cli("--write-baseline")
    FLOW.write_text(OLD.replace("@v4", "@" + "a" * 40))
    code, _, err = cli("--baseline", str(BASELINE))
    assert code == 0
    assert "1 finding(s) in the baseline are gone" in err
    cli("--write-baseline")
    assert [f["rule"] for f in json.loads(BASELINE.read_text(encoding="utf-8"))["findings"]] == ["WG006"]


def test_a_partial_run_leaves_the_rest_alone():
    other = FLOW.with_name("other.yml")
    other.write_text(OLD)
    cli("--write-baseline")
    before = BASELINE.read_bytes()
    assert "gone" not in cli("--baseline", str(BASELINE), str(FLOW))[2]
    assert "gone" not in cli("--baseline", str(BASELINE), "--ignore", "WG006")[2]
    assert "gone" not in cli("--baseline", str(BASELINE), "--min-severity", "high")[2]
    cli("--write-baseline", str(FLOW))
    cli("--write-baseline", "--ignore", "WG006")
    assert BASELINE.read_bytes() == before
    other.unlink()
    assert "2 finding(s) in the baseline are gone" in cli("--baseline", str(BASELINE), str(FLOW))[2]


def test_line_numbers_of_other_files_do_not_matter():
    """WG004 names the caller's file and line; a remote workflow keeps its owner."""
    action = Path(".github/actions/greet/action.yml")
    action.parent.mkdir(parents=True)
    action.write_text(
        "runs:\n  using: composite\n  steps:\n    - shell: bash\n      run: echo ${{ inputs.title }}\n"
    )
    call = (
        "      - uses: ./.github/actions/greet\n"
        "        with: {title: '${{ github.event.head_commit.message }}'}\n"
    )
    FLOW.write_text(OLD + call)
    assert "ci.yml:8" in cli()[1]
    cli("--write-baseline")
    FLOW.write_text("#\n#\n" + OLD + call)
    assert "ci.yml:10" in cli()[1]
    assert cli("--baseline", str(BASELINE))[1] == ""

    remote = "on: push\npermissions: {}\njobs:\n  a:\n    uses: %s/r/.github/workflows/x.yml@v1\n"
    FLOW.write_text(remote % "good")
    cli("--write-baseline")
    FLOW.write_text(remote % "evil")
    assert "evil/r" in cli("--baseline", str(BASELINE))[1]


def test_line_numbers_in_the_same_file_do_not_matter():
    """WG009 names the line of the step that runs commands after an unpack."""
    text = (
        "on: {workflow_run: {workflows: [x]}}\npermissions: {}\njobs:\n  a:\n    runs-on: x\n    steps:\n"
        "      - uses: dawidd6/action-download-artifact@v6\n      - run: ./x.sh\n"
    )
    FLOW.write_text(text)
    assert "line 8" in cli()[1]
    cli("--write-baseline")
    FLOW.write_text("#\n" + text)
    assert "line 9" in cli()[1]
    assert cli("--baseline", str(BASELINE))[1] == ""


def composite(name, body):
    path = Path(name) / "action.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("runs:\n  using: composite\n  steps:\n" + body)
    return path


def test_the_same_injection_through_another_file_is_new():
    """Every local action is called action.yml, so the file's name alone says nothing."""
    composite("shared", "    - shell: bash\n      run: echo ${{ inputs.title }}\n")
    call = "    - uses: ./shared\n      with: {title: '${{ github.event.issue.title }}'}\n"
    first = composite(".github/actions/a", call)
    paths = ["shared/action.yml", ".github/actions/a/action.yml"]
    cli("--write-baseline", *paths)
    assert cli("--baseline", str(BASELINE), *paths)[0] == 0
    first.unlink()
    composite(".github/actions/b", call)
    code, out, _ = cli("--baseline", str(BASELINE), "shared/action.yml", ".github/actions/b/action.yml")
    assert code == 1
    assert "WG004" in out


def test_messages_with_paths_match_from_any_folder(repo, monkeypatch):
    composite(".github/actions/greet", "    - shell: bash\n      run: echo ${{ inputs.title }}\n")
    FLOW.write_text(
        OLD + "      - uses: ./.github/actions/greet\n"
        "        with: {title: '${{ github.event.head_commit.message }}'}\n"
    )
    cli("--write-baseline")
    monkeypatch.chdir(repo / ".github" / "workflows")
    args = ("ci.yml", "../actions/greet/action.yml", str(repo / "x" / ".." / ".github" / "workflows"))
    assert cli("--baseline", str(repo / BASELINE), *args[:2])[1] == ""


COMMENT = (
    "on: issue_comment\npermissions: {}\njobs:\n  a:\n    runs-on: x\n    steps:\n"
    "      - run: ./deploy.sh\n        env: {KEY: '${{ secrets.TEST_KEY }}'}\n"
)


def test_another_secret_in_an_open_job_is_new():
    FLOW.write_text(COMMENT)
    assert "uses secrets" in cli()[1]
    cli("--write-baseline")
    assert "secrets.test_key" in BASELINE.read_text(encoding="utf-8")
    assert cli("--baseline", str(BASELINE))[0] == 0
    FLOW.write_text(COMMENT + "      - run: ./x.sh\n        env: {KEY: '${{ secrets.PROD_KEY }}'}\n")
    code, out, _ = cli("--baseline", str(BASELINE))
    assert code == 1
    assert "WG010" in out


def test_another_job_that_may_write_the_cache_is_new():
    text = "on: pull_request_target\npermissions: {}\ncache-mode: write\njobs:\n  a:\n    steps: []\n"
    FLOW.write_text(text)
    cli("--write-baseline")
    assert cli("--baseline", str(BASELINE))[0] == 0
    FLOW.write_text(text + "  b:\n    steps: []\n")
    assert "WG011" in cli("--baseline", str(BASELINE))[1]


def test_text_that_is_not_unicode():
    FLOW.write_text(OLD.replace("actions/checkout@v4", '"x/\\ud800@v1"'))
    assert cli("--write-baseline")[0] == 0
    assert cli("--baseline", str(BASELINE))[0] == 0


def test_a_failed_write_keeps_the_old_baseline(monkeypatch):
    cli("--write-baseline")
    before = BASELINE.read_bytes()
    FLOW.write_text(OLD + "      - uses: a/b@v1\n")

    def fail(*_):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    code, _, err = cli("--write-baseline")
    assert code == 2
    assert "cannot write" in err
    assert BASELINE.read_bytes() == before
    assert [p.name for p in BASELINE.parent.iterdir() if "baseline" in p.name] == [BASELINE.name]


def test_a_huge_value_is_read_quickly():
    FLOW.write_text(OLD.replace("actions/checkout@v4", "x/" + "a/" * 40_000 + "b@v1"))
    start = time.perf_counter()
    cli("--write-baseline")
    assert time.perf_counter() - start < 5


def test_formats():
    cli("--write-baseline")
    assert json.loads(cli("--baseline", str(BASELINE), "--format", "json")[1]) == {
        "files": 1,
        "findings": [],
        "baselined": 2,
    }
    assert "baselined" not in cli("--format", "json")[1]
    sarif = json.loads(cli("--baseline", str(BASELINE), "--format", "sarif")[1])
    assert sarif["runs"][0]["results"] == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (None, "cannot read the baseline"),
        ("{", "not valid JSON"),
        ("[]", "not a workflow-guard baseline"),
        ('{"version": 2, "findings": []}', "not a workflow-guard baseline"),
        ('{"version": 1}', "'findings' must be a list"),
        ('{"version": 1, "findings": [{"rule": "WG001"}]}', "finding 1 needs"),
        (
            '{"version": 1, "findings": [{"file": "a", "rule": "b", "severity": "low", "message": "c",'
            ' "count": -1}]}',
            "finding 1 needs",
        ),
        (
            '{"version": 1, "findings": [{"file": "a", "rule": "b", "severity": "huge", "message": "c"}]}',
            "finding 1 needs",
        ),
    ],
)
def test_a_bad_baseline_stops_the_run(text, problem):
    if text is not None:
        BASELINE.write_text(text)
    code, out, err = cli("--baseline", str(BASELINE))
    assert (code, out) == (2, "")
    assert problem in err


def test_not_written_when_a_file_is_broken():
    FLOW.with_name("broken.yml").write_text("jobs: [")
    code, _, err = cli("--write-baseline")
    assert code == 2
    assert "baseline not written" in err
    assert not BASELINE.exists()


@pytest.mark.parametrize("value", ["[a]", "''", "3"])
def test_a_bad_setting(value):
    settings(f"baseline: {value}\n")
    code, _, err = cli()
    assert code == 2
    assert "'baseline' must be a file name" in err


def test_the_file_is_the_same_on_every_system():
    cli("--write-baseline")
    data = BASELINE.read_bytes()
    assert b"\r" not in data and data.endswith(b"}\n")
    assert {f["file"] for f in json.loads(data)["findings"]} == {"workflows/ci.yml"}
