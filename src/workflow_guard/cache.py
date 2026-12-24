"""Which steps restore the GitHub Actions cache, and which ones publish (WG011).

A cache entry is a folder some earlier run left behind. Any run on the default branch may write
one, so it carries whatever that run was tricked into putting there (a compromised dependency is
enough). A job that restores it and then publishes a package puts it into the release.

Both questions are asked for one run at a time (``runs``): ``enable-cache: ${{ github.event_name
== 'pull_request' }}`` or ``if: startsWith(github.ref, 'refs/tags/')`` have an answer only then.
A cache step counts when it certainly restores, a publishing step when it may publish.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Iterator
from pathlib import Path

from yaml.nodes import Node, SequenceNode

from .conditions import EVENT_NAME, UNKNOWN, evaluate, parse, text_value, truthy
from .expressions import ExpressionError, find_expressions
from .scripts import action_name
from .workflow import Step, Workflow, get, items, repo_root, scalar

Lookup = Callable[[tuple[str, ...]], object]

NO_RESTORE = ("none", "write-only")
"""``cache-mode:`` values with which no step can restore a cache."""
CACHE_WRITES = ("write", "write-only")

_ON = "on"  # restores unless the input says false
_OFF = "off"  # restores only when the input has a value other than false
# action -> (input, what leaving it out means). An empty input: the action always restores.
# setup-node's automatic npm cache depends on package.json and setup-uv's 'auto' is off for
# releases in newer versions, so both count only when the workflow turns the cache on itself.
_CACHES: dict[str, tuple[str, str]] = {
    "actions/cache": ("", _ON),
    "actions/cache/restore": ("", _ON),
    "swatinem/rust-cache": ("", _ON),
    "actions/setup-go": ("cache", _ON),
    "actions-rust-lang/setup-rust-toolchain": ("cache", _ON),
    "jdx/mise-action": ("cache", _ON),
    "actions/setup-node": ("cache", _OFF),
    "actions/setup-python": ("cache", _OFF),
    "actions/setup-java": ("cache", _OFF),
    "actions/setup-dotnet": ("cache", _OFF),
    "pnpm/action-setup": ("cache", _OFF),
    "ruby/setup-ruby": ("bundler-cache", _OFF),
    "astral-sh/setup-uv": ("enable-cache", _OFF),
}
_GRADLE = ("gradle/actions/setup-gradle", "gradle/gradle-build-action")
_DOCKER_BUILD = "docker/build-push-action"
_DOCKER_BAKE = "docker/bake-action"
_GHA_CACHE = re.compile(r"\btype=gha\b")
_OLD_SETUP_GO = re.compile(r"(?:@|#\s*)v?[1-3](?:\.\d+)*\s*$")  # caches by default since v4

# Actions that always publish what the job built, and ones that do when an input is set.
_PUBLISHERS = {
    "pypa/gh-action-pypi-publish",
    "svenstaro/upload-release-action",
    "actions/upload-release-asset",
    "js-devtools/npm-publish",
    "cycjimmy/semantic-release-action",
    "rubygems/release-gem",
}
_PUBLISHER_INPUTS = {
    # A release without files has only notes and the source: nothing the job built.
    "softprops/action-gh-release": ("files",),
    "ncipollo/release-action": ("artifacts", "artifact"),
    "marvinpinto/action-automatic-releases": ("files",),
    "changesets/action": ("publish",),
    "tauri-apps/tauri-action": ("tagname", "releaseid"),
}
_GORELEASER = "goreleaser/goreleaser-action"

# The command has to stand where a command starts, so `echo "npm publish"` isn't one.
_START = (
    r"(?:^|[;&|(]|\b(?:then|do|else)\s)\s*"
    r"(?:(?:sudo|env|time|exec|npx|bunx|pnpm\s+dlx|yarn\s+dlx|pnpm\s+exec|uv\s+run|uvx|poetry\s+run"
    r"|bundle\s+exec|python3?\s+-m|(?:-y|--yes)|[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|[^\s\"']\S*)?)\s+)*"
)
_OPTIONS = r"(?:--?[\w-]+(?:=\S+)?\s+(?:[^\s;&|-][^\s;&|]*\s+)?){0,20}"  # `--filter x`, before a subcommand
_WORDS = r"(?:[^\s;&|]+\s+){0,40}?"  # bounded, or a long line takes minutes
_COMMANDS = re.compile(
    _START
    + r"(?P<command>(?:npm|pnpm|bun|yarn|uv|poetry|flit|hatch|vsce|ovsx|lerna|changeset)\s+"
    + _OPTIONS
    + r"publish|cargo\s+(?:\+\S+\s+)?"
    + _OPTIONS
    + r"publish|yarn\s+"
    + _WORDS
    + r"npm\s+publish|(?:\./)?mvnw?(?:\.cmd)?\s+"
    + _WORDS
    + r"deploy|(?:\./)?gradlew?(?:\.bat)?\s+"
    + _WORDS
    + r"(?:[\w-]*:)*publish(?!\w*ToMavenLocal)\w*"
    r"|twine\s+upload|gem\s+push|helm\s+push|docker\s+push|dotnet\s+nuget\s+push"
    r"|gh\s+release\s+(?:create|upload)|semantic-release|goreleaser\s+release"
    r"|docker\s+(?:buildx\s+)?(?:build|bake)(?=\s(?:.*\s)?--push\b)"
    r")(?![\w-])(?P<rest>.*)"
)
_IMAGE_FROM_CACHE = re.compile(
    _START + r"(?P<command>docker\s+(?:buildx\s+)?build)\s(?:.*\s)?--cache-from[\s=]\S*\btype=gha\b"
)
_BAKE_CACHE = re.compile(r"\.cache-from\+?=\S*\btype=gha\b")
_PUSHED = re.compile(r"\b(?:push=true|type=registry)\b")
# `gh release create TAG [files]`: the options that take a value.
_GH_VALUES = {"-n", "--notes", "-F", "--notes-file", "-t", "--title", "--target", "-R", "--repo"}
_GH_VALUES |= {"--discussion-category", "--notes-start-tag"}
_REHEARSAL = re.compile(r"\s(?:--dry-run|--snapshot|--help)\b(?!=false)")


# --- the runs a workflow can have ----------------------------------------------------------------


def _lookup(event: str, ref: str | None) -> Lookup:
    known: dict[tuple[str, ...], object] = {EVENT_NAME: event}
    if ref is not None:
        tag = ref.startswith("refs/tags/")
        known[("github", "ref")] = ref
        known[("github", "ref_type")] = "tag" if tag else "branch"
        known[("github", "ref_name")] = ref.split("/", 2)[2]
    return lambda path: known.get(path, UNKNOWN)


_TAG = "refs/tags/v1.2.3"
_BRANCHES = ("main", "master")


def runs(wf: Workflow) -> Iterator[Lookup]:
    """One example of each kind of run in which a release could happen: what the ``github``
    context says in it. Pull requests are left out: what they build isn't released, and the
    caches they save stay with the pull request."""
    on = get(wf.root, "on")
    for event in sorted(wf.triggers() - {"pull_request", "merge_group"}):
        if event == "workflow_call":
            yield lambda path: UNKNOWN  # the caller's event
            continue
        if event == "release":
            yield _lookup(event, _TAG)
            continue
        branches = list(_BRANCHES)
        if event == "push":
            push = get(on, "push")
            tags = any(get(push, key) is not None for key in ("tags", "tags-ignore"))
            listed = get(push, "branches")
            if tags or (listed is None and get(push, "branches-ignore") is None):
                yield _lookup(event, _TAG)
            if tags and listed is None and get(push, "branches-ignore") is None:
                continue  # only tags
            if isinstance(listed, SequenceNode):
                named = [scalar(n) or "" for n in listed.value]
                branches = [n for n in named if n and not re.search(r"[*?!\[+]", n)] or branches
        for branch in branches:
            yield _lookup(event, f"refs/heads/{branch}")


def may_run(node: Node | None, lookup: Lookup) -> bool:
    """The ``if:`` of a step or job isn't certainly false in this run."""
    text = (scalar(get(node, "if")) or "").strip()
    if text.startswith("${{") and text.endswith("}}") and text.count("${{") == 1:
        text = text[3:-2]
    if not text.strip():
        return True
    try:
        return truthy(evaluate(parse(text), lookup)) is not False
    except ExpressionError:
        return True


def _input(step: Step, name: str, lookup: Lookup) -> object:
    """The text of an input in this run ("" when it's left out), or UNKNOWN."""
    text = ""
    for key, value in items(get(step.node, "with")):
        if key.lower() == name:
            text = scalar(value) or ""
    parts, pos = [], 0
    for expr in find_expressions(text):
        try:
            value = text_value(expr.inner, lookup)
        except ExpressionError:
            return UNKNOWN
        if value is UNKNOWN:
            return UNKNOWN
        parts += [text[pos : expr.start], str(value)]
        pos = expr.end
    return ("".join(parts) + text[pos:]).strip()


def _without_expressions(text: str) -> str:
    rest = ""
    for expr in reversed(list(find_expressions(text))):
        text, rest = text[: expr.start], text[expr.end :] + rest
    return text + rest


def _go_module(wf: Workflow, step: Step) -> bool:
    """setup-go finds something to cache by: go.mod or go.sum at the root, or the file it is told.
    True when the repository itself isn't there to look at (only its workflows)."""
    root = repo_root(Path(wf.path))
    if root is None or not (root / ".git").exists() or step.with_value("cache-dependency-path"):
        return True
    return any((root / name).is_file() for name in ("go.mod", "go.sum"))


def _script_lines(step: Step) -> list[str]:
    run = scalar(get(step.node, "run")) or ""
    return re.sub(r"\\\r?\n", " ", run).splitlines()


def _releases_files(args: str) -> bool:
    """``gh release create`` with these arguments attaches files (it names more than the tag)."""
    words: list[str] = []
    for closing in ("", '"', "'"):  # a quote may go on in the next line
        try:
            words = shlex.split(args + closing)
            break
        except ValueError:
            continue
    names, value = 0, False
    for word in words:
        if word in ("&&", "||", "|", ";", ">", ">>", "2>&1", "#"):
            break
        if value:
            value = False
        elif word.startswith("-"):
            value = word in _GH_VALUES
        else:
            names += 1
        if word.endswith(";"):
            break
    return names > 1


def _is_true(value: object) -> bool:
    return isinstance(value, str) and value.lower() == "true"


# --- the two questions ---------------------------------------------------------------------------


def restores(wf: Workflow, step: Step, lookup: Lookup) -> str:
    """The action through which ``step`` certainly restores a cache in this run (if it runs),
    else "". A local composite action is asked for its own steps."""
    action = action_name(step.uses)
    if (step.uses or "").startswith("./") and wf.project is not None:
        callee = wf.project.local_action(wf, step.uses)
        for inner in callee.steps() if callee is not None else ():
            if not (inner.uses or "").startswith("./") and may_run(inner.node, lookup):
                if found := restores(callee, inner, lookup):
                    return found
        return ""
    if action in _GRADLE:
        disabled = _input(step, "cache-disabled", lookup)
        return action if disabled == "" or str(disabled).lower() == "false" else ""
    if action == _DOCKER_BUILD:
        # Judged by the text: a scope like type=gha,scope=${{ ... }} doesn't change the answer.
        sources = _without_expressions(step.with_value("cache-from") or "")
        return action if _GHA_CACHE.search(sources) else ""
    if action == _DOCKER_BAKE:
        return action if _BAKE_CACHE.search(_without_expressions(step.with_value("set") or "")) else ""
    if not action:
        for line in _script_lines(step):
            if found := _IMAGE_FROM_CACHE.search(line):
                return " ".join(found["command"].split())
        return ""
    if action not in _CACHES:
        return ""
    name, default = _CACHES[action]
    if not name:
        lookup_only = _input(step, "lookup-only", lookup)
        return action if lookup_only == "" or str(lookup_only).lower() == "false" else ""
    value = _input(step, name, lookup)
    if value is UNKNOWN or str(value).lower() == "false":
        return ""
    if value == "":
        uses = get(step.node, "uses")
        line = wf.lines[uses.start_mark.line] if uses is not None else ""
        old = action == "actions/setup-go" and _OLD_SETUP_GO.search(line)
        if action == "actions/setup-go" and not _go_module(wf, step):
            return ""
        return action if default == _ON and not old else ""
    return action


def publishes(step: Step, lookup: Lookup) -> str:
    """What ``step`` publishes with in this run (an action or a command), else ""."""
    action = action_name(step.uses)
    if action:
        if any(_is_true(_input(step, key, lookup)) for key in ("dry-run", "dry_run")):
            return ""
        if action in _PUBLISHERS:
            return action
        if action == _GORELEASER:
            args = _input(step, "args", lookup)
            text = args if isinstance(args, str) else "release"
            return action if "release" in text.split() and not _REHEARSAL.search(" " + text) else ""
        if action == _DOCKER_BUILD:
            push, outputs = _input(step, "push", lookup), _input(step, "outputs", lookup)
            pushed = push is UNKNOWN or _is_true(push)
            return action if pushed or _PUSHED.search(str(outputs)) else ""
        if action == _DOCKER_BAKE:
            push = _input(step, "push", lookup)
            overrides = _without_expressions(step.with_value("set") or "")
            return action if push is UNKNOWN or _is_true(push) or _PUSHED.search(overrides) else ""
        named = _PUBLISHER_INPUTS.get(action, ())
        return action if any(_input(step, key, lookup) != "" for key in named) else ""
    for line in _script_lines(step):
        found = _COMMANDS.search(line)
        while found:
            command, rest = " ".join(found["command"].split()), found["rest"]
            if not _REHEARSAL.search(rest) and (command != "gh release create" or _releases_files(rest)):
                return command
            found = _COMMANDS.search(line, found.start("rest"))
    return ""


def artifact(step: Step, action: str) -> tuple[str, str] | None:
    """For a step that runs ``action`` (``actions/upload-artifact`` or ``download-artifact``):
    the ``name`` and ``pattern`` it asks for, "" when left out."""
    if action_name(step.uses) != action:
        return None
    return step.with_value("name") or "", step.with_value("pattern") or ""


def same_artifact(uploaded: tuple[str, str], downloaded: tuple[str, str]) -> bool:
    """Whether a download may get the upload. Names with ``${{ }}`` or patterns: maybe."""
    up, (down, pattern) = uploaded[0] or "artifact", downloaded
    if "${{" in up + down + pattern:
        return True
    if down:
        return up == down
    if pattern:
        regex = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
        return bool(re.fullmatch(regex, up)) or bool(re.search(r"[\[{(!]", pattern))
    return True
