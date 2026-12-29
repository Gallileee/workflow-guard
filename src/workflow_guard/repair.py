"""``--fix`` for the findings that need no answer from a person: WG004, WG008 and WG006.

**A value pasted into a script** (WG004, WG008) moves to the step's ``env:``, and the script reads
the variable::

    - run: echo "Title: ${{ github.event.issue.title }}"

    - env:
        ISSUE_TITLE: ${{ github.event.issue.title }}
      run: echo "Title: $ISSUE_TITLE"

Only in ``run:`` steps for bash or sh and in ``actions/github-script``; ``quoting`` says how the
variable is written, or why it can't be.

**A checkout that keeps its token** (WG006) gets ``persist-credentials: false``, if the job's token
can't write to the repository and no step in sight uses git with the remote.

What isn't certain stays, with the reason. The edits are made in the text, so every other byte
stays too; the result is parsed again and has to be the old workflow plus exactly these changes.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from .expressions import ExpressionError, find_expressions, tokenize
from .quoting import Edit, Place, Unclear, in_javascript, in_shell
from .rules import Paste, keeps_credentials, pasted_secrets, pasted_text
from .scripts import GITHUB_SCRIPT, action_name
from .workflow import Step, Workflow, WorkflowError, get, items, key_node, scalar


@dataclass(frozen=True)
class Note:
    """What was done, or why nothing was, about one finding."""

    line: int
    rule_id: str
    text: str


@dataclass
class Repair:
    text: str
    fixed: list[Note] = field(default_factory=list)
    kept: list[Note] = field(default_factory=list)


@dataclass
class _Change:
    """The edits of one step, and what they make of it."""

    step: Step
    edits: list[Edit]
    notes: list[Note]
    script: ScalarNode | None = None
    new_script: str = ""
    env: dict[str, str] = field(default_factory=dict)


class _Kept(Exception):
    """Why something isn't fixed."""


def repair(text: str, wf: Workflow, ignore: frozenset[str] = frozenset()) -> Repair:
    """``wf`` is ``text`` parsed with ``exact_marks``, and linked with the files checked with it."""
    result = Repair(text)
    changes: list[_Change] = []
    pastes: dict[int, list[Paste]] = {}
    for rule_id, found in (("WG004", pasted_text), ("WG008", pasted_secrets)):
        if rule_id not in ignore:
            for paste in found(wf):
                if not wf.is_ignored(paste.line, rule_id):
                    pastes.setdefault(id(paste.script.node), []).append(paste)
    for group in pastes.values():
        changes += _move_to_env(text, wf, group, result.kept)
    if "WG006" not in ignore:
        changes += _drop_credentials(text, wf, result.kept)

    good = changes
    if changes and not _as_planned(text, wf, changes):
        good = [c for c in changes if _as_planned(text, wf, [c])]
        if not _as_planned(text, wf, good):
            good = []
    for change in changes:
        if any(change is c for c in good):
            result.fixed += change.notes
        else:
            why = "the edited file would not read as intended"
            result.kept += [Note(n.line, n.rule_id, why) for n in change.notes]
    result.text = apply_edits(text, [e for c in good for e in c.edits])
    result.fixed.sort(key=lambda n: (n.line, n.rule_id))
    result.kept.sort(key=lambda n: (n.line, n.rule_id))
    return result


def apply_edits(text: str, edits: list[Edit]) -> str:
    for start, end, new in sorted(set(edits), reverse=True):
        text = text[:start] + new + text[end:]
    return text


# --- checking the result ----------------------------------------------------------------------------


def nested(node: Node, seen: dict[int, list]) -> list:
    """A node as nested lists that can be compared and changed; an alias stays the same list."""
    if id(node) not in seen:
        seen[id(node)] = plain = [node.tag]
        if isinstance(node, MappingNode):
            plain += [[nested(k, seen), nested(v, seen)] for k, v in node.value]
        elif isinstance(node, SequenceNode):
            plain += [nested(item, seen) for item in node.value]
        else:
            plain.append(node.value)
    return seen[id(node)]


def yaml_text(value: str) -> list:
    return ["tag:yaml.org,2002:str", value]


def _as_planned(text: str, wf: Workflow, changes: list[_Change]) -> bool:
    """Does the edited text read as the old one with these changes, and nothing else?"""
    try:
        new = Workflow.parse(
            apply_edits(text, [e for c in changes for e in c.edits]), wf.path, exact_marks=True
        )
    except WorkflowError:
        return False
    seen: dict[int, list] = {}
    want = nested(wf.root, seen)
    for change in changes:
        node = change.step.node
        key, added = "with", {"persist-credentials": ["tag:yaml.org,2002:bool", "false"]}
        if change.script is not None:
            seen[id(change.script)][1:] = [change.new_script]
            seen[id(change.script)][0] = "tag:yaml.org,2002:str"
            key, added = "env", {name: yaml_text(value) for name, value in change.env.items()}
        if not added:
            continue
        old = get(node, key)
        if old is None:
            seen[id(node)].append(
                [yaml_text(key), ["tag:yaml.org,2002:map", *([yaml_text(k), v] for k, v in added.items())]]
            )
        else:
            seen[id(old)] += [[yaml_text(k), v] for k, v in added.items()]
    return same(want, nested(new.root, {}))


def same(one: list, other: list) -> bool:
    return in_order(one) == in_order(other)


def in_order(plain: list) -> list:
    """With the keys of mappings in order: where a new one was put doesn't matter."""
    if plain[0] == "tag:yaml.org,2002:map":
        pairs = [[in_order(k), in_order(v)] for k, v in plain[1:]]
        return [plain[0], *sorted(pairs, key=lambda pair: repr(pair[0]))]
    return [plain[0], *(in_order(p) if isinstance(p, list) else p for p in plain[1:])]


# --- WG004 and WG008: from the script to env: ---------------------------------------------------------

_LINUX = re.compile(r"ubuntu|linux|macos|debian|alpine|fedora", re.IGNORECASE)
_SHELL = re.compile(r"(?:/\S*/)?(?:ba)?sh(?:\s.*)?$")


def _move_to_env(text: str, wf: Workflow, pastes: list[Paste], kept: list[Note]) -> Iterator[_Change]:
    """The change for one script; ``pastes`` are its findings."""
    step, node = pastes[0].step, pastes[0].script.node

    def keep(paste: Paste, why: str) -> None:
        kept.append(Note(paste.line, paste.rule_id, f"{_shown(paste)} stays in the script: {why}"))

    try:
        places = _places(wf, pastes[0])
        positions = _positions(text, node)
        env_node = get(step.node, "env")
        _check_in_step(wf, step, node, env_node, get(step.node, "with"))
        if env_node is not None and (not isinstance(env_node, MappingNode) or not env_node.value):
            raise _Kept("the step's 'env:' isn't a list of names")
    except _Kept as e:
        for paste in pastes:
            keep(paste, str(e))
        return
    edits: set[Edit] = set()
    env: dict[str, str] = {}
    notes, done = [], {}
    for paste in pastes:
        start = paste.expr.start
        if start not in done:
            try:
                if why := places[start].refusal(
                    _one_text(paste), _is_pattern(wf, paste), _is_several(wf, paste)
                ):
                    raise _Kept(why)
                name, value = _variable(wf, paste, env)
            except _Kept as e:
                keep(paste, str(e))
                continue
            if value:
                env[name] = value
            done[start] = name
            edits |= set(places[start].edits(name))
        verb = "moved to env:" if done[start] in env else "read from env:"
        notes.append(Note(paste.line, paste.rule_id, f"{_shown(paste)} {verb} {done[start]}"))
    if not notes:
        return
    try:
        in_file = [_in_file(edit, positions, node) for edit in edits]
        if env:
            in_file.append(
                _env_edit(text, step, "with" if pastes[0].script.action or _is_js(paste) else "run", env)
            )
    except _Kept as e:
        for paste in pastes:
            if paste.expr.start in done:
                keep(paste, str(e))
        return
    yield _Change(step, in_file, notes, node, apply_edits(node.value, list(edits)), env)


def _shown(paste: Paste) -> str:
    return "${{ " + " ".join(paste.expr.inner.split()) + " }}"


def _is_js(paste: Paste) -> bool:
    return paste.script.where != "run" and action_name(paste.step.uses) == GITHUB_SCRIPT


def _places(wf: Workflow, paste: Paste) -> dict[int, Place]:
    """The place of every expression in the script, by where it starts."""
    script = paste.script.node.value
    exprs = list(find_expressions(script))
    if _is_js(paste):
        if paste.script.where.lower() != "with.script":
            raise _Kept("only the 'script' input is known to be JavaScript")
        read = in_javascript
    elif paste.script.where == "run":
        _check_shell(wf, paste.step)
        read = in_shell
    else:
        raise _Kept(f"a variable has to reach the script of {paste.script.action} in its own way")
    try:
        return {e.start: place for e, place in zip(exprs, read(script, exprs), strict=True)}
    except (Unclear, RecursionError):
        raise _Kept("the quotes in the script don't add up") from None


def _check_shell(wf: Workflow, step: Step) -> None:
    job = wf.job.get(step.job_id)
    for node in (step.node, get(get(job, "defaults"), "run"), get(get(wf.root, "defaults"), "run")):
        if (shell := scalar(get(node, "shell"))) is not None:
            if _SHELL.match(shell):
                return
            raise _Kept(f"only bash and sh scripts are fixed, this one is for '{shell}'")
    if wf.is_action:
        raise _Kept("the step has no 'shell:'")
    if get(job, "container") is not None:
        return
    unsure = _Kept(
        "the runner may be Windows, where scripts are PowerShell; add 'shell: bash' if they aren't"
    )
    labels = _labels(job, get(job, "runs-on"))
    if not labels or not all(_LINUX.search(label) and "${{" not in label for label in labels):
        raise unsure


def _labels(job: Node | None, node: Node | None) -> list[str]:
    """The runners a job can get; for ``${{ matrix.os }}`` one for each value. One label of
    several is enough to know the system, so the first known one stands for a list."""
    if isinstance(node, MappingNode):
        node = get(node, "labels")
    if isinstance(node, SequenceNode):
        labels = [label for item in node.value for label in _labels(job, item)]
        return [label for label in labels if _LINUX.search(label) and "${{" not in label][:1] or labels
    value = (scalar(node) or "").strip()
    if match := re.fullmatch(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}", value):
        matrix = get(get(job, "strategy"), "matrix")
        values = [get(matrix, match[1])]
        include = get(matrix, "include")
        if isinstance(include, SequenceNode):
            values += [get(item, match[1]) for item in include.value]
        elif include is not None:
            return ["?"]  # only known when the workflow runs
        found: list[str] = []
        for node in values:
            for item in node.value if isinstance(node, SequenceNode) else [node] if node else []:
                found.append(scalar(item) or "?")
        return found
    return [value] if value else []


_ARGUMENTS = re.compile(r"ARGS?\b|ARGUMENT|OPT|FLAG|PARAM|EXTRA|CMD|COMMAND|LIST", re.IGNORECASE)


def _one_text(paste: Paste) -> bool:
    """A title, a name or a secret, not several arguments. An expression with operators or functions
    may put arguments together."""
    first, *rest = paste.path.segments
    if not re.fullmatch(r"\s*[\w.-]+\s*", paste.expr.inner) or first not in ("github", "secrets"):
        return False
    return rest[:2] != ["event", "inputs"] and not (first == "secrets" and _ARGUMENTS.search(rest[-1]))


def _is_several(wf: Workflow, paste: Paste) -> bool:
    path = paste.path.segments
    return path[0] == "inputs" and (
        _ARGUMENTS.search(path[-1]) is not None or any(" " in d.strip() for d in _defaults(wf, path))
    )


def _is_pattern(wf: Workflow, paste: Paste) -> bool:
    """May the value be a pattern for file names (``*.txt``)?"""
    name = paste.path.segments[-1]
    return bool(re.search(r"files|glob|pattern|paths|includ|exclud", name)) or any(
        re.search(r"[*?\[]", default) for default in _defaults(wf, paste.path.segments)
    )


# Names a tool may read: a new variable must not be called like that by chance. Not INPUT_ either: the
# runner sets INPUT_SCRIPT and the like for an action's own inputs.
_PREFIX = {"inputs": "IN", "secrets": "SECRET", "steps": "STEP", "needs": "JOB", "matrix": "MATRIX"}
_SETS = (
    r"(?<![\w$]){0}(?:\[[^]]*\])?\+?="
    r"|\b(?:read|unset|local|declare|mapfile|readarray|for|printf\s+-v)\b[^\n;|&]*\b{0}\b"
)
"""A script that gives the variable ``{0}`` another value."""


def _variable(wf: Workflow, paste: Paste, env: dict[str, str]) -> tuple[str, str]:
    """The variable's name, and its value for ``env:`` ("" if the script already has it)."""
    inner = paste.expr.inner.strip()
    if "\n" in inner:
        raise _Kept("it goes over several lines")
    path, script = paste.path.segments, paste.script.node.value
    own = {k: scalar(v) for k, v in items(get(paste.step.node, "env"))}
    if path[0] == "env" and (match := re.fullmatch(r"env\.([A-Za-z_]\w*)", inner, re.IGNORECASE)):
        name = match[1]
        if paste.taint is not None and paste.taint.via:
            known = paste.taint.via[-1].split(" ", 1)[0].removeprefix("env.").removeprefix("$")
            name = known if known.lower() == name.lower() else name
        if re.search(_SETS.format(re.escape(name)), script):
            raise _Kept(f"the script changes ${name}")
        return name, ""
    if any(t.kind == "NAME" and t.value.lower() == "env" for t in _tokens(inner)):
        raise _Kept("in 'env:' it could not see the step's own variables")
    if paste.path.function == "tojson" and len(path) < 3:
        raise _Kept("all of it may be too long for a variable; pass the fields the script needs")
    _check_default(wf, path)
    value = f"${{{{ {inner} }}}}"
    for name, known in {**own, **env}.items():
        if (
            known is not None
            and re.fullmatch(r"[A-Za-z_]\w*", name)
            and known.replace(" ", "") == value.replace(" ", "")
        ):
            if not re.search(_SETS.format(re.escape(name)), script):
                return name, env.get(name, "")

    parts = [p for p in path if p not in ("*", "outputs", "event")]
    if parts[0] in _PREFIX:
        parts[0] = _PREFIX[parts[0]]
    elif parts[0] == "github" and len(parts) > 1:
        parts = parts[1:]
    base = re.sub(r"\W+", "_", "_".join(parts)).strip("_").upper()
    if paste.path.function == "tojson":
        base += "_JSON"
    if "_" not in base or base[0].isdigit():
        base = f"EVENT_{base}"
    taken = {
        name for level in (wf.root, wf.job.get(paste.step.job_id)) for name, _ in items(get(level, "env"))
    }
    taken |= {*own, *env}
    for step in wf.job_steps(paste.step.job_id):  # also what an earlier step writes to $GITHUB_ENV
        for node in (get(step.node, "run"), get(get(step.node, "with"), "script")):
            taken |= set(re.findall(r"\w+", scalar(node) or ""))
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    return name, value


def _tokens(inner: str) -> list:
    try:
        return tokenize(inner)
    except ExpressionError:
        raise _Kept("it isn't a valid expression") from None


def _defaults(wf: Workflow, path: tuple[str, ...]) -> Iterator[str]:
    """What the input ``path`` names is when the caller doesn't say."""
    if path[0] == "inputs" and len(path) > 1:
        events = [get(get(wf.root, "on"), event) for event in ("workflow_call", "workflow_dispatch")]
        for declared in (get(node, "inputs") for node in (wf.root, *events)):
            for name, about in items(declared):
                if name.lower() == path[1]:
                    yield scalar(get(about, "default")) or ""


def _check_default(wf: Workflow, path: tuple[str, ...]) -> None:
    """An input whose default is written for the shell (``$HOME/bin``, ``~/x``) needs the paste."""
    if any(re.search(r"[$`]|^~", default) for default in _defaults(wf, path)):
        raise _Kept("the input's default is written for the shell")


# --- edits in the YAML text ---------------------------------------------------------------------------


def _check_in_step(wf: Workflow, step: Step, *parts: Node | None) -> None:
    """The step and ``parts`` of it have to be written once, and for this step only."""
    if step.node.flow_style:
        raise _Kept("the step is written in {...}")
    for part in parts:
        if part is None:
            continue
        users = {id(s.node) for s in wf.steps() for n in _values(s.node) if n is part}
        inside = step.node.start_mark.index <= part.start_mark.index < step.node.end_mark.index
        if len(users) > 1 or not inside:
            raise _Kept("it is shared with another step (a YAML alias)")
        if isinstance(part, MappingNode) and any(scalar(k) == "<<" for k, _ in part.value):
            raise _Kept("it is shared with another step (a YAML alias)")


def _values(step: Node) -> Iterator[Node]:
    """What a step's keys hold, and the inputs under ``with:``."""
    for key, value in items(step):
        yield value
        if key == "with":
            yield from (v for _, v in items(value))


def _positions(text: str, node: ScalarNode) -> list[int]:
    """For each character of the script, where it is in the file. YAML changes only white space
    in a script without escapes, so the other characters are found one after the other."""
    start, end = node.start_mark.index, node.end_mark.index
    if node.style in ("|", ">"):
        start = text.index("\n", start) + 1
    elif node.style in ("'", '"'):
        start, end = start + 1, end - 1
    found, at = [], start
    for c in node.value:
        if c.isspace():
            found.append(at)
            continue
        while at < end and text[at].isspace():
            at += 1
        if at >= end or text[at] != c:
            raise _Kept("the script is written with YAML escapes")
        found.append(at)
        at += 1
    return found


def _in_file(edit: Edit, positions: list[int], node: ScalarNode) -> Edit:
    start, end, new = edit
    if node.style == "'":
        new = new.replace("'", "''")
    elif node.style == '"':
        new = new.replace("\\", "\\\\").replace('"', '\\"')
    return positions[start], positions[end - 1] + 1, new


def line_break(text: str, at: int) -> str:
    """The line break at the end of the line of ``text[at]`` (of the one before, at the end)."""
    end = text.find("\n", at)
    end = text.rfind("\n") if end < 0 else end
    return "\r\n" if text[max(end - 1, 0) : end] == "\r" else "\n"


def _yaml(value: str, flow: bool = False) -> str:
    if flow or ": " in value or " #" in value:
        return "'" + value.replace("'", "''") + "'"
    return value


def _env_edit(text: str, step: Step, before: str, env: dict[str, str]) -> Edit:
    """New lines at the top of the step's ``env:``, or an ``env:`` before its ``run:``/``with:``."""
    br = line_break(text, step.node.start_mark.index)
    if (old := get(step.node, "env")) is not None:
        at = old.value[0][0].start_mark
        if old.flow_style:
            return at.index, at.index, "".join(f"{k}: {_yaml(v, True)}, " for k, v in env.items())
        return at.index, at.index, "".join(f"{k}: {_yaml(v)}{br}{' ' * at.column}" for k, v in env.items())
    at = key_node(step.node, before).start_mark
    deeper = " " * (at.column + _indent(step))
    lines = "".join(f"{deeper}{k}: {_yaml(v)}{br}" for k, v in env.items())
    return at.index, at.index, f"env:{br}{lines}{' ' * at.column}"


def _indent(step: Step) -> int:
    """How far the step's own mappings are indented; two spaces if it has none."""
    for key, value in step.node.value:
        if isinstance(value, MappingNode) and value.value and not value.flow_style:
            return max(value.value[0][0].start_mark.column - key.start_mark.column, 1)
    return 2


# --- WG006: persist-credentials: false ------------------------------------------------------------------

_GIT = re.compile(r"(?m)^(?P<line>.*?)(?:(?<=bin/)|(?<![\w./-]))git(?![\w/-]|\.\w)(?P<rest>[^\n;|&)]*)")
_INSTALLS = re.compile(r"\b(?:install|apk|add|brew|choco|yum|dnf|pacman)\b")
_GIT_OPTIONS = re.compile(r"\s+(?:-[Cc]\s+(?:\"[^\"]*\"|'[^']*'|\S+)|--?[\w-]+(?:=\S+)?)")
_GIT_LOCAL = {
    *("add", "am", "apply", "archive", "blame", "branch", "cat-file", "check-ignore", "checkout", "clean"),
    *("cherry-pick", "commit", "commit-tree", "config", "describe", "diff", "diff-index", "diff-tree"),
    *("for-each-ref", "format-patch", "gc", "grep", "hash-object", "init", "log", "ls-files", "ls-tree"),
    *("merge-base", "mv", "name-rev", "notes", "read-tree", "reflog", "reset", "restore", "rev-list"),
    *("rev-parse", "rm", "shortlog", "show", "show-ref", "stash", "status", "switch", "symbolic-ref", "tag"),
    *("update-index", "var", "verify-commit", "verify-tag", "version", "whatchanged", "write-tree"),
}
"""git commands that never talk to the remote."""
_PUSHES = re.compile(
    r"\bgh\s+(?:pr\s+(?:checkout|create|merge)|repo\s+(?:sync|clone|fork))\b|\b(?:semantic-release|release-it"
    r"|standard-version|np|lerna|changesets?|goreleaser|bump2version|bumpversion|bumpp|gh-pages|mike)\b"
    r"|\bnx\s+(?:release|affected)|\bcz\s+bump|\bmvn\b.*\brelease:|\bcargo\s+(?:release|workspaces)"
)
_USES_GIT = re.compile(
    r"changed-files|paths-filter|auto-commit|create-pull-request|git-push|github-push|gh-pages|pages-deploy"
    r"|semantic-release|release-please|changesets|nx-set-shas|add-and-commit|rebase|backport|merge|submodule"
    r"|super-linter|chart-releaser|gitleaks|trufflehog|git-",
    re.IGNORECASE,
)
_OWN_ACCESS = ("token", "ssh-key", "filter", "sparse-checkout", "repository", "submodules", "lfs")
"""Inputs of a checkout that say it isn't only for reading the files of this commit once."""


def _drop_credentials(text: str, wf: Workflow, kept: list[Note]) -> Iterator[_Change]:
    for step in wf.steps():
        if not keeps_credentials(step):
            continue
        uses = get(step.node, "uses")
        line = uses.start_mark.line + 1
        if wf.is_ignored(line, "WG006"):
            continue
        try:
            _check_token_unused(wf, step)
            _check_in_step(wf, step, uses, get(step.node, "with"))
            edit = _credentials_edit(text, step)
        except _Kept as e:
            kept.append(Note(line, "WG006", f"the checkout keeps its token: {e}"))
            continue
        yield _Change(step, [edit], [Note(line, "WG006", "added persist-credentials: false")])


def _check_token_unused(wf: Workflow, step: Step) -> None:
    if step.with_value("persist-credentials") is not None:
        raise _Kept("the step asks for it")
    for name, _ in items(get(step.node, "with")):
        if name.lower() in _OWN_ACCESS:
            raise _Kept(f"'{name}:' may need it")
    if wf.is_action:
        raise _Kept("the workflows that use this action may push")
    permissions = get(wf.job.get(step.job_id), "permissions") or get(wf.root, "permissions")
    if permissions is None:
        raise _Kept("nothing says what the job's token may do; add 'permissions:' first")
    allowed = scalar(permissions) or scalar(get(permissions, "contents")) or "none"
    if allowed not in ("read", "none", "read-all"):
        raise _Kept("the job may write to the repository, so a later step may push")
    for other in wf.job_steps(step.job_id):
        if command := _git_with_remote(scalar(get(other.node, "run")) or ""):
            raise _Kept(f"a step runs '{command}'")
        if (other.uses or "").startswith("./"):
            raise _Kept(f"what {other.uses} does with git isn't checked")
        if _USES_GIT.search(action_name(other.uses)):
            raise _Kept(f"{action_name(other.uses)} may need it")
        if action_name(other.uses) == GITHUB_SCRIPT and re.search(
            r"\bgit\b", other.with_value("script") or ""
        ):
            raise _Kept("a github-script runs git")


def _git_with_remote(script: str) -> str:
    """The command in a script that may use the remote ("" if there is none)."""
    script = re.sub(r"\\\r?\n\s*", " ", script)
    script = re.sub(r"(?m)^\s*#.*$", "", script)
    script = re.sub(r"(?<![\w./-])git(?![\w/-]|\.\w)", "\ngit", script)  # each on a line of its own
    before = ""
    if re.search(r"\n?git[\"']?\)[\"']?[ \t]+[a-z-]", script):
        return "$(... git) ..."
    for line in script.split("\n"):
        match = _GIT.match(line)
        if match is None:
            before = line
            continue
        rest = match["rest"]
        if _INSTALLS.search(before) or (not rest.strip(" \"'") and "xargs" not in before):
            continue  # a package's name, or only a word
        while option := _GIT_OPTIONS.match(rest):
            rest = rest[option.end() :]
        name = (re.match(r"\s+([a-z][\w-]*)", rest) or [""] * 2)[1]
        if name not in _GIT_LOCAL:
            return " ".join(f"git{match['rest']}".split())
    match = _PUSHES.search(script)
    return " ".join(match[0].split()) if match else ""


def _credentials_edit(text: str, step: Step) -> Edit:
    uses, given = get(step.node, "uses"), get(step.node, "with")
    br = line_break(text, uses.start_mark.index)
    if given is None:
        column = key_node(step.node, "uses").start_mark.column
        at = text.find("\n", uses.end_mark.index)
        new = f"{' ' * column}with:{br}{' ' * (column + _indent(step))}persist-credentials: false"
        return (len(text), len(text), f"{br}{new}") if at < 0 else (at + 1, at + 1, f"{new}{br}")
    if not isinstance(given, MappingNode) or not given.value:
        raise _Kept("the step's 'with:' isn't a list of inputs")
    at = given.value[0][0].start_mark
    end = ", " if given.flow_style else f"{br}{' ' * at.column}"
    return at.index, at.index, f"persist-credentials: false{end}"
