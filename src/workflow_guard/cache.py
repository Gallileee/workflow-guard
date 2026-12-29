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

from .conditions import UNKNOWN
from .expressions import find_expressions
from .runs import Run, input_text
from .scripts import action_name
from .workflow import Step, Workflow, get, scalar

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


# --- helpers ------------------------------------------------------------------------------------


def _without_expressions(text: str) -> str:
    rest = ""
    for expr in reversed(list(find_expressions(text))):
        text, rest = text[: expr.start], text[expr.end :] + rest
    return text + rest


def _go_module(wf: Workflow, step: Step) -> bool:
    """setup-go finds something to cache by: go.mod or go.sum at the root, or the file it is told.
    True when the repository itself isn't there to look at (only its workflows)."""
    root = wf.repo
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


def restores(wf: Workflow, step: Step, run: Run) -> str:
    """The action through which ``step`` certainly restores a cache in this run (if it runs),
    else ""."""
    action = action_name(step.uses)
    if action in _GRADLE:
        disabled = input_text(step, "cache-disabled", run)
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
        lookup_only = input_text(step, "lookup-only", run)
        return action if lookup_only == "" or str(lookup_only).lower() == "false" else ""
    value = input_text(step, name, run)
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


def publishes(step: Step, run: Run) -> str:
    """What ``step`` publishes with in this run (an action or a command), else ""."""
    action = action_name(step.uses)
    if action:
        if any(_is_true(input_text(step, key, run)) for key in ("dry-run", "dry_run")):
            return ""
        if action in _PUBLISHERS:
            return action
        if action == _GORELEASER:
            args = input_text(step, "args", run)
            text = args if isinstance(args, str) else "release"
            return action if "release" in text.split() and not _REHEARSAL.search(" " + text) else ""
        if action == _DOCKER_BUILD:
            push, outputs = input_text(step, "push", run), input_text(step, "outputs", run)
            pushed = push is UNKNOWN or _is_true(push)
            return action if pushed or _PUSHED.search(str(outputs)) else ""
        if action == _DOCKER_BAKE:
            push = input_text(step, "push", run)
            overrides = _without_expressions(step.with_value("set") or "")
            return action if push is UNKNOWN or _is_true(push) or _PUSHED.search(overrides) else ""
        named = _PUBLISHER_INPUTS.get(action, ())
        return action if any(input_text(step, key, run) != "" for key in named) else ""
    for line in _script_lines(step):
        found = _COMMANDS.search(line)
        while found:
            command, rest = " ".join(found["command"].split()), found["rest"]
            if not _REHEARSAL.search(rest) and (command != "gh release create" or _releases_files(rest)):
                return command
            found = _COMMANDS.search(line, found.start("rest"))
    return ""


def artifact(step: Step, way: str, run: Run) -> tuple[str, str] | None:
    """For a step that runs ``actions/upload-artifact`` or ``download-artifact`` (``way``): the
    ``name`` and ``pattern`` it asks for, "" when left out, as written when they aren't known."""
    if action_name(step.uses) != f"actions/{way}-artifact":
        return None
    name, pattern = (
        text if isinstance(text := input_text(step, key, run), str) else step.with_value(key) or ""
        for key in ("name", "pattern")
    )
    return name, pattern


def same_artifact(uploaded: tuple[str, str], downloaded: tuple[str, str]) -> bool:
    """Whether a download may get the upload: an expression may stand for any text."""
    down, pattern = downloaded
    if not down and not pattern:
        return True
    name = _ends(uploaded[0] or "artifact")
    wanted = _ends(down) if down else _ends(pattern, "*?[]{}()!+@")
    if len(name) == len(wanted) == 1:
        return name == wanted
    if len(name) == 1 or len(wanted) == 1:
        (text,), (start, end) = sorted((name, wanted), key=len)
        return len(text) >= len(start + end) and text.startswith(start) and text.endswith(end)
    starts, ends = sorted((name[0], wanted[0]), key=len), sorted((name[1], wanted[1]), key=len)
    return starts[1].startswith(starts[0]) and ends[1].endswith(ends[0])


def _ends(text: str, wild: str = "") -> list[str]:
    """The text before the first and after the last part that isn't fixed (an expression, or one
    of the characters in ``wild``); the text alone when all of it is."""
    for expr in reversed(list(find_expressions(text))):
        text = text[: expr.start] + "\0" + text[expr.end :]
    special = f"[{re.escape(wild)}\0]"
    found = re.search(f"{special}(?:.*{special})?", text, re.DOTALL)
    return [text[: found.start()], text[found.end() :]] if found else [text]
