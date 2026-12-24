import io
from pathlib import Path

import pytest

from workflow_guard.cli import run
from workflow_guard.explain import EXAMPLE_PATH, EXAMPLES, explain, readme_table, silenced_line
from workflow_guard.rules import RULES, check
from workflow_guard.workflow import Workflow

README = Path(__file__).parent.parent / "README.md"
IDS = [rule.id for rule in RULES]


def call(*args):
    out, err = io.StringIO(), io.StringIO()
    return run(list(args), out, err), out.getvalue(), err.getvalue()


def found(text):
    return [f.rule_id for f in check(Workflow.parse(text, EXAMPLE_PATH))]


def test_every_rule_has_an_example():
    assert list(EXAMPLES) == IDS


@pytest.mark.parametrize("id", IDS)
def test_the_bad_example_is_reported_by_its_rule_only(id):
    assert found(EXAMPLES[id].bad) == [id]


@pytest.mark.parametrize("id", IDS)
def test_the_fixed_example_is_not_reported(id):
    assert found(EXAMPLES[id].fixed) == []


@pytest.mark.parametrize("rule", RULES, ids=IDS)
def test_the_comment_shown_accepts_the_finding(rule):
    shown = silenced_line(rule)
    assert shown.strip() in explain(rule.id)
    line = shown.split("  # workflow-guard:")[0]
    bad = EXAMPLES[rule.id].bad
    assert bad.count(line + "\n") == 1
    assert found(bad.replace(line + "\n", shown + "\n")) == []


@pytest.mark.parametrize("rule", RULES, ids=IDS)
def test_explain_shows_everything(rule, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # needs no workflows
    code, out, err = call("--explain", rule.id)
    assert (code, err) == (0, "")
    words = " ".join(out.split())
    for part in (rule.id, rule.name, rule.summary, rule.severity, rule.help, f"--ignore {rule.id}"):
        assert " ".join(part.split()) in words
    for text in (EXAMPLES[rule.id].bad, EXAMPLES[rule.id].fixed):
        assert "\n".join(f"    {line}" for line in text.splitlines()) in out
    assert out.isascii()  # the same on every console


def test_id_in_lower_case_or_the_name():
    expected = call("--explain", "WG004")
    assert call("--explain", "wg004") == expected
    assert call("--explain", "template-injection") == expected


def test_without_an_id_the_rules_are_listed():
    code, out, _ = call("--explain")
    assert code == 0
    assert out.startswith(call("--list-rules")[1])
    assert "--explain WG001" in out


def test_unknown_id(capsys):
    with pytest.raises(SystemExit) as e:
        call("--explain", "WG999")
    assert e.value.code == 2
    assert "unknown rule 'WG999' (use one of: WG001" in capsys.readouterr().err


def test_the_readme_has_the_same_table():
    """If this fails: put the output of ``explain.readme_table()`` into README.md."""
    assert readme_table() in README.read_text(encoding="utf-8")


def test_the_readme_has_details_on_every_rule():
    text = README.read_text(encoding="utf-8")
    for rule in RULES:
        assert text.count(f"\n- **{rule.id} {rule.name}.** ") == 1
