"""Loading a workflow or action file as YAML *nodes*, so every value keeps its line and column.

Two kinds of file are understood: workflows (``.github/workflows/*.yml``, with ``jobs:``) and
action metadata (``action.yml``, with ``runs:``). For a composite action the steps under
``runs.steps`` are checked like a job's steps; a Docker action's ``runs.image`` like a ``uses:``.

Working on nodes instead of ``yaml.safe_load`` output has a second benefit: YAML 1.1 reads the
key ``on`` as the boolean ``True``. Node keys stay the plain string ``"on"``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from .compose import compose

if TYPE_CHECKING:
    from .project import Project
    from .taint import Taint


class WorkflowError(Exception):
    """The file isn't readable YAML, or isn't shaped like a workflow or an action at all."""


WORKFLOW = "workflow"
ACTION = "action"
ACTION_FILES = ("action.yml", "action.yaml")
"""The names an action's metadata file can have; a local ``uses: ./dir`` reads one of them."""
ACTION_JOB = "(action)"
"""The job id given to the steps of a composite action, which has no jobs."""


def get(node: Node | None, key: str) -> Node | None:
    """The value for ``key`` in a mapping node, or None (also when ``node`` isn't a mapping)."""
    if not isinstance(node, MappingNode):
        return None
    for k, v in node.value:
        if isinstance(k, ScalarNode) and k.value == key:
            return v
    return None


def key_node(node: Node | None, key: str) -> Node | None:
    """The key node itself, for reporting the line of ``permissions:`` rather than its value."""
    if not isinstance(node, MappingNode):
        return None
    for k, _ in node.value:
        if isinstance(k, ScalarNode) and k.value == key:
            return k
    return None


def scalar(node: Node | None) -> str | None:
    return node.value if isinstance(node, ScalarNode) else None


def items(node: Node | None) -> Iterator[tuple[str, Node]]:
    """Key/value pairs of a mapping node with string keys."""
    if isinstance(node, MappingNode):
        for k, v in node.value:
            if isinstance(k, ScalarNode):
                yield k.value, v


def repo_root(path: Path) -> Path | None:
    """The repository a file belongs to: the folder holding its ``.github``
    (``<root>/.github/workflows/ci.yml``, ``<root>/.github/actions/x/action.yml``)."""
    for folder in path.resolve().parents:
        if folder.name == ".github":
            return folder.parent
    return None


def file_key(path: str | Path) -> str:
    """A file's identity: its resolved path, case-folded where the file system ignores case."""
    try:
        path = Path(path).resolve()
    except ValueError:  # a NUL or half a character in a `uses: ./...`: no file has that name
        pass
    return os.path.normcase(str(path))


_MAX_ALIASED = 100_000


def _check_aliases(root: Node | None) -> None:
    """Refuse aliases no rule could follow to the end: one inside its own anchor, and a few lines
    that stand for millions of nodes (``x2: [*x1, *x1]``, ``x3: [*x2, *x2]``, ...)."""
    sizes: dict[int, int | None] = {}  # None while the node is being counted

    def size(node: Node) -> int:
        if isinstance(node, ScalarNode):
            return 1
        if id(node) in sizes:
            if (known := sizes[id(node)]) is None:
                raise WorkflowError("an alias refers to the value it is in")
            return known
        sizes[id(node)] = None
        total = 1
        for item in node.value:
            total += size(item[0]) + size(item[1]) if isinstance(node, MappingNode) else size(item)
        sizes[id(node)] = total
        return total

    if root is not None and size(root) > _MAX_ALIASED and _has_alias(root):
        raise WorkflowError(f"too large with its aliases written out (over {_MAX_ALIASED} values)")


def _has_alias(root: Node) -> bool:
    seen: set[int] = set()
    todo = [root]
    while todo:
        node = todo.pop()
        if id(node) in seen:
            return True
        seen.add(id(node))
        if isinstance(node, MappingNode):
            todo += [part for pair in node.value for part in pair]
        elif isinstance(node, SequenceNode):
            todo += node.value
    return False


@dataclass(frozen=True)
class Step:
    job_id: str
    node: MappingNode
    repo: str | None = field(default=None, compare=False)
    """The root of the repository the file belongs to (see ``repo_root``), for the files a
    github-script ``require``s."""

    @property
    def uses(self) -> str | None:
        return scalar(get(self.node, "uses"))

    def with_value(self, key: str) -> str | None:
        return scalar(get(get(self.node, "with"), key))


@dataclass
class Workflow:
    path: str
    root: MappingNode
    lines: list[str]
    kind: str = WORKFLOW
    """``WORKFLOW`` or ``ACTION``."""
    input_taints: dict[str, Taint] | None = None
    """For a reusable workflow or an action: the untrusted text local callers pass into each
    input (names in lower case), filled in by ``calls.link_local_calls``. None = no caller among
    the checked files, so any caller is possible."""
    project: Project | None = None
    """The files checked together with this one, set by ``calls.link_local_calls``: lets the
    tracker follow outputs of local reusable workflows and actions back to the caller."""
    script_inputs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """The user's own actions that run an input as a script (``--script-input``): action in
    lower case -> input names in lower case. Added to ``scripts.SCRIPT_INPUTS``."""

    answers: dict[tuple[object, ...], object] = field(default_factory=dict, repr=False)
    """What ``rules.check`` has worked out about the jobs so far (see ``rules._per_job``)."""

    @classmethod
    def load(cls, path: Path, display_path: str | None = None) -> Workflow:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise WorkflowError(f"cannot read: {e}") from e
        return cls.parse(text, display_path or str(path))

    @classmethod
    def parse(cls, text: str, path: str = "<string>", exact_marks: bool = False) -> Workflow:
        """``exact_marks``: for a caller that cuts the text at the nodes' marks (see ``compose``)."""
        try:
            root = compose(text, exact_marks)
            _check_aliases(root)
        except yaml.YAMLError as e:
            raise WorkflowError(f"not valid YAML: {e}") from e
        except RecursionError:
            raise WorkflowError("nested too deeply") from None
        except (ValueError, OverflowError) as e:  # "\\UFFFFFFFF", which PyYAML hands to chr()
            raise WorkflowError(f"not valid YAML: {e}") from None
        if not isinstance(root, MappingNode):
            raise WorkflowError("not a workflow or action (the top level must be a mapping)")
        if get(root, "jobs") is not None:
            kind = WORKFLOW
        elif isinstance(get(root, "runs"), MappingNode):
            kind = ACTION
        else:
            raise WorkflowError("not a workflow or action (no 'jobs' or 'runs')")
        return cls(path, root, text.splitlines(), kind)

    @cached_property
    def repo(self) -> Path | None:
        """The root of its repository (see ``repo_root``), asked of the file system once."""
        return repo_root(Path(self.path))

    @cached_property
    def key(self) -> str:
        """The file's identity (see ``file_key``), asked of the file system once."""
        return file_key(self.path)

    @property
    def is_action(self) -> bool:
        return self.kind == ACTION

    # --- structure -------------------------------------------------------------------------

    def triggers(self) -> set[str]:
        """Event names under ``on:``, whether written as a string, a list or a mapping."""
        on = get(self.root, "on")
        if isinstance(on, ScalarNode):
            return {on.value}
        if isinstance(on, SequenceNode):
            return {n.value for n in on.value if isinstance(n, ScalarNode)}
        return {name for name, _ in items(on)}

    @property
    def is_reusable(self) -> bool:
        """Triggered by ``workflow_call``: other workflows run it with ``jobs.<id>.uses``."""
        return not self.is_action and "workflow_call" in self.triggers()

    def input_type(self, name: str) -> str | None:
        """The declared ``type:`` of a ``workflow_call`` input (``name`` in any case)."""
        declared = get(get(get(self.root, "on"), "workflow_call"), "inputs")
        for key, value in items(declared):
            if key.lower() == name.lower():
                return (scalar(get(value, "type")) or "").lower() or None
        return None

    def jobs(self) -> Iterator[tuple[str, MappingNode]]:
        for job_id, job in items(get(self.root, "jobs")):
            if isinstance(job, MappingNode):
                yield job_id, job

    def steps(self) -> Iterator[Step]:
        """Steps of every job, or of a composite action (``runs.steps``)."""
        repo = str(self.repo) if self.repo is not None else None
        if self.is_action:
            yield from self._step_list(ACTION_JOB, get(get(self.root, "runs"), "steps"), repo)
            return
        for job_id, job in self.jobs():
            yield from self._step_list(job_id, get(job, "steps"), repo)

    @cached_property
    def job(self) -> dict[str, MappingNode]:
        """Each job by its id."""
        return dict(self.jobs())

    @cached_property
    def _steps_by_job(self) -> dict[str, list[Step]]:
        found: dict[str, list[Step]] = {}
        for step in self.steps():
            found.setdefault(step.job_id, []).append(step)
        return found

    def job_steps(self, job_id: str) -> list[Step]:
        """The steps of one job (don't change the list: it's worked out once)."""
        return self._steps_by_job.get(job_id, [])

    @staticmethod
    def _step_list(job_id: str, seq: Node | None, repo: str | None) -> Iterator[Step]:
        if isinstance(seq, SequenceNode):
            for step in seq.value:
                if isinstance(step, MappingNode):
                    yield Step(job_id, step, repo)

    def uses_nodes(self) -> Iterator[Node]:
        """Every ``uses:`` value: reusable workflow calls (``jobs.<id>.uses``) and steps, plus
        a Docker action's ``runs.image`` when it names a registry image (``docker://...``)."""
        for _job_id, job in self.jobs():
            if (uses := get(job, "uses")) is not None:
                yield uses
        for step in self.steps():
            if (uses := get(step.node, "uses")) is not None:
                yield uses
        if self.is_action:
            image = get(get(self.root, "runs"), "image")
            if (scalar(image) or "").startswith("docker://"):
                yield image

    # --- suppression -----------------------------------------------------------------------

    def is_ignored(self, line: int, rule_id: str) -> bool:
        """True if line ``line`` (1-based) carries ``# workflow-guard: ignore[RULE,...]``."""
        if not 1 <= line <= len(self.lines):
            return False
        text = self.lines[line - 1]
        marker = "workflow-guard: ignore["
        start = text.find(marker)
        if start == -1 or "#" not in text[:start]:
            return False
        end = text.find("]", start)
        ids = text[start + len(marker) : end if end != -1 else None]
        return rule_id in {part.strip() for part in ids.split(",")}


def needs(job: Node | None) -> list[str]:
    needs = get(job, "needs")
    if isinstance(needs, ScalarNode):
        return [needs.value]
    if isinstance(needs, SequenceNode):
        return [n.value for n in needs.value if isinstance(n, ScalarNode)]
    return []


def needed_jobs(wf: Workflow, job_id: str) -> list[str]:
    """Every job ``job_id`` needs, directly or further up, nearest first."""
    jobs = wf.job
    found: list[str] = []
    queue = needs(jobs.get(job_id))
    while queue:
        name = queue.pop(0)
        if name in found or name == job_id or name not in jobs:
            continue
        found.append(name)
        queue.extend(needs(jobs[name]))
    return found
