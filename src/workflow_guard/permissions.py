"""Which ``permissions:`` a job needs, read from the workflow, for WG002 and WG003.

The GITHUB_TOKEN reaches code in four ways: an action's input (given, or its default), the ``github`` of
``actions/github-script``, an ``env:`` or a paste in a script, and the credentials ``actions/checkout``
leaves for git. ``needs_of`` follows each of them through a job:

    - uses: actions/checkout@v7                      contents: read
    - uses: actions/github-script@v8
      with:
        script: github.rest.issues.addLabels(...)    issues: write
    - run: gh release upload "$TAG" dist/*           contents: write
      env: {GH_TOKEN: "${{ github.token }}"}

What an action or a command does with the token is in tables (``token_uses.py``,
``token_commands.py``, ``api.py``). Anything that isn't understood makes the job
*unknown*, with the reason: a wrong guess would break the workflow.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from yaml.nodes import MappingNode, Node, ScalarNode

from . import graphql, jscript
from .expressions import WILDCARD, ExpressionError, context_paths, find_expressions
from .flow import VALUE
from .scripts import GITHUB_SCRIPT, action_name, scripts
from .token_commands import GIT_PUSH, calls, graphql_needs, read_script, route_needs, wanted_for
from .token_uses import ACTIONS, SETUP, TOKENLESS
from .workflow import Step, Workflow, get, items, scalar

SCOPES = (
    *(
        "actions",
        "artifact-metadata",
        "attestations",
        "checks",
        "code-quality",
        "contents",
        "copilot-requests",
    ),
    *("deployments", "discussions", "id-token", "issues", "models", "packages", "pages", "pull-requests"),
    *("security-events", "statuses", "vulnerability-alerts"),
)
WRITE_ALL = "write-all"
_LEVELS = {"none": 0, "read": 1, "write": 2}


@dataclass
class Needs:
    scopes: dict[str, str] = field(default_factory=dict)
    """``{"contents": "read"}``."""
    why: dict[str, tuple[int, str]] = field(default_factory=dict)
    """For each of them, the line and what asks for that level."""
    unknown: list[tuple[int, str]] = field(default_factory=list)
    """The lines that aren't understood, and why. If there are any, ``scopes`` is only a part."""

    def add(self, wanted: str, line: int, what: str) -> None:
        """``wanted``: ``contents:read issues:write``."""
        for each in wanted.split():
            scope, level = each.split(":")
            if _LEVELS[level] > _LEVELS[self.scopes.get(scope, "none")]:
                self.scopes[scope] = level
                self.why[scope] = line, what

    def merge(self, other: Needs, line: int, what: str) -> None:
        for scope, level in other.scopes.items():
            self.add(f"{scope}:{level}", line, what)
        self.unknown += [(line, f"{what}: {why}") for _, why in other.unknown[:1]]


def text_of(scopes: Mapping[str, str]) -> str:
    """``contents: read, issues: write``, or ``{}`` for none."""
    return ", ".join(f"{scope}: {scopes[scope]}" for scope in sorted(scopes)) or "{}"


def declared(node: Node | None) -> dict[str, str] | None:
    """What a ``permissions:`` gives; None if there is none, or it isn't a list of levels."""
    if isinstance(node, MappingNode):
        return {scope: scalar(level) or "?" for scope, level in items(node)}
    return None


# --- what to say about it -----------------------------------------------------------------------------------


def without_own(wf: Workflow) -> list[str]:
    """The jobs that get what the top of the file says, or the repository's default."""
    return [job_id for job_id, job in wf.jobs() if get(job, "permissions") is None]


def advice(wf: Workflow, job_ids: list[str]) -> str:
    """What the jobs need, in words: ``'test' needs contents: read; ...``."""
    said: dict[str, list[str]] = {}
    for job_id in job_ids:
        needs = needs_of(wf, job_id)
        if needs.unknown:
            line, why = needs.unknown[0]
            text = f"can't be worked out (line {line}: {why})"
        elif not needs.scopes:
            text = "needs none"
        else:
            text = f"needs {text_of(needs.scopes)}{because(needs)}"
        said.setdefault(text, []).append(f"'{job_id}'")
    parts = [
        ", ".join(jobs) + " " + (text if len(jobs) == 1 else text.replace("needs ", "need ", 1))
        for text, jobs in said.items()
    ]
    more = f"; and {len(parts) - 6} more" if len(parts) > 6 else ""
    return f"From their steps: {'; '.join(parts[:6])}{more}"


def because(needs: Needs) -> str:
    """What asks for writing."""
    reasons = dict.fromkeys(needs.why[s][1] for s, level in sorted(needs.scopes.items()) if level == "write")
    return f" ({', '.join(reasons)})" if reasons else ""


# --- the token ------------------------------------------------------------------------------------------


@dataclass
class State:
    """What earlier steps of the job left behind."""

    git: bool = False
    """The token, for git: a checkout's, or one a script put into its configuration."""
    gh: bool = False
    """``gh`` is signed in with it."""
    read: set[tuple[object, ...]] = field(default_factory=set)
    """The files and scripts already followed: one may call itself."""
    done: set[tuple[object, ...]] = field(default_factory=set)
    """The local actions already followed, each with all it could see."""
    actions: dict[str, Node] = field(default_factory=dict)
    """The local actions used so far."""
    oidc: bool = False
    """The job may ask for an OIDC token now (``write-all``), so a program nobody knows may do it."""


@dataclass(frozen=True)
class Scope:
    """What a value may read where a step stands."""

    wf: Workflow
    needs: Needs
    env: frozenset[str] = frozenset()
    """The variables with the token (upper case)."""
    inputs: frozenset[str] = frozenset()
    """The inputs of the composite action with the token (lower case)."""
    names: frozenset[str] = frozenset()
    """All variables of ``env:`` (upper case)."""
    state: State = field(default_factory=State)
    line: int = 0
    """In a local action: where the workflow uses it."""
    shell: str | None = None
    """The one ``defaults:`` names."""
    folders: tuple[str, ...] = (".",)
    """Where a script may be, from the root of the repository."""
    depth: int = 0
    inside: tuple[str, ...] = ()

    def at(self, node: Node) -> int:
        return self.line or node.start_mark.line + 1

    def names_discussions(self) -> bool:
        """Does the workflow, or a local action it used so far?"""
        roots = (self.wf.root, *self.state.actions.values())
        return any("discussion" in text.lower() for root in roots for text in _texts(root))

    def files(self, path: str) -> list[str]:
        """The files of the repository a script may mean, in the folders it goes to."""
        path = re.sub(r"^\$\{?GITHUB_WORKSPACE\}?/", "", path)
        if self.wf.repo is None or not path or re.search(r"^[/~]|[$\0*]", path):
            return []
        from .rules import _repo_file  # rules imports this module

        found = []
        for folder in self.folders:
            folder = re.sub(r"^\$\{?GITHUB_WORKSPACE\}?/?", "./", folder)
            if re.search(r"[$\0]", folder):
                return []  # it may be another file of that name
            text = _repo_file(str(self.wf.repo), posixpath.normpath(posixpath.join(folder, path)))
            if text is not None:
                found.append(text)
        return found

    def in_folder(self, node: Node | None) -> Scope:
        """With the ``working-directory`` of a step or of ``defaults``."""
        folder = scalar(node)
        return self if folder is None else replace(self, folders=(folder.replace("${{", "$") or ".",))

    def has_token(self, value: str | None) -> bool:
        """May the text carry the GITHUB_TOKEN?"""
        for expr in find_expressions(value or ""):
            try:
                paths = context_paths(expr.inner)
            except ExpressionError:
                continue
            for path in paths:
                first, rest = path.segments[0], path.segments[1:]
                if first in ("github", "secrets"):
                    if not rest:  # toJSON(github), secrets[matrix.name]
                        return True
                    if rest[0] in ("token", "github_token", WILDCARD) or self._from_caller(first, rest[0]):
                        return True
                elif first == "inputs" and (
                    not rest or rest[0] in self.inputs or self._from_caller(first, rest[0])
                ):
                    return True
                elif first == "env" and (not rest or rest[0].upper() in self.env):
                    return True
        return False

    def _from_caller(self, context: str, name: str) -> bool:
        """A secret or an input like ``token`` of a reusable workflow: the caller may pass its own."""
        if not self.wf.is_reusable:
            return False
        given = get(get(get(self.wf.root, "on"), "workflow_call"), context)
        return any(key.lower() == name for key, _ in items(given)) and (
            context == "secrets" or re.search(r"token|password|auth", name) is not None
        )

    def with_env(self, node: Node | None) -> Scope:
        if node is not None and not isinstance(node, MappingNode):
            return self if not self.has_token(scalar(node)) else replace(self, env=self.env | {"*"})
        env = set(self.env)
        for name, value in items(node):
            (env.add if self.has_token(scalar(value)) else env.discard)(name.upper())
        names = self.names | {name.upper() for name, _ in items(node)}
        return replace(self, env=frozenset(env), names=names)


class _GivenStep:
    def __init__(self, step: Step, scope: Scope) -> None:
        self.step, self.scope = step, scope
        self.inputs = {name.lower(): value for name, value in items(get(step.node, "with"))}

    def value(self, name: str) -> str | None:
        return scalar(self.inputs.get(name.lower()))

    def events(self) -> set[str]:
        return self.scope.wf.triggers()

    def gets_token(self, source: str, default: bool) -> bool:
        if source == "git":
            return self.scope.state.git
        if source.startswith("$"):
            name = source[1:].upper()
            return name in self.scope.env or (default and name not in self.scope.names)
        given = self.inputs.get(source.lower())
        return default if given is None else self.scope.has_token(scalar(given))

    def handed(self) -> bool:
        """Does the step give its action the token, or could the action read it from the environment?"""
        return bool(self.scope.env) or any(self.scope.has_token(scalar(v)) for v in self.inputs.values())


# --- jobs -----------------------------------------------------------------------------------------------


def needs_of(wf: Workflow, job_id: str, inside: tuple[str, ...] = ()) -> Needs:
    job, needs = wf.job[job_id], Needs()
    now = get(job, "permissions") or get(wf.root, "permissions")
    if (uses := get(job, "uses")) is not None:
        _called(wf, uses, needs, inside)
        return needs
    scope = Scope(wf, needs, inside=inside, state=State(oidc=scalar(now) == WRITE_ALL))
    for at in (wf.root, job):
        run = get(get(at, "defaults"), "run")
        scope = replace(
            scope.in_folder(get(run, "working-directory")), shell=scalar(get(run, "shell")) or scope.shell
        )
    scope = scope.with_env(get(wf.root, "env")).with_env(get(job, "env"))
    services = [service for _, service in items(get(job, "services"))]
    for container in (get(job, "container"), *services):
        password = get(get(container, "credentials"), "password")
        if password is not None and scope.has_token(scalar(password)):
            needs.add("packages:read", scope.at(password), "the container's image")
    if any(scope.has_token(text) for text in _texts(get(job, "strategy"))):
        needs.unknown.append((scope.at(job), "the matrix has the token"))
    _steps(wf.job_steps(job_id), scope)
    return needs


def _texts(node: Node | None) -> Iterable[str]:
    if isinstance(node, ScalarNode):
        yield node.value
    elif node is not None:
        for item in node.value:
            for part in item if isinstance(item, tuple) else (item,):
                yield from _texts(part)


def _called(wf: Workflow, uses: Node, needs: Needs, inside: tuple[str, ...]) -> None:
    """A reusable workflow gets at most what the job that calls it has."""
    line, name = uses.start_mark.line + 1, scalar(uses) or ""
    callee = wf.project.reusable_workflow(wf, name) if wf.project is not None else None
    if callee is None or callee.key in inside:
        needs.unknown.append((line, f"what {name.split('@')[0]} needs isn't known"))
        return
    for job_id, job in callee.jobs():
        node = get(job, "permissions") or get(callee.root, "permissions")
        if node is None:
            # Kept only when all of it is known: it met no loop of calls then, so every caller gets it.
            known = wf.project.needs
            found = known.get((callee.key, job_id)) or needs_of(callee, job_id, (*inside, callee.key))
            if not found.unknown:
                known[callee.key, job_id] = found
        elif (given := declared(node)) is not None and set(given.values()) <= set(_LEVELS):
            found = Needs()
            found.add(" ".join(f"{s}:{level}" for s, level in given.items() if level != "none"), line, name)
        else:
            found = Needs(unknown=[(line, f"it asks for '{scalar(node)}'")])
        needs.merge(found, line, name)
        if needs.unknown:
            return  # the first one is all that is said, and the scopes don't count then


def _steps(steps: Iterable[Step], scope: Scope) -> None:
    for step in steps:
        inner = scope.with_env(get(step.node, "env"))
        if get(step.node, "uses") is not None:
            _action(step, inner)
        elif (run := get(step.node, "run")) is not None:
            inner = inner.in_folder(get(step.node, "working-directory"))
            shell = scalar(get(step.node, "shell")) or scope.shell
            read_script(scalar(run) or "", inner, scope.at(run), shell)


def _action(step: Step, scope: Scope) -> None:
    uses, needs = step.uses or "", scope.needs
    line, name = scope.at(get(step.node, "uses")), action_name(uses)
    given = _GivenStep(step, scope)
    if uses.startswith("./"):
        _local(step, uses, scope, given)
    elif name == GITHUB_SCRIPT:
        _github_script(step, scope, given)
    elif name in ACTIONS:
        for action in ACTIONS[name]:
            if not action.token or given.gets_token(action.token, action.default):
                wanted = action.needs if isinstance(action.needs, str) else action.needs(given)
                needs.add(wanted, line, name)
        kept = (given.value("persist-credentials") or "true").strip().lower() != "false"
        if name == "actions/checkout" and kept and given.gets_token("token", True):
            scope.state.git = True
    elif name in SETUP:
        pass
    elif name in TOKENLESS or uses.startswith("docker://"):
        if given.handed():
            needs.unknown.append((line, f"what {name or uses} does with the token isn't known"))
        for script in scripts(step, scope.wf.script_inputs):
            read_script(script.node.value, replace(scope, env=frozenset()), line)
    else:
        needs.unknown.append((line, f"what {name or uses} needs isn't known"))


def _local(step: Step, uses: str, scope: Scope, given: _GivenStep) -> None:
    line = scope.at(get(step.node, "uses"))
    action = scope.wf.project.local_action(scope.wf, uses) if scope.wf.project is not None else None
    if action is None or action.key in scope.inside:
        scope.needs.unknown.append((line, f"what {uses} does isn't known: it isn't among the checked files"))
        return
    inputs = {name.lower() for name, value in given.inputs.items() if scope.has_token(scalar(value))}
    for name, about in items(get(action.root, "inputs")):
        if name.lower() not in given.inputs and scope.has_token(scalar(get(about, "default"))):
            inputs.add(name.lower())
    inner = replace(scope, inputs=frozenset(inputs), line=line, inside=(*scope.inside, action.key))
    # Steps only ever add to the state and the needs, so the same action in the same place adds nothing.
    state = scope.state
    left = state.git, state.gh, state.oidc, len(state.read)
    seen = action.key, inner.inputs, inner.env, inner.names, inner.shell, inner.folders, line, *left
    if seen in state.done:
        return
    if get(get(action.root, "runs"), "steps") is None:
        if inputs or scope.env or scope.state.git or scope.state.gh or scope.state.oidc:
            scope.needs.unknown.append((line, f"what {uses} does with the token isn't known"))
        return
    state.actions[action.key] = action.root
    _steps(action.steps(), inner)
    state.done.add(seen)
    if any(inner.has_token(scalar(get(about, "value"))) for _, about in items(get(action.root, "outputs"))):
        scope.needs.unknown.append((line, f"{uses} hands the token on"))


# --- actions/github-script -----------------------------------------------------------------------------


def _github_script(step: Step, scope: Scope, given: _GivenStep) -> None:
    node, needs = given.inputs.get("script"), scope.needs
    if not isinstance(node, ScalarNode):
        return
    line = scope.at(node)
    text = node.value
    _runs_commands(text, scope, line)
    if re.search(r"\bgetIDToken\b", text):
        needs.add("id-token:write", line, "core.getIDToken")
    if not given.gets_token("github-token", True):
        return
    if (
        scope.has_token(text)
        or re.search(r"github-token|INPUT_GITHUB|getOctokit|\bfetch\s*\(", text, re.IGNORECASE)
        or (scope.env and re.search(r"process\.env|\bexec|spawn", text))
    ):
        needs.unknown.append((line, "what the script does with the token isn't known"))
        return
    _javascript(text, replace(scope, folders=(".",)), line)


_RUNS = re.compile(r"\bexec\w*\s*[.(]|\bspawn\w*\s*\(|child_process")


_PUBLIC = {
    "users",
    "orgs",
    "teams",
    "search",
    "rateLimit",
    "meta",
    "emojis",
    "gitignore",
    "markdown",
    "gists",
}
"""Areas of the API that aren't about this repository; ``permissions:`` says nothing about them."""


def _runs_commands(text: str, scope: Scope, line: int) -> None:
    """A github-script that runs programs, which find git's credentials."""
    if not scope.state.git or not _RUNS.search(text):
        return
    if GIT_PUSH.search(text):
        scope.needs.add("contents:write", line, "git push")
    started = [m[2] for m in re.finditer(r"\b(?:exec|spawn)\w*\s*(?:\.\s*\w+\s*)?\(\s*(['\"`])(.*?)\1", text)]
    if len(started) != len(re.findall(r"\b(?:exec|spawn)\w*\s*(?:\.\s*\w+\s*)?\(", text)) or any(
        command.split()[:1] != ["git"] for command in started
    ):
        scope.needs.unknown.append((line, "what the commands of the script do isn't known"))


def _javascript(text: str, scope: Scope, line: int, inner: bool = False) -> None:
    """``inner``: a file that is given ``github``."""
    needs, events = scope.needs, scope.wf.triggers()
    if not re.search(r"\bcontext\s*\.\s*(?:issue|payload)\b|pull_request|\bpr\b|\bpull", text):
        events = set()  # which issue or pull request a comment goes to doesn't show
    marks = [(e.start, e.end) for e in find_expressions(text)]
    try:
        tokens = _flat(jscript.lex(jscript.paste(text, marks), dict.fromkeys(range(len(marks)), VALUE)))
    except (jscript.Unsupported, RecursionError):
        needs.unknown.append((line, "the script isn't understood"))
        return
    names = calls()[0]
    merged = any(value == "endpoint" for _, value in tokens)
    files, given_to = _required(scope, tokens), _bound(tokens)
    constants: dict[object, str | None] = {}
    i = 0
    while i < len(tokens):
        kind, value = tokens[i]
        i += 1
        if (kind, value) != ("name", "github") or (i > 1 and tokens[i - 2][1] in (".", "?.")):
            continue
        path = []
        while i + 1 < len(tokens) and tokens[i][1] in (".", "?.") and tokens[i + 1][0] == "name":
            path.append(str(tokens[i + 1][1]))
            i += 2
        called = i < len(tokens) and tokens[i][1] == "("
        shown = ".".join(["github", *path])
        if path[:1] == ["rest"]:
            path = path[1:]
        if "endpoint" in path:  # github.rest.pulls.list.endpoint.merge({...}), for paginate
            path, called = path[: path.index("endpoint")], True
        if not path and i < len(tokens) and tokens[i][1] in (",", "}", ")", "="):
            if inner and _is_parameter(tokens, i):
                continue
            if files is not None and tokens[i - 2][1] != ":" and _callee(tokens, i - 1) in given_to:
                continue  # handed to a file of the repository, which is read below
        if path[:1] in (["paginate"], ["request"]):
            if called and i + 1 < len(tokens) and tokens[i + 1] == ("name", "github"):
                continue  # github.paginate(github.rest.issues.listForRepo, ...)
            if path == ["paginate"] and merged and called and tokens[i + 1][0] == "name":
                continue  # options made by endpoint.merge
            route = tokens[i + 1] if called and i + 1 < len(tokens) else ("", "")
            method, _, address = str(route[1]).partition(" ")
            wanted = route_needs(method, address) if route[0] == "str" and address else None
        elif path in (["graphql"], ["graphql", "paginate"]) and called:
            try:
                (kind, value), after = (*tokens[i + 1 : i + 3], ("", ""), ("", ""))[:2]
                if kind == "name" and value not in constants:
                    constants[value] = _constant(tokens, str(value))
                document = constants.get(value) if kind == "name" else value if kind == "str" else None
                if document is None or after not in (("op", ","), ("op", ")")):
                    raise graphql.Unread("the text of a GraphQL query isn't in sight")
                for each, what in graphql_needs(str(document), scope, text, events):
                    needs.add(each, line, what)
            except graphql.Unread as why:
                needs.unknown.append((line, str(why)))
                return
            continue
        elif len(path) == 2 and path[0] in _PUBLIC:
            wanted = "issues:read pull-requests:read" if path[0] == "search" else "-"
        elif len(path) == 2 and path[0] == "packages":
            wanted = "packages:read" if re.match(r"get|list", path[1]) else "packages:write"
        elif len(path) == 2:
            wanted = names.get(".".join(path).lower())
        elif path[:1] == ["log"]:
            continue
        else:
            wanted = None
        if wanted is None:
            needs.unknown.append((line, f"what '{shown}' is used for isn't known"))
            return
        needs.add(wanted_for(wanted, events), line, shown)
    if _another_name(tokens, names):
        needs.unknown.append((line, "the script uses 'github' under another name"))
        return
    if files is None and scope.state.git and _requires(tokens):
        needs.unknown.append((line, "a file the script requires can't be read"))
        return
    for file, code in files or ():
        if scope.depth > 5:
            needs.unknown.append((line, "scripts that require each other go too deep"))
            return
        folder = replace(scope, depth=scope.depth + 1, folders=(posixpath.dirname(file) or ".",))
        if (key := ("js", file)) not in scope.state.read:
            scope.state.read.add(key)
            _runs_commands(code, scope, line)
            _javascript(code, folder, line, inner=True)


def _constant(tokens: list[tuple[str, object]], name: str) -> str | None:
    """The text of ``const name = '...'``, if nothing else in the script has or changes that name."""

    def at(k: int) -> tuple[str, object]:
        return tokens[k] if 0 <= k < len(tokens) else ("", "")

    given = []
    for k, token in enumerate(tokens):
        if token != ("name", name) or at(k - 1)[1] in (".", "?."):
            continue
        before, after = at(k - 1)[1], at(k + 1)[1]
        if before in ("const", "let", "var") or after == "=>":
            given.append(k)
        elif after in (",", ")", "}", "]", "=") and (
            _is_parameter(tokens, k + 1) or _is_pattern(tokens, k + 1)
        ):
            return None
        elif after == "=" or re.fullmatch(r"(?:[-+*/%&|^]|<<|>>>?|\*\*|&&|\|\||\?\?)=", str(after)):
            return None  # it gets another value later
    if len(given) != 1 or at(given[0] + 1) != ("op", "=") or at(given[0] + 2)[0] != "str":
        return None
    kind, value = at(given[0] + 3)
    ends = kind in ("", "name") or (kind == "op" and value in (";", ",", "}"))
    return str(at(given[0] + 2)[1]) if ends else None


def _another_name(tokens: list[tuple[str, object]], names: Mapping[str, str]) -> bool:
    """Is a call like ``x.pulls.merge(...)`` made on anything but ``github`` itself?"""
    for i in range(len(tokens) - 2):
        if tokens[i][0] != "name" or tokens[i + 1][1] not in (".", "?.") or tokens[i + 2][0] != "name":
            continue
        if f"{tokens[i][1]}.{tokens[i + 2][1]}".lower() not in names:
            continue
        at = i
        while at >= 2 and tokens[at - 1][1] in (".", "?.") and tokens[at - 2][0] == "name":
            at -= 2
        if tokens[at] != ("name", "github") or (at and tokens[at - 1][1] in (".", "?.")):
            return True
    return False


def _requires(tokens: list[tuple[str, object]]) -> bool:
    """Does it load something that isn't a package?"""
    for i, (kind, value) in enumerate(tokens[:-2]):
        if kind == "name" and value in ("require", "import") and tokens[i + 1][1] == "(":
            if tokens[i + 2][0] != "str" or re.match(r"\.{0,2}/|\0", str(tokens[i + 2][1])):
                return True
    return False


def _bound(tokens: list[tuple[str, object]]) -> set[str]:
    """The names a script gives to what it requires, and "" for ``require('./x')(...)`` itself."""
    names = {""}
    for i, (kind, value) in enumerate(tokens):
        if kind != "name" or value not in ("require", "import"):
            continue
        at = i - 1
        while at >= 0 and tokens[at][1] in ("await", "(", "="):
            at -= 1
        if at >= 0 and tokens[at][1] == "}":
            while at >= 0 and tokens[at][1] != "{":
                names |= {str(tokens[at][1])} if tokens[at][0] == "name" else set()
                at -= 1
        elif at >= 0 and tokens[at][0] == "name":
            names.add(str(tokens[at][1]))
    return names


def _callee(tokens: list[tuple[str, object]], i: int) -> str | None:
    """Whose argument it is: ``f`` for ``f({ github })`` and ``f.run(github)``, "" for ``(...)(github)``."""
    depth = 0
    for at in range(i - 1, -1, -1):
        value = tokens[at][1] if tokens[at][0] == "op" else ""
        if value in (")", "]", "}"):
            depth += 1
        elif value in ("(", "[", "{"):
            depth -= 1
            if depth < 0 and value == "(":
                at -= 1
                while at >= 2 and tokens[at][0] == "name" and tokens[at - 1][1] == ".":
                    at -= 2
                if at >= 0 and tokens[at][1] == ")":
                    return ""
                return str(tokens[at][1]) if at >= 0 and tokens[at][0] == "name" else None
    return None


def _is_parameter(tokens: list[tuple[str, object]], i: int) -> bool:
    """Is what stands before ``i`` in the brackets of a function's parameters: ``({ github }) =>``?"""
    depth = 0
    for at in range(i, len(tokens)):
        value = tokens[at][1] if tokens[at][0] == "op" else ""
        if value in ("(", "[", "{"):
            depth += 1
        elif value in (")", "]", "}"):
            depth -= 1
            if depth < 0 and value == ")":
                return at + 1 < len(tokens) and tokens[at + 1][1] in ("=>", "{")
    return False


def _is_pattern(tokens: list[tuple[str, object]], i: int) -> bool:
    """Does what stands before ``i`` get a value from taking one apart: ``{ q } =``, ``[q] of``?"""
    depth = 0
    for at in range(i, len(tokens) - 1):
        value = tokens[at][1] if tokens[at][0] == "op" else ""
        if value in ("(", "[", "{"):
            depth += 1
        elif value in (")", "]", "}"):
            depth -= 1
            if depth < 0:
                if value == ")":
                    return False
                if tokens[at + 1][1] in ("=", "of", "in"):
                    return True
                depth = 0  # the bracket around it
        elif value == ";" and depth == 0:
            return False
    return False


def _required(scope: Scope, tokens: list[tuple[str, object]]) -> list[tuple[str, str]] | None:
    """The files a script ``require``s from the repository; None if there are none, or one can't be read."""
    found = []
    for i, (kind, value) in enumerate(tokens[:-2]):
        if kind != "name" or value not in ("require", "import") or tokens[i + 1][1] != "(":
            continue
        path = str(tokens[i + 2][1]) if tokens[i + 2][0] == "str" else VALUE
        if tokens[i + 2][0] == "str" and not re.match(r"\.{0,2}/|\0/", path):
            continue  # a package
        path = re.sub(r"^\0/", "", path)  # `${process.env.GITHUB_WORKSPACE}/...`
        if path.startswith("."):
            path = posixpath.normpath(posixpath.join(scope.folders[0], path))
        for name in (path, f"{path}.js", f"{path}.cjs", f"{path}/index.js"):
            if VALUE not in name and (texts := replace(scope, folders=(".",)).files(name)):
                found.append((name, texts[0]))
                break
        else:
            return None
    return found or None


def _flat(tokens: list[jscript.Lexeme]) -> list[tuple[str, object]]:
    """The tokens, with those inside the ``${...}`` of templates at the end."""
    flat: list[tuple[str, object]] = []
    inside: list[tuple[str, object]] = []
    for kind, value in tokens:
        if kind != "tmpl":
            flat.append((kind, value))
            continue
        text = "".join(part if isinstance(part, str) else VALUE for part in value)
        flat.append(("str", text))
        for part in value:
            if isinstance(part, list):
                inside += [("op", ";"), *_flat(part)]
    return flat + inside
