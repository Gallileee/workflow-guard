"""What the commands of a script do with the GITHUB_TOKEN, for ``permissions.py``.

A script can use the token when it is in its environment or pasted into it, when ``gh`` is signed in, or
when ``actions/checkout`` left git's credentials (then only to push).

- With the token, a command has to be known here, and may name the token only where it is looked at (``gh``,
  ``curl``, ``git``, a login). Passed on in any other way, the job is unknown.
- With git's credentials, a command has to be known too, or belong to the project. Shell scripts and
  ``package.json`` are followed. What other programs of the project call can't be: then no file of the whole
  repository may push.

Guessing which commands look dangerous was tried first, and an independent test found dozens that didn't.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
from collections.abc import Iterable
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from . import graphql
from .api import CALLS
from .expressions import find_expressions
from .flow import VALUE, Command
from .quoting import Unclear, read_shell
from .token_uses import CHECKS, GH, PULL_FIELDS, choose

if TYPE_CHECKING:
    from .permissions import Scope

# --- the API ---------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def calls() -> tuple[dict[str, str], dict[str, list[tuple[list[str], str]]]]:
    """The permission by the call's name, and by its method and route."""
    names, routes = {}, {}
    for line in CALLS.splitlines():
        name, method, route, wanted = line.split()
        names[name.lower()] = wanted
        routes.setdefault(method, []).append((route.strip("/").split("/"), wanted))
    return names, routes


def wanted_for(needs: str, events: set[str]) -> str:
    if "|" not in needs:
        return needs.removesuffix("-").replace(",", " ")
    issue, pull = needs.split("|")
    return choose(events, issue, pull)


def graphql_needs(document: str, scope: Scope, text: str, events: set[str]) -> list[tuple[str, str]]:
    """What a GraphQL document in ``text`` needs, and what asks for it. Raises ``graphql.Unread``."""
    found = []
    for wanted, what in graphql.wanted(document).items():
        if "|" in wanted and ("discussion" in text.lower() or scope.names_discussions()):
            raise graphql.Unread(f"whether {what} is for a discussion isn't known")
        found.append((wanted_for(wanted, events), what))
    return found


_PUBLIC = {"users", "orgs", "teams", "rate_limit", "meta", "emojis", "gitignore", "markdown", "gists", "user"}
"""Addresses that aren't about this repository; ``permissions:`` says nothing about them."""
_GOES_ON = {"contents", "ref", "refs", "matching-refs", "readme"}
"""What follows may have slashes: a path, or ``heads/main``."""


def route_needs(method: str, route: str) -> str | None:
    """What a call by its address needs: ``repos/$GITHUB_REPOSITORY/issues/$N/comments``."""
    path = re.sub(r"^(?:https://)?api\.github\.com", "", route.strip("\"'")).split("?")[0].strip("/")
    path = re.sub(r"\{[^{}/]*\}|\$\{?\w+\}?|:\w+", VALUE, path)
    parts = [VALUE if VALUE in part else part for part in path.split("/")]
    if parts[0] != "repos":
        if "packages" in parts:
            return "packages:read" if method == "GET" else "packages:write"
        return "-" if parts[0] in _PUBLIC else None
    found = set()
    for each, wanted in calls()[1].get(method, []):
        for given in (parts, [parts[0], VALUE, *parts[1:]]):  # $REPO stands for owner/repo
            if len(given) > len(each) and each[-1] == "{}" and each[-2] in _GOES_ON:
                given = [*given[: len(each) - 1], VALUE]
            if len(given) == len(each) and all(e in (g, "{}") for g, e in zip(given, each, strict=True)):
                # the most literal reading of the address: issues/comments/5 is no issues/{}/{}
                found.add((sum(e == "{}" for e in each), wanted))
    best = {wanted for blanks, wanted in found if blanks == min(b for b, _ in found)}
    return best.pop() if len(best) == 1 else None


# --- the commands that are known ----------------------------------------------------------------------

_KEYWORDS = frozenset(
    ("", "if", "then", "elif", "else", "fi", "for", "while", "until", "do", "done", "case", "esac", "in")
) | {"{", "}", "!", "function", "select", ":", "time"}
_PLAIN = frozenset(
    """
    7z [ [[ apk apt apt-get arch base64 basename bc break brew cat cd chgrp chmod choco chown clear cmp
    column comm command continue cp cut cygpath date dd declare df diff dirname dnf dos2unix dpkg du
    echo egrep env exit export expr false fgrep file fold free getent grep groups gunzip gzip hash head
    hexdump hostname iconv id install jq kill killall ldconfig ldd let ln local locale logger ls
    lsb_release lscpu lsof mapfile md5sum mkdir mktemp more mv nl nproc numfmt od pacman paste patch
    pgrep pip pip3 pkill popd printenv printf ps pushd pwd pwgen read readarray readlink readonly
    realpath return rev rm rmdir sed seq set sha1sum sha256sum sha512sum shasum shift shopt shuf sleep
    sort split stat strings strip sum sw_vers sync tac tail tar tee test touch tr true truncate type
    typeset ulimit umask uname uniq unlink unset unxz unzip uptime wait wc which who whoami winget
    xmllint xxd xz yq yum zcat zip zstd
    """.split()
)
"""Tools of the system: they neither use the token from the environment nor push."""
_NEVER_PUSH = frozenset(
    """
    actionlint adb ansible-lint ar astro attw autoconf automake autopoint autoreconf ava aws az babel
    bandit biome black buf c++ c8 cabal-fmt cc ccache clang clang++ clang-format clang-tidy cloc cmake
    codecov codespell composer-normalize convert cosign cppcheck createdb cspell ctest cypress
    datadog-ci depcheck dialyzer doxygen dpkg-deb dprint drizzle-kit eleventy esbuild eslint fc-cache
    fc-list ffmpeg ffprobe firebase flake8 flyctl g++ gcc gcloud gcov gcovr gofmt goimports
    golangci-lint govulncheck gpg grype hadolint hugo husky identify inkscape isort jasmine javac jest
    jshint jsonlint k6 karma knip kotlinc ktlint kubeconform kubectl kubeval latexmk lcov ld lint-staged
    lipo lychee magick makensis markdownlint markdownlint-cli2 mocha modprobe mount msbuild mypy mysql
    netlify next ninja nodemon npm-check nuget nuxt nvidia-smi objdump openssl osv-scanner otool oxlint
    pandoc parcel patch-package pdflatex perltidy pg_isready phpcbf phpcs phpstan phpunit playwright
    postcss prettier prisma protoc psalm psql publint pyflakes pylint pyright pytest redis-cli rimraf
    rollup rspec rsync rubocop ruff rustc rustfmt sass scp semgrep service shellcheck shfmt size-limit
    sphinx-build sqlite3 ssh-add ssh-keyscan standard staticcheck stylelint svelte-check svgo swc
    swiftformat swiftlint syft systemctl tailwindcss tap tape taplo terraform tflint tidy trivy tsc tsup
    twine typedoc typos umount valgrind vercel vite vitest vsce vue-tsc webpack wrangler xcodebuild
    xcpretty xcrun xo yamllint
    """.split()
)
"""Compilers, linters, test runners, and what publishes elsewhere: none pushes to the repository."""
_SAFE_VERBS: dict[str, frozenset[str]] = {
    tool: frozenset(verbs.split())
    for tools, verbs in {
        "cargo": "audit bench binstall build check clean clippy deny doc fetch fmt hack"
        " install llvm-cov machete metadata miri ndk nextest package publish tarpaulin test tree"
        " update version zigbuild",
        "go": "build clean env fmt get install list mod test version vet work",
        "dotnet": "build clean format msbuild nuget pack publish restore test workload",
        "flutter dart": "analyze build clean config create doctor format gen-l10n precache pub test",
        "deno": "bench cache check compile fmt install lint test types",
        "uv": "add build cache export init lock pip publish python self sync tree venv version",
        "poetry pdm pipenv hatch rye": "add build check config env export install lock publish self"
        " show sync update",
        "conda mamba micromamba": "activate config create env info install list update",
        "bundle": "check config install lock update",
        "gem": "build install list push update",
        "composer": "audit check-platform-reqs config diagnose dump-autoload install require show"
        " update validate",
        "mix": "compile credo deps deps.compile deps.get dialyzer docs ecto.create ecto.migrate"
        " ecto.setup format hex.audit hex.publish local.hex local.rebar sobelow test",
        "bazel bazelisk": "build clean fetch info query test version",
        "swift": "build test",
        "zig": "fmt test version",
        "meson": "compile configure install setup test",
        "stack cabal": "build check configure haddock install sdist setup test update upload",
        "pod": "install lib repo update",
        "helm": "dependency lint package pull push registry repo template upgrade",
        "nix": "build flake profile",
        "corepack": "enable disable prepare install",
        "nvm": "install use alias ls",
        "rustup": "component default install override show target toolchain update self",
        "coverage": "combine erase html json lcov report xml",
        "mkdocs docusaurus jekyll gatsby storybook": "build",
        "docker-compose": "build down logs pull up ps",
        "R": "CMD",
        "pre-commit": "install run",
        "pipx": "install",
        "mise": "install trust",
        "fnm volta asdf": "install use",
        "lake": "build test update",
        "ansible-galaxy": "collection install role",
    }.items()
    for tool in tools.split()
}
_NPM = {"npm", "yarn", "pnpm", "bun"}
_NPM_SAFE = frozenset(
    """
    add audit bin cache ci config dedupe fetch get i import info init install link list login logout ls
    outdated pack pm prune rebuild root set setup store unlink up update view why
    """.split()
)
_NPM_ELSEWHERE = {"-r", "--recursive", "-F", "-C", "-w", "-ws", "workspace", "workspaces", "exec-all"}
"""Then the script is another package's."""
_RUN_NEXT = {
    "timeout",
    "xargs",
    "nohup",
    "stdbuf",
    "retry",
    "caffeinate",
    "xvfb-run",
    "npx",
    "bunx",
    "pnpx",
    "uvx",
}
_RUN_NEXT |= {"nyc", "c8", "corepack-run", "cross-env", "dotenv", "nice", "ionice", "setsid", "wine", "arch"}
"""They run the command after them."""
_RUN_VERB = {
    **dict.fromkeys(
        ("uv", "poetry", "pdm", "pipenv", "hatch", "rye", "conda", "mamba", "micromamba"), {"run"}
    ),
    **dict.fromkeys(("npm", "pnpm", "yarn"), {"exec", "dlx", "x"}),
    **{"bun": {"x"}, "bundle": {"exec"}, "pipx": {"run"}, "mise": {"exec", "x"}},
}
_SHELLS = {"sh", "bash", "dash", "zsh", "source", "."}
_LANGUAGES = re.compile(
    r"node|deno|bun|tsx|ts-node|python[\d.]*|py|ruby|perl|php|pwsh|powershell|osascript|Rscript|lua"
)
_TASKS = frozenset(
    """
    ant composer-run gmake grunt gulp inv invoke just lerna-lite make ng nox nx rake react-scripts task
    tox turbo vue-cli-service
    """.split()
)
"""They run what the project says."""
_BUILD_TOOLS = {"gradle", "gradlew", "mvn", "mvnw", "sbt"}
_LOUD_TASK = re.compile(
    r"release|publish|deploy|push|final|candidate|bump|\btag|gh-pages|\$|\0", re.IGNORECASE
)
_GIT_LOCAL = frozenset(
    """
    add am apply archive bisect blame branch bundle cat-file check-ignore check-ref-format checkout
    cherry-pick clean commit commit-tree count-objects describe diff diff-files diff-index diff-tree
    fast-export for-each-ref format-patch fsck gc grep hash-object init interpret-trailers log ls-files
    ls-tree maintenance merge merge-base merge-file mktree mv name-rev notes range-diff read-tree rebase
    reflog reset restore rev-list rev-parse revert rm shortlog show show-ref sparse-checkout stash
    status stripspace switch symbolic-ref tag update-index update-ref var verify-commit verify-tag
    version whatchanged worktree write-tree
    """.split()
)
_GIT_READS = {"clone", "fetch", "ls-remote", "pull"}
_GIT_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix"}

GIT_PUSH = re.compile(r"""\bgit\b['"]?.{0,60}?\bpush\b""", re.DOTALL)
_PUSHERS = re.compile(
    r"""gh-pages|gh-deploy|ghp-import|semantic-release|release-it|standard-version|changesets?\b|goreleaser|\blerna\b
    |bump2?version|\bbumpp\b|bump-my-version|commitizen|cargo[\s'",-]+(?:release|smart-release|workspaces)
    |release:(?:prepare|perform)|maven-release-plugin|simple-git|isomorphic-git|nodegit|gitpython|\bgit\.Repo\b
    |dulwich|pygit2|\bjgit\b|angular-cli-ghpages|bundler/gem_tasks|deploy_to_branch|nebula\.release|axion-release
    |net\.researchgate\.release|mike\s+(?:deploy|set-default)""",
    re.IGNORECASE | re.VERBOSE,
)
_CODE = re.compile(
    r"(?:.*\.(?:sh|bash|zsh|ps1|bat|cmd|py|js|cjs|mjs|ts|mts|cts|rb|pl|php|lua|r|go|rs|java|kt|kts|groovy|gradle|cs|csx"
    r"|mk|mak|toml|ini|cfg|xml|rake|gemspec|just|fish|exs?|jl|swift)|package\.json|[^.]+|.*file(?:\..*)?|taskfile.*|"
    r"lerna\.json|nx\.json|turbo\.json|\.releaserc.*|\.release-it.*)",
    re.IGNORECASE,
)
_SKIPPED = {
    ".git",
    "node_modules",
    "vendor",
    "venv",
    ".venv",
    "dist",
    "target",
    "__pycache__",
    "workflows",
    ".tox",
}


@lru_cache(maxsize=16)
def pushing_file(repo: str) -> str | None:
    """A file of the repository that pushes, or names a tool that does; "" if there are too many."""
    seen = 0
    for folder, folders, files in os.walk(repo):
        folders[:] = sorted(f for f in folders if f not in _SKIPPED)
        for name in sorted(files):
            if not _CODE.fullmatch(name):
                continue
            seen += 1
            if seen > 20_000:
                return ""
            path = Path(folder, name)
            try:
                if path.stat().st_size > 512 * 1024:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if ("git" in text and GIT_PUSH.search(text)) or _PUSHERS.search(text):
                return path.relative_to(repo).as_posix()
    return None


# --- scripts -----------------------------------------------------------------------------------------------


def read_script(text: str, scope: Scope, line: int, shell: str | None = None) -> None:
    """``scope.env`` has the variables that carry the token."""
    needs, state = scope.needs, scope.state
    token = bool(scope.env) or state.gh or scope.has_token(text)
    _signs(text, scope, line, token)
    if not (token or state.git or state.oidc):
        return
    if scope.depth > 6:
        needs.unknown.append((line, "scripts that call each other go too deep"))
        return
    marked = _marked(text, scope)
    if shell is not None and shell.strip() and not re.match(r"(?:/\S*/)?(?:ba|da|z)?sh\b", shell.strip()):
        _other_shell(marked, shell.split()[0], scope, line, token)
        return
    try:
        commands, functions = read_shell(marked, [])
    except (Unclear, RecursionError):
        needs.unknown.append((line, "the script's quotes don't add up"))
        return
    folders = [
        c.rest()[0]
        for c in commands
        if c.name in ("cd", "pushd") and c.rest() and c.rest()[0] not in ("-", "..")
    ]
    if folders:
        scope = replace(scope, folders=(*scope.folders, *_within(scope.folders, folders)))
    reader = _Reader(scope, line, token, functions)
    reader.others = commands
    for command in commands:
        if needs.unknown and scope.depth:
            return  # said already
        if command.array:
            if token or GIT_PUSH.search(" ".join(command.args())):
                reader.unknown("what the list of a command is used for isn't known")
        elif not command.pattern:
            reader.command(command)
        for inner in re.findall(r"`([^`]*)`", " ".join(command.args())):
            read_script(inner, replace(scope, depth=scope.depth + 1), line)


_EXPRESSION = "${WG_EXPR}"


def _marked(text: str, scope: Scope) -> str:
    """The script with ``VALUE`` for each expression that is the token, and a variable for the others."""
    parts, at = [], 0
    for expr in find_expressions(text):
        parts += [
            text[at : expr.start],
            VALUE if scope.has_token(text[expr.start : expr.end]) else _EXPRESSION,
        ]
        at = expr.end
    return "".join(parts) + text[at:]


def _other_shell(text: str, shell: str, scope: Scope, line: int, token: bool) -> None:
    """PowerShell, cmd, Python and others: understood only without the token."""
    reader = _Reader(scope, line, False, set())
    if token:
        reader.unknown(f"what the {shell} script does with the token isn't known")
    elif GIT_PUSH.search(text):
        reader.pushes("git push")
    elif _PUSHERS.search(text):
        reader.unknown(f"the {shell} script may push with the checkout's token")
    elif re.match(r"pwsh|powershell|cmd|msys2|wsl", shell):
        for row in re.split(r"[\n;|]|&&", re.sub(r"[`^]\r?\n", " ", text)):
            words = row.strip().lstrip("&@").replace('"', "").replace("'", "").split()
            if (
                words
                and re.match(r"[\w.~\\/-]+$", words[0])
                and not re.match(r"[A-Za-z]+-[A-Z]\w+$|\d", words[0])
            ):
                if words[0].lower() not in _POWERSHELL_WORDS:
                    reader.words([words[0].replace("\\", "/"), *words[1:]])
    else:
        reader.project(shell, f"the {shell} script")


_POWERSHELL_WORDS = {
    *(
        "if",
        "else",
        "elseif",
        "foreach",
        "for",
        "while",
        "do",
        "try",
        "catch",
        "finally",
        "function",
        "param",
        "return",
    ),
    *(
        "switch",
        "throw",
        "exit",
        "break",
        "continue",
        "call",
        "setlocal",
        "endlocal",
        "rem",
        "begin",
        "process",
        "end",
    ),
    *(
        "dir",
        "del",
        "copy",
        "move",
        "xcopy",
        "robocopy",
        "md",
        "rd",
        "ren",
        "start",
        "title",
        "iwr",
        "irm",
        "gci",
        "refreshenv",
    ),
}


def _signs(text: str, scope: Scope, line: int, token: bool) -> None:
    """An OIDC token, asked for by what a script runs."""
    provenance = "NPM_CONFIG_PROVENANCE" in scope.names
    if re.search(
        r"ACTIONS_ID_TOKEN_REQUEST|\bcosign\s+(?:sign|attest)|--provenance\b|trusted-publishing", text
    ):
        provenance = True
    own = any(re.search(r"NPM|NODE_AUTH|YARN", name) for name in scope.names - scope.env)
    if re.search(r"\b(?:npm|yarn|pnpm|bun|changeset|lerna)\b[^\n;&|]*\bpublish\b", text) and not own:
        provenance |= not (token and scope.env <= {"NODE_AUTH_TOKEN", "NPM_TOKEN"} and scope.env)
    if re.search(r"\buv\s+publish\b", text) and not any("UV_PUBLISH" in name for name in scope.names):
        provenance = True
    if re.search(r"\btwine\s+upload|\bpdm\s+publish|\bpub\s+publish|\bsyft\s+attest", text):
        provenance |= not any(re.search(r"TWINE|PYPI|PDM|PUB_", name) for name in scope.names)
    if provenance:
        scope.needs.add("id-token:write", line, "a script that signs in with OIDC")


def _within(folders: Iterable[str], inner: Iterable[str]) -> list[str]:
    return [posixpath.normpath(posixpath.join(folder, each)) for each in inner for folder in folders][:16]


class _Reader:
    def __init__(self, scope: Scope, line: int, token: bool, functions: set[str]) -> None:
        self.scope, self.line, self.token, self.functions = scope, line, token, functions
        self.others: list[Command] = []

    def unknown(self, why: str) -> None:
        self.scope.needs.unknown.append((self.line, why.replace(VALUE, "...").replace(_EXPRESSION, "...")))

    def add(self, wanted: str, what: str) -> None:
        self.scope.needs.add(wanted, self.line, what.replace(VALUE, "...").replace(_EXPRESSION, "..."))

    def pushes(self, what: str) -> None:
        if self.scope.state.git or self.token:
            self.add("contents:write", what)

    def carries(self, words: Iterable[str]) -> bool:
        """Is the token written in one of the words?"""
        text = " ".join(words)
        names = {n.upper() for n in re.findall(r"\$\{?[#!]?(\w+)", text)}
        return VALUE in text or bool(names & self.scope.env) or ("*" in self.scope.env and "$" in text)

    def follow(self, script: str) -> None:
        read_script(script, replace(self.scope, depth=self.scope.depth + 1), self.line)

    def project(self, tool: str, shown: str, words: Iterable[str] = ()) -> None:
        """A program of the project: what it calls can't be seen, so nothing in the repository may push."""
        repo = self.scope.wf.repo
        if repo is None:
            self.unknown(f"what '{shown}' runs isn't known: the repository isn't here")
        elif any(_LOUD_TASK.search(w) for w in words):
            self.unknown(f"'{shown}' may push with the checkout's token")
        elif (file := pushing_file(str(repo))) is not None:
            self.unknown(
                f"'{shown}' may push with the checkout's token, as {file or 'a file of the repository'} does"
            )

    def command(self, command: Command) -> None:
        words = [command.name, *command.rest()]
        tool = _tool(words[0])
        if self.token and self.passes_on(command, tool):
            self.unknown("a script passes the token on")
            return
        plain = [w for w in words[1:] if not w.startswith("-")]
        if (
            (tool in _SHELLS or _LANGUAGES.fullmatch(tool))
            and tool not in ("bun", "source", ".")
            and not plain
        ):
            piped = next((other for other in self.others if other.piped_to is command), None)
            if command.body:
                if tool in _SHELLS:
                    self.follow(command.body)
                elif self.token or GIT_PUSH.search(command.body):
                    self.unknown(f"what '{tool}' reads and runs isn't known")
                else:
                    self.project(tool, tool)
                return
            if piped is not None or command.stdin:
                if self.token or piped is None or _tool(piped.name) not in ("curl", "wget"):
                    self.unknown(f"what '{tool}' reads and runs isn't known")
                return  # curl ... | sh installs something, as an action would
        self.words(words)

    def passes_on(self, command: Command, tool: str) -> bool:
        """Does the token go anywhere but to a command that is looked at?"""
        if command.args()[:1] == ["env"] and not command.name:
            tool = "env"
        if tool in ("env", "printenv", "export", "set", "declare") and (command.files() or command.piped_to):
            return True
        if tool in ("gh", "curl", "wget", "docker", "podman", "helm", "git", "[", "[[", "test"):
            return bool(self.carries(command.files()))
        if not self.carries([*(w.text for w in command.words), command.body]):
            return False
        after = command.piped_to
        rest = after.rest() if after is not None else []
        login = after is not None and (
            _tool(after.name) in ("docker", "podman", "helm", "gh") and "login" in rest
        )
        return not (tool in ("echo", "printf") and login)

    def words(self, words: list[str]) -> None:
        name, rest = words[0], words[1:]
        tool = _tool(name)
        shown = " ".join([tool, *rest[:2]])
        if name in _KEYWORDS or name in self.functions:
            return
        if re.search(r"(?:^|/)(?:vendor/bin|node_modules/\.bin|\.?venv/(?:bin|Scripts))/[^/]+$", name):
            name = tool
        if tool in ("eval", "trap") and rest:
            if not rest[0].startswith("$("):
                self.follow(" ".join(rest) if tool == "eval" else rest[0])
            elif self.token or not any(other.name == "ssh-agent" for other in self.others):
                self.unknown(f"what '{tool}' runs isn't known")
            return
        if name.startswith("$") or VALUE in name or "`" in name:
            self.unknown(f"which command '{name}' is isn't known")
            return
        if (then := _next(tool, rest)) is not None:
            if then:
                self.words(then)
            else:
                self.unknown(f"what '{shown}' runs isn't known")
            return
        if tool == "git":
            self.git(rest)
        elif tool == "gh":
            if self.token:
                self.gh(rest)
        elif tool == "find":
            starts = [i for i, w in enumerate(rest) if w in ("-exec", "-execdir", "-ok", "-okdir")]
            for i, end in zip(starts, [*starts, len(rest)][1:], strict=True):
                self.words([w for w in rest[i + 1 : end] if w not in ("{}", ";", "+")] or ["$"])
        elif tool in ("awk", "gawk", "mawk"):
            if "system(" in "".join(rest) or "|" in "".join(rest) and "getline" in "".join(rest):
                self.unknown(f"what '{tool}' runs isn't known")
        elif tool in ("curl", "wget", "http"):
            if self.token:
                self.curl(tool, rest)
        elif tool in ("docker", "podman", "buildah", "crane", "skopeo", "oras") or (
            tool == "helm" and self.token
        ):
            self.docker(tool, rest, shown)
        elif tool in _PLAIN and "/" not in name.removeprefix("/usr/bin/").removeprefix("/bin/"):
            return
        elif tool in _NPM:
            self.npm(tool, rest, shown)
        elif self.token:
            self.unknown(f"what '{shown}' does with the token isn't known")
        else:
            self.program(name, tool, rest, shown)

    def program(self, name: str, tool: str, rest: list[str], shown: str) -> None:
        """Without the token, but git's credentials are there (or the job may sign)."""
        if rest and rest[0].startswith("+"):  # cargo +nightly
            rest = rest[1:]
        plain = [w for w in rest if not re.match(r"-|\w+=", w)]
        if rest and set(rest) <= {"--version", "-v", "-V", "--help"} or tool == "ssh-agent" and not plain:
            return
        if tool in _SHELLS or _LANGUAGES.fullmatch(tool):
            self.interpreter(tool, rest, plain, shown)
        elif "/" in name and tool not in _BUILD_TOOLS:
            self.file(name, tool, shown, plain)
        elif tool in _TASKS | _BUILD_TOOLS:
            self.project(tool, shown, plain)
        elif tool in _SAFE_VERBS:
            if (
                not plain
                or plain[0] not in _SAFE_VERBS[tool]
                or (plain[0] == "pub" and {"run", "global"} & {*plain})
            ):
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif tool in ("npm-run-all", "run-s", "run-p", "concurrently"):
            for word in plain:
                script = word.removeprefix("npm:")
                self.follow(word) if tool == "concurrently" and script == word else self.npm(
                    "npm", ["run", script], shown
                )
        elif tool not in _NEVER_PUSH or any(_LOUD_TASK.search(w) for w in _targets(tool, rest)):
            self.unknown(f"'{shown}' may push with the checkout's token")

    def file(self, path: str, tool: str, shown: str, words: Iterable[str]) -> None:
        """A file of the project runs."""
        texts = self.scope.files(path)
        if not texts:
            self.unknown(f"'{shown}' may push with the checkout's token: the file isn't here")
            return
        for text in texts:
            if re.match(r"#!.*\b(?:ba|da|z)?sh\b", text) or path.endswith((".sh", ".bash")):
                if (key := ("sh", text, self.scope.folders)) not in self.scope.state.read:
                    self.scope.state.read.add(key)
                    inner = replace(self.scope, env=frozenset(), depth=self.scope.depth + 1)
                    read_script(text, inner, self.line)
            elif GIT_PUSH.search(text):
                self.pushes(shown)
            else:
                self.project(tool, shown, words)

    def interpreter(self, tool: str, rest: list[str], plain: list[str], shown: str) -> None:
        inline = next(
            (i for i, w in enumerate(rest) if re.fullmatch(r"-\w*[cep]|--eval|--print|-Command", w)), None
        )
        if inline is not None and tool not in ("source", ".") and "-m" not in rest[:inline]:
            code = rest[inline + 1] if inline + 1 < len(rest) else "$"
            if tool in _SHELLS:
                self.follow(code)
            elif GIT_PUSH.search(code) or _PUSHERS.search(code):
                self.unknown(f"what the text '{tool}' runs does isn't known")
            else:
                self.project(tool, tool)
        elif "-m" in rest and tool.startswith(("python", "py")):
            at = rest.index("-m")
            module = rest[at + 1 : at + 2]
            if module not in (["build"], ["venv"], ["pip"], ["unittest"], ["compileall"], ["ensurepip"]):
                self.words([*(module or ["$"]), *rest[at + 2 :]])
        elif tool == "deno":
            if not plain or plain[0] not in _SAFE_VERBS["deno"]:
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif (
            tool in ("source", ".")
            and plain
            and re.search(r"(?:^|/)activate$|\.cargo/env$|/(?:setvars|nvm)\.sh$", plain[0])
        ):
            return
        elif tool == "node" and "--test" in rest or not plain:
            self.project(tool, shown)
        elif re.search(r"\$|\0", plain[0]):
            self.unknown(f"what '{shown}' runs isn't known")
        else:
            self.file(plain[0], tool, shown, plain[1:])

    # --- npm ---

    def npm(self, tool: str, rest: list[str], shown: str) -> None:
        plain = [w for w in rest if not w.startswith("-")]
        verb = plain[0] if plain else ""
        if "publish" in plain and verb != "run":
            if self.token:
                self.add("packages:write", shown)
            self.scripts(
                ("prepublishOnly", "prepack", "prepare", "publish", "postpublish"), shown, missing=False
            )
            return
        if not plain and tool != "yarn" or set(rest) == {"--version"}:
            return
        if self.token:
            if (
                (not verb or verb in _NPM_SAFE)
                and self.scope.env <= {"NODE_AUTH_TOKEN", "NPM_TOKEN"}
                and self.scope.env
            ):
                self.add("packages:read", shown)
            else:
                self.unknown(f"what '{shown}' does with the token isn't known")
                return
        if not verb or verb in _NPM_SAFE:
            self.scripts(("preinstall", "install", "postinstall", "prepare"), shown, missing=False)
        elif any(w in _NPM_ELSEWHERE or re.match(r"--(?:filter|prefix|cwd|workspace|dir)", w) for w in rest):
            self.project(tool, shown, plain)
        elif tool == "bun" and verb in ("test", "build"):
            return
        else:
            name = (plain[1:] or [""])[0] if verb in ("run", "run-script") else verb
            name = "test" if verb in ("t", "tst") else name
            found = self.scripts(
                (f"pre{name}", name, f"post{name}"), shown, missing="--if-present" not in rest
            )
            if not found and verb == name:
                self.words([name, *rest[rest.index(verb) + 1 :]])  # yarn tsc: a tool of the project

    def scripts(self, names: tuple[str, ...], shown: str, missing: bool) -> bool:
        """Reads scripts of ``package.json``; whether the one in the middle is there."""
        texts, there = self.scope.files("package.json"), False
        if not texts and missing:
            self.unknown(f"what '{shown}' runs isn't known: package.json isn't here")
            return True
        for text in texts:
            try:
                known = json.loads(text)["scripts"]
            except (ValueError, KeyError, TypeError):
                known = {}
            for name in names if isinstance(known, dict) else ():
                there |= name == names[1] and name in known
                key = ("npm", text, name)
                if isinstance(known.get(name), str) and key not in self.scope.state.read:
                    self.scope.state.read.add(key)
                    inner = replace(self.scope, env=frozenset(), depth=self.scope.depth + 1)
                    read_script(known[name], inner, self.line)
        if missing and not there and shown.split()[1:2] in (["run"], ["run-script"], ["test"]):
            self.unknown(f"what '{shown}' runs isn't known")
            return True
        return there

    # --- docker ---

    def docker(self, tool: str, rest: list[str], shown: str) -> None:
        text = " ".join(rest)
        if self.token:
            if "login" in rest and re.search(r"ghcr\.io|docker\.pkg\.github|\$|\0", text):
                self.add("packages:write", f"{tool} login")
            elif re.search(r"ghcr\.io|docker\.pkg\.github", text):
                self.add("packages:write", shown)
            if re.search(r"(?:^| )(?:-e|--env|--env-file|--secret|--build-arg)\b", text) or self.carries(
                rest
            ):
                if "login" not in rest:
                    self.unknown(f"what '{shown}' does with the token isn't known")
        elif re.search(r"\bgit\b", text) or (
            "run" in rest and ("compose" in rest or re.search(r"(?:^| )(?:-v|--volume|--mount)\b", text))
        ):
            self.unknown(f"'{shown}' may push with the checkout's token")

    # --- git ---

    def git(self, rest: list[str]) -> None:
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in _GIT_VALUE else rest[1:]
        verb, more, state = rest[0] if rest else "", rest[1:], self.scope.state
        can = state.git or self.token
        if verb in ("config", "remote", "clone") and self.token and self.carries(more):
            state.git = can = True
        if not verb or verb in _GIT_LOCAL or not can:
            return
        if verb == "push" or (verb in ("subtree", "lfs") and "push" in more):
            self.add("contents:write", f"git {verb}" if verb == "push" else f"git {verb} push")
        elif verb in _GIT_READS or verb in ("lfs", "subtree"):
            self.add("contents:read", f"git {verb}")
        elif verb == "submodule":
            self.add("contents:read", "git submodule")
            if "foreach" in more:
                inner = [w for w in more[more.index("foreach") + 1 :] if not w.startswith("--")]
                self.follow(" ".join(inner))
        elif verb == "config":
            if any(re.match(r"alias\.|core\.(?:hookspath|sshcommand)", w, re.IGNORECASE) for w in more):
                self.unknown("git is given commands of its own")
        elif verb == "remote":
            if {"update", "show", "prune"} & set(more):
                self.add("contents:read", "git remote")
        else:
            self.unknown(f"what 'git {verb}' does isn't known")

    # --- gh ---

    def gh(self, rest: list[str]) -> None:
        if rest[:1] == ["api"]:
            method, plain = _parsed(rest[1:], _GH_VALUE, _GH_SENDS)
            if [p.strip("/") for p in plain] == ["graphql"]:
                self.graphql(rest[1:])
                return
            self.address(method, plain[0] if plain else "", "gh api")
            return
        words = [w for w in rest if not w.startswith("-")]
        if not words:
            return
        command = " ".join(words[:2])
        known = GH.get(command, GH.get(words[0]))
        if known is None:
            self.unknown(f"what 'gh {command}' needs isn't known")
            return
        if command == "auth login":
            self.scope.state.gh = True
        elif command == "auth setup-git":
            self.scope.state.git = True
        text = " ".join(rest)
        if command == "pr view":
            given = [w.partition("=")[2] for w in rest if w.startswith("--json=")]
            given += [after for w, after in zip(rest, [*rest[1:], ""], strict=True) if w == "--json"]
            fields = {field.strip() for value in given for field in value.split(",")}
            if fields and fields <= PULL_FIELDS | {"closingIssuesReferences"}:
                known = GH["pr list"]
                if "closingIssuesReferences" in fields:
                    known += " issues:read"
        if "statusCheckRollup" in text:
            known += f" {CHECKS}"
        if "--discussion-category" in text:
            known += " discussions:write"
        self.add(known, f"gh {command}")

    def graphql(self, rest: list[str]) -> None:
        """``gh api graphql -f query='...'``"""
        text = None
        for i, word in enumerate(rest):
            option = re.match(r"(-[fF]|--(?:raw-)?field)(?:=|(?=.)|$)", word, re.DOTALL)
            value = (word[option.end() :] or "".join(rest[i + 1 : i + 2])) if option else ""
            if word.startswith("--input") or (value.startswith("query=") and text is not None):
                text = None
                break
            if value.startswith("query="):
                text = value.removeprefix("query=")
        try:
            if text is None or re.match(r"@|\$", text):
                raise graphql.Unread("the text of a GraphQL query isn't in sight")
            shown = " ".join(rest)
            events = self.scope.wf.triggers() if re.search(r"pull|\bpr\b", shown, re.IGNORECASE) else set()
            for wanted, what in graphql_needs(text.replace(_EXPRESSION, VALUE), self.scope, shown, events):
                self.add(wanted, what)
        except graphql.Unread as why:
            self.unknown(str(why))

    def curl(self, tool: str, rest: list[str]) -> None:
        method, plain = _parsed(
            rest, *((_WGET_VALUE, _WGET_SENDS) if tool == "wget" else (_CURL_VALUE, _CURL_SENDS))
        )
        for url in plain:
            if "uploads.github.com" in url:
                self.add("contents:write", "an upload to a release")
            elif re.match(r"(?:https?://)?api\.github\.com\b", url) or url.startswith(("$", VALUE)):
                self.address(method, url, tool)
            elif self.carries(rest) or any("TOKEN" in word.upper() for word in rest):
                self.unknown("a script sends a token to another server")

    def address(self, method: str, route: str, tool: str) -> None:
        wanted = route_needs(method, route)
        if wanted is None:
            shown = "a GraphQL call" if "graphql" in route else f"'{tool} {route}'"
            self.unknown(f"what {shown} needs isn't known")
            return
        about_pull = re.search(r"pull|\bpr\b|_pr\b|pr_", route, re.IGNORECASE)
        events = self.scope.wf.triggers() if about_pull or "|" not in wanted else set()
        self.add(wanted_for(wanted, events), tool)


def _targets(tool: str, rest: list[str]) -> list[str]:
    """The targets a build tool is asked for by name: they may be the project's own."""
    if tool == "cmake":
        return [w for before, w in zip(rest, rest[1:], strict=False) if before in ("--target", "-t")]
    return [w for w in rest if not w.startswith("-")] if tool == "ninja" else []


def _tool(name: str) -> str:
    return (
        posixpath.basename(name.replace("\\", "/"))
        .removesuffix(".exe")
        .removesuffix(".cmd")
        .removesuffix(".bat")
    )


def _next(tool: str, rest: list[str]) -> list[str] | None:
    """The command that ``tool`` runs; [] if it can't be told, None if it runs none."""
    if tool in _RUN_VERB:
        plain = [i for i, w in enumerate(rest) if not w.startswith("-")]
        if not plain or rest[plain[0]] not in _RUN_VERB[tool]:
            return None
        rest = rest[plain[0] + 1 :]
    elif tool not in _RUN_NEXT:
        return None
    # timeout -k 30s 2m pwsh ...: the first word that can be a program
    for i, word in enumerate(rest):
        if word == "--" or re.match(r"-|\d+(?:\.\d+)?[smhd]?$|\w+=", word):
            continue
        if i and rest[i - 1] in (
            "-n",
            "-p",
            "--package",
            "--with",
            "--from",
            "-I",
            "-e",
            "--python",
            "-c",
            "--group",
        ):
            if tool != "xargs" or rest[i - 1] == "-I":
                continue
        if word.startswith("$") or VALUE in word:
            return []
        return [re.sub(r"(?<=.)@[^/]*$", "", word), *rest[i + 1 :]]
    return []


# --- options --------------------------------------------------------------------------------

_GH_VALUE = {
    *(
        "-X",
        "--method",
        "-H",
        "--header",
        "-f",
        "-F",
        "--field",
        "--raw-field",
        "-q",
        "--jq",
        "-t",
        "--template",
    ),
    *("--input", "--cache", "--hostname", "-p", "--preview"),
}
_GH_SENDS = {"-f", "-F", "--field", "--raw-field", "--input"}
_CURL_SENDS = {
    *(
        "-d",
        "--data",
        "--data-ascii",
        "--data-binary",
        "--data-raw",
        "--data-urlencode",
        "--json",
        "-F",
        "--form",
    ),
    "--form-string",
}
_CURL_VALUE = _CURL_SENDS | {
    *(
        "-X",
        "--request",
        "-H",
        "--header",
        "-o",
        "--output",
        "-w",
        "--write-out",
        "-u",
        "--user",
        "-A",
        "-T",
        "-m",
    ),
    *(
        "--user-agent",
        "--upload-file",
        "--retry",
        "--retry-delay",
        "--retry-max-time",
        "--connect-timeout",
        "-b",
    ),
    *(
        "--max-time",
        "-e",
        "--referer",
        "-x",
        "--proxy",
        "--url",
        "--cacert",
        "--cert",
        "--key",
        "-c",
        "-D",
        "-E",
        "-K",
    ),
    *(
        "--cookie",
        "--cookie-jar",
        "--dump-header",
        "--resolve",
        "--oauth2-bearer",
        "--url-query",
        "--output-dir",
        "-r",
    ),
    *("--limit-rate", "-C", "--config", "-z", "-y", "-Y", "-Q", "-P", "-U"),
}
_WGET_SENDS = {"--post-data", "--post-file", "--body-data", "--body-file"}
_WGET_VALUE = _WGET_SENDS | {
    "--method",
    "--header",
    "-O",
    "-o",
    "-P",
    "-t",
    "-T",
    "--user",
    "--password",
    "-U",
}


def _parsed(rest: list[str], takes: set[str], sends: set[str]) -> tuple[str, list[str]]:
    """The method and the arguments that aren't options, of a ``gh api``, ``curl`` or ``wget`` command."""
    method, sent, plain, i = "", "", [], 0
    while i < len(rest):
        word = rest[i]
        i += 1
        options: list[tuple[str, str | None]] = []
        if word.startswith("--"):
            option, equals, value = word.partition("=")
            options.append((option, value if equals else None))
        elif word.startswith("-") and len(word) > 1:
            for at in range(1, len(word)):  # -sSfX DELETE, -fbody=x, -XPOST
                option = f"-{word[at]}"
                if option in takes:
                    options.append((option, word[at + 1 :].removeprefix("=") or None))
                    break
                options.append((option, ""))
        else:
            plain.append(word)
        for option, value in options:
            if option in takes and value is None:
                value = rest[i] if i < len(rest) else ""
                i += 1
            if option in ("-X", "--method", "--request"):
                method = value or "$"
            elif option in sends:
                sent = sent or "POST"
            elif option in ("-T", "--upload-file"):
                sent = "PUT"
            elif option in ("-G", "--get", "-I", "--head") and "-X" in takes and "--jq" not in takes:
                sent = "GET"
            elif option == "--url" and value:
                plain.append(value)
    return (method or sent or "GET").strip("\"'").upper(), plain
