"""What a run of a workflow does, written out: called workflows and local actions in their place.

A release is often split over files: ``./.github/actions/setup`` restores a cache, ``build.yml``
uploads what it built, ``release.yml`` publishes it. ``jobs_of`` lists the jobs of one run with
those of called workflows among them, ``steps_of`` the steps of a job with those of local composite
actions among them. Each comes with the ``Run`` it sees: the event and the ref are the caller's,
``inputs.*`` is what the caller passes.

Only files checked together are followed (see ``project.Project``). A file that calls itself is
followed once, and what is written out has a limit, since a few files that call each other twice
stand for millions of steps.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property

from yaml.nodes import MappingNode, Node, SequenceNode

from .conditions import EVENT_NAME, UNKNOWN, evaluate, parse, text_value, truthy
from .expressions import ExpressionError, find_expressions
from .workflow import Step, Workflow, get, items, needed_jobs, scalar

_MAX_LEVELS = 10
"""How deep GitHub lets workflows call workflows, and composite actions use each other."""
_MAX_STEPS = 2_000
"""Steps of local actions written out in one job."""
_MAX_JOBS = 500
"""Jobs of called workflows written out in one run."""
_MAX_RUNS = 50
"""Runs of a called workflow, over all its callers."""
_MAX_CALLERS = 200
"""Calls looked at to find them, callers of callers included."""


@dataclass(frozen=True, eq=False)
class Run:
    """What expressions see in one run: the value of a path such as ``("github", "ref")``."""

    known: Mapping[tuple[str, ...], object] = field(default_factory=dict)
    called: bool = False
    """In a called workflow or an action: every input is in ``known``."""

    def __call__(self, path: tuple[str, ...]) -> object:
        if path in self.known:
            return self.known[path]
        return None if self.called and len(path) == 2 and path[0] == "inputs" else UNKNOWN

    @cached_property
    def key(self) -> frozenset[tuple[tuple[str, ...], str]]:
        return frozenset((path, repr(value)) for path, value in self.known.items())


# --- the runs a workflow can have ----------------------------------------------------------------

_TAG = "refs/tags/v1.2.3"
_BRANCHES = ("main", "master")


def _run(event: str, ref: str) -> Run:
    return Run(
        {
            EVENT_NAME: event,
            ("github", "ref"): ref,
            ("github", "ref_type"): "tag" if ref.startswith("refs/tags/") else "branch",
            ("github", "ref_name"): ref.split("/", 2)[2],
        }
    )


def runs(wf: Workflow) -> Iterator[Run]:
    """One example of each kind of run in which a release could happen. Pull requests are left out:
    what they build isn't released, and the caches they save stay with the pull request.

    A called workflow has a run whose caller isn't known, then those its checked callers start."""
    seen = set()
    for run in _runs(wf, (), [_MAX_CALLERS]):
        if run.key not in seen:
            seen.add(run.key)
            yield run
            if len(seen) == _MAX_RUNS:
                return


def _runs(wf: Workflow, inside: tuple[str, ...], left: list[int]) -> Iterator[Run]:
    on = get(wf.root, "on")
    for event in sorted(wf.triggers() - {"pull_request", "merge_group"}):
        if event == "workflow_call":
            yield Run()
            if wf.project is not None and wf.key not in inside and len(inside) < _MAX_LEVELS:
                for caller, job in wf.project.callers(wf):
                    left[0] -= 1
                    if left[0] < 0:
                        break
                    for run in _runs(caller, (*inside, wf.key), left):
                        if run.known and may_run(job, run):
                            yield called(wf, job, run)
            continue
        if event == "release":
            yield _run(event, _TAG)
            continue
        branches = list(_BRANCHES)
        if event == "push":
            push = get(on, "push")
            tags = any(get(push, key) is not None for key in ("tags", "tags-ignore"))
            listed = get(push, "branches")
            if tags or (listed is None and get(push, "branches-ignore") is None):
                yield _run(event, _TAG)
            if tags and listed is None and get(push, "branches-ignore") is None:
                continue  # only tags
            if isinstance(listed, SequenceNode):
                named = [scalar(n) or "" for n in listed.value]
                branches = [n for n in named if n and not re.search(r"[*?!\[+]", n)] or branches
        for branch in branches:
            yield _run(event, f"refs/heads/{branch}")


def may_run(node: Node | None, run: Run) -> bool:
    """The ``if:`` of a step or job isn't certainly false in this run."""
    text = (scalar(get(node, "if")) or "").strip()
    if text.startswith("${{") and text.endswith("}}") and text.count("${{") == 1:
        text = text[3:-2]
    if not text.strip():
        return True
    try:
        return truthy(evaluate(parse(text), run)) is not False
    except ExpressionError:
        return True


# --- inputs --------------------------------------------------------------------------------------


def text_of(text: str, run: Run) -> object:
    """``text`` with its ``${{ }}`` filled in, or UNKNOWN."""
    parts, pos = [], 0
    for expr in find_expressions(text):
        try:
            value = text_value(expr.inner, run)
        except ExpressionError:
            return UNKNOWN
        if value is UNKNOWN:
            return UNKNOWN
        parts += [text[pos : expr.start], str(value)]
        pos = expr.end
    return ("".join(parts) + text[pos:]).strip()


def input_text(step: Step, name: str, run: Run) -> object:
    """The text of an input in this run ("" when it's left out), or UNKNOWN."""
    text = ""
    for key, value in items(get(step.node, "with")):
        if key.lower() == name:
            text = scalar(value) or ""
    return text_of(text, run)


def called(callee: Workflow, call: Node, run: Run) -> Run:
    """The run as the called workflow or local action sees it; ``call`` is the job or step."""
    known = {path: value for path, value in run.known.items() if path[0] == "github"}
    passed = {name.lower(): value for name, value in items(get(call, "with"))}
    if callee.is_action:
        declared = get(callee.root, "inputs")
    else:
        declared = get(get(get(callee.root, "on"), "workflow_call"), "inputs")
    for name, spec in items(declared):
        given = passed.pop(name.lower(), None) or get(spec, "default")
        kind = "" if callee.is_action else (scalar(get(spec, "type")) or "").lower()
        known["inputs", name.lower()] = _typed(text_of(scalar(given) or "", run), kind)
    for name in passed:  # one the callee doesn't declare
        known["inputs", name] = UNKNOWN
    return Run(known, called=True)


def _typed(text: object, kind: str) -> object:
    """An action's inputs are always text; a workflow's have the type they are declared with."""
    if not isinstance(text, str):
        return UNKNOWN
    if kind == "boolean":
        return {"true": True, "false": False, "": False}.get(text.lower(), UNKNOWN)
    if kind == "number":
        try:
            number = float(text or 0)
        except ValueError:
            return UNKNOWN
        return number if math.isfinite(number) else UNKNOWN
    return text


# --- jobs and steps in one run -------------------------------------------------------------------


@dataclass(frozen=True)
class RunJob:
    wf: Workflow
    """The file the job is written in."""
    job_id: str
    run: Run
    path: tuple[str, ...]
    """The ids of the calling jobs, outermost first, then its own."""
    needs: frozenset[tuple[str, ...]]
    """The paths of the jobs that finish first; for a job that calls a workflow, all of that."""
    calls: tuple[MappingNode, ...]
    """The calling jobs, outermost first (that one is in the checked file)."""
    modes: tuple[str, ...]
    """Each ``cache-mode:`` that holds for it: its own or its file's, and those of its callers."""

    def after(self, other: RunJob) -> bool:
        return any(other.path[:n] in self.needs for n in range(1, len(other.path) + 1))


@dataclass(frozen=True)
class RunStep:
    wf: Workflow
    """The file the step is written in."""
    step: Step
    run: Run
    site: Step
    """The job's own step: this one, or the one that uses the local action it is in."""


def jobs_of(wf: Workflow, run: Run) -> list[RunJob]:
    """The jobs that may run, each called workflow's in place of the job that calls it."""
    found: list[RunJob] = []
    left = _MAX_JOBS

    def add(wf: Workflow, run: Run, outer: RunJob | None, inside: tuple[str, ...]) -> None:
        nonlocal left
        for job_id, node in wf.jobs():
            if outer is not None:
                left -= 1
                if left < 0:
                    return
            if not may_run(node, run):
                continue
            above = outer.path if outer else ()
            mode = scalar(get(node, "cache-mode") or get(wf.root, "cache-mode"))
            job = RunJob(
                wf,
                job_id,
                run,
                (*above, job_id),
                (outer.needs if outer else frozenset())
                | {(*above, name) for name in needed_jobs(wf, job_id)},
                outer.calls if outer else (),
                (*(outer.modes if outer else ()), *([mode] if mode else ())),
            )
            uses = scalar(get(node, "uses"))
            callee = wf.project.reusable_workflow(wf, uses) if uses and wf.project is not None else None
            if callee is None:
                found.append(job)
            elif callee.key not in inside and len(inside) <= _MAX_LEVELS:
                inner = RunJob(wf, job_id, run, job.path, job.needs, (*job.calls, node), job.modes)
                add(callee, called(callee, node, run), inner, (*inside, callee.key))

    add(wf, run, None, (wf.key,))
    return found


def steps_of(job: RunJob) -> list[RunStep]:
    """The job's steps that may run, each local composite action's in place of the step that uses it."""
    found: list[RunStep] = []
    left = _MAX_STEPS

    def add(wf: Workflow, steps: list[Step], run: Run, site: Step | None, inside: tuple[str, ...]) -> None:
        nonlocal left
        for step in steps:
            if site is not None:
                left -= 1
                if left < 0:
                    return
            if not may_run(step.node, run):
                continue
            callee = wf.project.local_action(wf, step.uses) if wf.project is not None else None
            if callee is None:
                found.append(RunStep(wf, step, run, site or step))
            elif callee.key not in inside and len(inside) < _MAX_LEVELS:
                inner = list(callee.steps())
                add(callee, inner, called(callee, step.node, run), site or step, (*inside, callee.key))

    add(job.wf, job.wf.job_steps(job.job_id), job.run, None, ())
    return found
