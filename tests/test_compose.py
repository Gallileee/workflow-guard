"""The fast parser (libyaml) must give what the Python one does, or leave the text to it."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from yaml.nodes import MappingNode, ScalarNode

from workflow_guard import compose as compose_module
from workflow_guard import conditions, expressions
from workflow_guard.compose import LIBYAML, compose
from workflow_guard.fix import pin_actions
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow, WorkflowError

needs_libyaml = pytest.mark.skipif(not LIBYAML, reason="PyYAML without libyaml")


def shown(node, seen=None):
    """Everything the rules read of a node; an alias by the number of the node it stands for."""
    seen = {} if seen is None else seen
    if node is None:
        return None
    if id(node) in seen:
        return seen[id(node)]
    seen[id(node)] = len(seen)
    at = (type(node).__name__, node.tag, node.start_mark.line, node.start_mark.column)
    if isinstance(node, ScalarNode):
        return (*at, node.value, node.style if node.style in ("|", ">") else None)
    parts = [p for pair in node.value for p in pair] if isinstance(node, MappingNode) else node.value
    return (*at, [shown(part, seen) for part in parts])


def outcome(parse, text):
    try:
        return shown(parse(text))
    except (yaml.YAMLError, ValueError, OverflowError, RecursionError) as e:
        return type(e).__name__, str(e)


def by_python(text):
    return yaml.compose(text, Loader=yaml.SafeLoader)


@pytest.fixture
def python_parses(monkeypatch):
    """The texts the Python parser was asked for."""
    asked = []
    original = yaml.SafeLoader.__init__
    monkeypatch.setattr(
        yaml.SafeLoader, "__init__", lambda self, text: (asked.append(text), original(self, text))[1]
    )
    return asked


SAME = [
    "on: push\njobs:\n  a:\n    steps:\n      - run: |\n          echo 1\n\n      - uses: 'a/b@v1'  # c\n",
    "a: &x [1, 'two', \"thr\\u00e9e\"]\nb: *x\nc: {d: e, f: ''}\ng:\n",
    "# no line break at the end\nkey:\n  - >-\n    folded\n    text\n  - \U0001f600 é: b",
    "run: |\n  const x = a\n    ? b\n    : c\n",
]
DIFFERENT = [
    "a: b\t\nc: d\n",
    "a: >\t\n  b\n",
    "\ufeffa: b\n",
    "a: 1\n\ufeffb: 2\n",
    "a: 'x\x85y'\nb: \u2028\n",
    "? a\n: b\n",
    "?\n",
    "- ? a\n  : b\n- c\n",
    "a: [b?c]\n",
    "a: {? b : c}\n",
    "a: {b:\n}\n",
    "a: [b, c: ]\n",
    "? -? b\n",
    "a: |#\n  b\n",
    "a: ! b\n",
    "a: !!str 1\n",
    "%YAML 1.1\n---\n",
    "- " * 60 + "a\n",
]
BROKEN = [
    "a: [b\n",
    "a: b: c\n",
    "a: *x\n",
    "a: 'b\n",
    "a: b\n---\nc: d\n",
    "a: \x07\n",
    '"\\UFFFFFFFF": 1\n',
]


@pytest.mark.parametrize("text", SAME + DIFFERENT + BROKEN)
def test_the_answer_is_the_python_parsers(text):
    assert outcome(compose, text) == outcome(by_python, text)


@needs_libyaml
@pytest.mark.parametrize("text", SAME)
def test_an_ordinary_file_never_reaches_the_python_parser(text, python_parses):
    compose(text)
    assert python_parses == []


@needs_libyaml
@pytest.mark.parametrize("text", DIFFERENT)
def test_a_text_the_two_may_read_differently_does(text, python_parses):
    outcome(compose, text)
    assert python_parses == [text]


def test_every_fixture_is_read_alike():
    files = sorted(Path(__file__).parent.glob("fixtures/**/*.y*ml"))
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert outcome(compose, text) == outcome(by_python, text), path


def test_nested_too_deeply_for_either():
    for text in ("- " * 100_000 + "a", "[" * 100_000):
        with pytest.raises(WorkflowError, match="nested too deeply"):
            Workflow.parse(text)


def test_without_libyaml(monkeypatch, python_parses):
    monkeypatch.setattr(compose_module, "LIBYAML", False)
    assert Workflow.parse(SAME[0]).triggers() == {"push"}
    assert python_parses == [SAME[0]]
    # and where PyYAML was built without it, so that there is nothing to import
    hide = "import sys; sys.modules['yaml._yaml'] = None"
    code = f"{hide}; import workflow_guard.compose as c; print(c.LIBYAML)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


def test_fix_cuts_at_the_python_parsers_marks(python_parses):
    class Resolver:
        def resolve(self, repo, ref):
            return "0" * 40

    text = "jobs:\n  é\U0001f600:\n    steps:\n      - uses: a/b@v1"
    assert pin_actions(text, Resolver()).text == text.replace("@v1", "@" + "0" * 40) + "  # v1"
    assert python_parses == [text]


def test_an_if_is_read_once_however_often_it_is_asked(monkeypatch):
    conditions.parse.cache_clear()
    expressions._context_paths.cache_clear()
    read = []
    original = expressions.tokenize
    for module in (conditions, expressions):
        monkeypatch.setattr(module, "tokenize", lambda text: (read.append(text), original(text))[1])
    steps = "      - if: github.ref == 'refs/heads/main'\n        run: echo ${{ github.sha }}\n" * 30
    check(Workflow.parse(f"on: [push, release]\njobs:\n  a:\n    runs-on: x\n    steps:\n{steps}"))
    assert 0 < len(read) <= 2 * len(set(read))
