"""``--fix`` for WG002 and WG003: the ``permissions:`` each job needs, written into the workflow.

``permissions.py`` works them out. What most jobs need goes to the top, a job that needs more gets its
own::

    permissions:
      contents: read

    jobs:
      test: ...
      release:
        runs-on: ubuntu-latest
        permissions:
          contents: write
        steps: ...

Only when every job in question is understood: a missing permission breaks a workflow.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from yaml.nodes import MappingNode, Node, ScalarNode

from .permissions import WRITE_ALL, because, needs_of, text_of, without_own
from .quoting import Edit
from .repair import Note, Repair, apply_edits, line_break, nested, same, yaml_text
from .workflow import Workflow, WorkflowError, get, key_node, scalar

_BASE = {"contents": "read"}


class _Kept(Exception):
    """Why nothing is changed."""


@dataclass
class _Plan:
    edits: list[Edit] = field(default_factory=list)
    top: dict[str, str] | None = None
    jobs: dict[str, dict[str, str]] = field(default_factory=dict)


def grant(text: str, wf: Workflow, ignore: frozenset[str] = frozenset()) -> Repair:
    """``wf`` is ``text`` parsed with ``exact_marks`` and linked with the files checked with it."""
    result = Repair(text)
    if wf.is_action:
        return result
    top, rest = get(wf.root, "permissions"), without_own(wf)
    asks: list[tuple[str, Node, list[str]]] = []
    if top is None and rest:
        asks.append(("WG002", key_node(wf.root, "jobs") or wf.root, rest))
    elif scalar(top) == WRITE_ALL:
        asks.append(("WG003", top, rest))
    asks += [
        ("WG003", node, [job_id])
        for job_id, job in wf.jobs()
        if scalar(node := get(job, "permissions")) == WRITE_ALL and node is not None
    ]
    plan = _Plan()
    for rule_id, node, job_ids in asks:
        line = node.start_mark.line + 1
        if rule_id in ignore or wf.is_ignored(line, rule_id):
            continue
        part = _Plan()
        try:
            notes = _write(text, wf, rule_id, node, job_ids, part)
            _check(text, wf, part)
        except _Kept as e:
            result.kept.append(Note(line, rule_id, str(e)))
            continue
        plan.edits += part.edits
        plan.jobs |= part.jobs
        plan.top = part.top if part.top is not None else plan.top
        result.fixed += [Note(line, rule_id, note) for note in notes]
    if plan.edits:
        _check(text, wf, plan)
        result.text = apply_edits(text, plan.edits)
    return result


def _write(text: str, wf: Workflow, rule_id: str, node: Node, job_ids: list[str], plan: _Plan) -> list[str]:
    if wf.is_reusable and rule_id == "WG002":
        raise _Kept(
            "a reusable workflow may not ask for more than its callers allow; add 'permissions:' by hand"
        )
    _check_place(wf, wf.root)
    needs = {job_id: needs_of(wf, job_id) for job_id in job_ids}
    for job_id, found in needs.items():
        if found.unknown:
            line, why = found.unknown[0]
            raise _Kept(f"what job '{job_id}' needs can't be worked out (line {line}: {why})")
    wanted = {job_id: found.scopes for job_id, found in needs.items()}
    at_top = rule_id == "WG002" or node is get(wf.root, "permissions")
    if not at_top:
        plan.jobs, plan.edits = wanted, [_instead(text, wf.job[job_ids[0]], node, wanted[job_ids[0]])]
        return [f"job '{job_ids[0]}' gets {text_of(wanted[job_ids[0]])}{because(needs[job_ids[0]])}"]

    same_for_all = len({text_of(w) for w in wanted.values()}) == 1
    small = [w for w in wanted.values() if w == _BASE or not w]
    base = next(iter(wanted.values())) if same_for_all else (_BASE if _BASE in small else {})
    plan.top = dict(base)
    plan.edits.append(
        _before(text, wf.root, "jobs", base, apart=True)
        if rule_id == "WG002"
        else _instead(text, wf.root, node, base)
    )
    notes = [f"added permissions: {text_of(base)}" if rule_id == "WG002" else f"now {text_of(base)}"]
    for job_id, scopes in wanted.items():
        if scopes and scopes != base:
            plan.jobs[job_id] = scopes
            job = wf.job[job_id]
            _check_place(wf, job)
            plan.edits.append(
                _before(text, job, "steps" if get(job, "steps") is not None else "uses", scopes)
            )
            notes.append(f"job '{job_id}' gets {text_of(scopes)}{because(needs[job_id])}")
    return notes


def _check_place(wf: Workflow, mapping: Node | None) -> None:
    if not isinstance(mapping, MappingNode) or mapping.flow_style:
        raise _Kept("it is written in {...}")
    if any(isinstance(k, ScalarNode) and k.value == "<<" for k, _ in mapping.value) or (
        mapping is not wf.root and sum(job is mapping for _, job in wf.jobs()) > 1
    ):
        raise _Kept("a job is shared with another one (a YAML alias)")


def _lines(scopes: dict[str, str], indent: str, br: str) -> str:
    return "".join(f"{indent}{scope}: {scopes[scope]}{br}" for scope in sorted(scopes))


def _before(text: str, mapping: Node, key: str, scopes: dict[str, str], apart: bool = False) -> Edit:
    """``permissions:`` on lines of its own before a key and the comments right above it."""
    node = key_node(mapping, key)
    if node is None:
        raise _Kept(f"it has no '{key}:'")
    column, br = node.start_mark.column, line_break(text, node.start_mark.index)
    at = node.start_mark.index - column
    if text[at : node.start_mark.index].strip():
        raise _Kept(f"'{key}:' isn't at the start of its line")
    while at > 0:
        start = text.rfind("\n", 0, at - 1) + 1
        if not text[start:at].lstrip(" \t").startswith("#"):
            break
        at = start
    margin = " " * column
    body = f"{margin}permissions: {{}}{br}"
    if scopes:
        body = f"{margin}permissions:{br}{_lines(scopes, margin + '  ', br)}"
    previous = text[text.rfind("\n", 0, max(at - 1, 0)) + 1 : at]
    if apart and at > 0 and not previous.strip():
        body += br
    return at, at, body


def _instead(text: str, mapping: Node, value: Node, scopes: dict[str, str]) -> Edit:
    """In the place of ``write-all``."""
    key = key_node(mapping, "permissions")
    if key is None or key.start_mark.line != value.start_mark.line:
        raise _Kept("'write-all' isn't on the line of its key")
    colon = text.index(":", key.end_mark.index)
    if text[colon + 1 : value.start_mark.index].strip():
        raise _Kept("it is shared with another job (a YAML alias)")
    if not scopes:
        return colon + 1, value.end_mark.index, " {}"
    br = line_break(text, key.start_mark.index)
    lines = _lines(scopes, " " * (key.start_mark.column + 2), br)
    return colon + 1, value.end_mark.index, br + lines.removesuffix(br)


def _check(text: str, wf: Workflow, plan: _Plan) -> None:
    """The edited text has to read as the old one with these permissions, and nothing else."""
    _check_place(wf, wf.root)
    for job_id in plan.jobs:
        _check_place(wf, wf.job[job_id])
    try:
        new = Workflow.parse(apply_edits(text, plan.edits), wf.path, exact_marks=True)
    except WorkflowError:
        raise _Kept("the edited file would not read as intended") from None
    seen: dict[int, list] = {}
    want = nested(wf.root, seen)
    changes = [(wf.root, plan.top), *((wf.job[job_id], scopes) for job_id, scopes in plan.jobs.items())]
    for mapping, scopes in changes:
        if scopes is None:
            continue
        given = ["tag:yaml.org,2002:map", *([yaml_text(s), yaml_text(level)] for s, level in scopes.items())]
        pairs = seen[id(mapping)]
        pairs[1:] = [pair for pair in pairs[1:] if pair[0] != yaml_text("permissions")]
        pairs.append([yaml_text("permissions"), given])
    if not same(want, nested(new.root, {})):
        raise _Kept("the edited file would not read as intended")
