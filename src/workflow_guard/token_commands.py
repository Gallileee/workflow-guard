"""What the commands of a script do with the GITHUB_TOKEN, for ``permissions.py``.

A script can use the token when it is in its environment or pasted into it, when ``gh`` is signed in, or
when ``actions/checkout`` left git's credentials (then only to push). In all of these cases each command
has to be one that is known here, or that is written out in a file of the repository that is. A command
nobody listed makes the job unknown: guessing which ones look dangerous was tried first, and an
independent test found dozens that didn't.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable
from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING

from .api import CALLS
from .expressions import find_expressions
from .flow import VALUE, Command
from .quoting import Unclear, read_shell
from .token_uses import GH, choose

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
    pgrep pip pip3 pkill popd printenv printf ps pushd pwd pwgen read readarray readlink
    readonly realpath return rev rm rmdir sed seq set sha1sum sha256sum sha512sum shasum shift shopt
    shuf sleep sort split stat strings strip sum sw_vers sync tac tail tar tee test touch tr true
    truncate type typeset ulimit umask uname uniq unlink unset unxz unzip uptime wait wc which who
    whoami winget xmllint xxd xz yq yum zcat zip zstd
    """.split()
)
"""Tools of the system: they neither use the token from the environment nor push."""
_NEVER_PUSH = frozenset(
    """
    actionlint adb ansible-lint ar astro attw autoconf automake autopoint autoreconf aws az babel bandit
    biome black buf c++ c8 cabal-fmt cc ccache clang clang++ clang-format clang-tidy cloc cmake codecov
    codespell composer-normalize convert corepack cosign coverage cppcheck createdb cspell ctest cypress
    datadog-ci depcheck dialyzer docker-compose doxygen dpkg-deb dprint drizzle-kit esbuild eslint
    fc-cache fc-list ffmpeg ffprobe firebase flake8 flyctl g++ gcc gcloud gcov gcovr gofmt goimports
    golangci-lint govulncheck gpg grype hadolint identify inkscape isort javac jest jshint jsonlint k6
    knip kotlinc ktlint kubeconform kubectl kubeval latexmk lcov ld lipo lychee magick makensis
    markdownlint markdownlint-cli2 mocha modprobe mount msbuild mypy mysql netlify next ninja nuget nuxt
    nvidia-smi nvm nyc objdump openssl osv-scanner otool oxlint pandoc patch-package pdflatex perltidy
    pg_isready phpcbf phpcs phpstan phpunit playwright postcss prettier prisma protoc psalm psql publint
    pyflakes pylint pyright pytest redis-cli rimraf rollup rspec rsync rubocop ruff rustc rustfmt rustup
    sass scp semgrep service shellcheck shfmt size-limit sphinx-build sqlite3 ssh-add ssh-agent
    ssh-keyscan staticcheck stylelint svelte-check svgo swc swiftformat swiftlint syft systemctl
    tailwindcss tap taplo terraform tflint tidy trivy tsc tsup twine typedoc typos umount valgrind
    vercel vite vitest vsce vue-tsc webpack wrangler xcodebuild xcpretty xcrun yamllint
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
        "dotnet": "build clean format msbuild nuget pack publish restore test tool workload",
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
        "nix": "build develop flake profile",
        "husky": "install",
        "pre-commit": "install run",
        "pipx": "install",
        "mise": "install trust",
        "fnm volta asdf": "install use",
        "lake": "build exe test update",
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
_RUN_NEXT |= {"cross-env", "dotenv", "nice", "ionice", "setsid", "wine", "arch"}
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
_TASKS = {
    "make": ("Makefile", "makefile", "GNUmakefile"),
    "gmake": ("Makefile", "makefile", "GNUmakefile"),
    "just": ("justfile", "Justfile", ".justfile"),
    "task": ("Taskfile.yml", "Taskfile.yaml"),
    "rake": ("Rakefile",),
    "tox": ("tox.ini", "pyproject.toml"),
    "nox": ("noxfile.py",),
    "invoke": ("tasks.py",),
    "gulp": ("gulpfile.js", "gulpfile.mjs"),
    "grunt": ("Gruntfile.js",),
    "ant": ("build.xml",),
    "ninja-build": ("build.ninja",),
}
"""What runs the tasks written in a file."""
_BUILD_TOOLS = {"gradle", "gradlew", "mvn", "mvnw", "sbt"}
_LOUD_TASK = re.compile(
    r"release|publish|deploy|upload|push|tag|version|scm|site|git|run\b|exec|\$|\0", re.IGNORECASE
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

_PUSHES = re.compile(
    r"""\bgit\b['"]?.{0,80}?\bpush\b|\bgh['"]?[\s,'"]+(?:api|pr|release|issue|repo|workflow|run)\b|gh-pages|gh-deploy
    |ghp-import|\bmike\b|semantic-release|release-it|standard-version|changeset|goreleaser|\blerna\b|bump2?version
    |\bbumpp\b|bump-my-version|\bcz\s+bump|commitizen|cargo[\s'",-]+(?:release|smart-release|workspaces)
    |release:(?:prepare|perform)|octokit|simple-git|isomorphic-git|nodegit|gitpython|\bgit\.Repo\b|dulwich|pygit2
    |\bjgit\b|api\.github\.com|angular-cli-ghpages|git-auto|\bnp\b|\bauto\s+shipit|backport|\.sh\b""",
    re.IGNORECASE | re.DOTALL | re.VERBOSE,
)
"""In a file of another language: it may push, or call something that does."""


GIT_PUSH = re.compile(r"""\bgit\b['"]?.{0,60}?\bpush\b""", re.DOTALL)


def may_push(text: str) -> bool:
    return _PUSHES.search(text) is not None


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
    exprs = list(find_expressions(text))
    if shell is not None and shell.strip() and not re.match(r"(?:/\S*/)?(?:ba|da|z)?sh\b", shell.strip()):
        # Another language: understood only if it doesn't get the token, and its text shows no push.
        if not token and GIT_PUSH.search(text):
            if state.git:
                needs.add("contents:write", line, "git push")
        elif token or _PUSHES.search(text):
            verb = "does with the token" if token else "pushes"
            needs.unknown.append((line, f"what the {shell.split()[0]} script {verb} isn't known"))
        for file in dict.fromkeys(_FILE.findall(text)):
            _run_file(file.replace("\\", "/"), file, scope, line)
        return
    try:
        commands, functions = read_shell(text, exprs)
    except (Unclear, RecursionError):
        needs.unknown.append((line, "the script's quotes don't add up"))
        return
    folders = [
        c.rest()[0]
        for c in commands
        if c.name in ("cd", "pushd") and c.rest() and not c.rest()[0].startswith("-")
    ]
    if folders:
        scope = replace(scope, folders=(*scope.folders, *_within(scope.folders, folders)))
    reader = _Reader(scope, line, token, functions, scope.has_token(text))
    reader.others = commands
    grouped = any(c.name in ("}", "done", "fi", "esac") and _writes(c) for c in commands)
    for command in commands:
        if command.array:
            reader.pushes_in(" ".join(command.args()), "the list of a command")
        elif not command.pattern:
            reader.command(command, grouped)
        for inner in re.findall(r"`([^`]*)`", " ".join(command.args())):
            read_script(inner, replace(scope, depth=scope.depth + 1), line)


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
    if provenance:
        scope.needs.add("id-token:write", line, "a script that signs in with OIDC")


def _within(folders: Iterable[str], inner: Iterable[str]) -> list[str]:
    return [posixpath.normpath(posixpath.join(folder, each)) for each in inner for folder in folders][:16]


def _writes(command: Command) -> list[str]:
    """The files a command writes to."""
    return [f for f in command.files() if not re.match(r"/dev/|\d+$|-$|\$\{?GITHUB_STEP_SUMMARY\b", f)]


_FILE = re.compile(
    r"(?<![\w:/\\.-])(?:\.{1,2}[/\\])?(?:[\w.-]+[/\\])*[\w.-]+\.(?:sh|ps1|py|js|cjs|mjs|ts|bat|cmd|rb|pl)\b"
)
"""A script file in the text of another language."""


def _run_file(path: str, shown: str, scope: Scope, line: int) -> None:
    """A program of the repository runs, without the token but with git's credentials (or able to sign)."""
    text = scope.file(path)
    if text is None:
        why = f"'{shown}' may push with the checkout's token: the file isn't here"
        scope.needs.unknown.append((line, why))
    elif re.match(r"#!.*\b(?:ba|da|z)?sh\b", text) or path.endswith((".sh", ".bash")):
        inner = replace(scope, env=frozenset(), depth=scope.depth + 1)
        read_script(text, inner, line)
    elif GIT_PUSH.search(text):
        if scope.state.git:
            scope.needs.add("contents:write", line, shown)
    elif _PUSHES.search(text):
        scope.needs.unknown.append((line, f"'{shown}' may push with the checkout's token"))


class _Reader:
    def __init__(self, scope: Scope, line: int, token: bool, functions: set[str], pasted: bool) -> None:
        self.scope, self.line, self.token, self.functions = scope, line, token, functions
        self.pasted = pasted
        """The token is written into the script, so any expression may be it."""
        self.others: list[Command] = []

    def unknown(self, why: str) -> None:
        self.scope.needs.unknown.append((self.line, why.replace(VALUE, "...")))

    def add(self, wanted: str, what: str) -> None:
        self.scope.needs.add(wanted, self.line, what.replace(VALUE, "..."))

    def carries(self, words: Iterable[str]) -> bool:
        """Is the token written in one of the words?"""
        text = " ".join(words)
        names = {n.upper() for n in re.findall(r"\$\{?(\w+)", text)}
        return (
            (self.pasted and VALUE in text)
            or bool(names & self.scope.env)
            or ("*" in self.scope.env and "$" in text)
        )

    def pushes_in(self, text: str, shown: str) -> None:
        if self.token or _PUSHES.search(text):
            self.unknown(f"what {shown} is used for isn't known")

    def command(self, command: Command, grouped: bool) -> None:
        words = [command.name, *command.rest()]
        if self.token and (_writes(command) or grouped) and self.carries([*words, command.body]):
            self.unknown("a script writes the token to a file")
            return
        tool = _tool(words[0])
        if (tool in _SHELLS or _LANGUAGES.fullmatch(tool)) and tool not in ("bun", "source", "."):
            plain = [w for w in words[1:] if not w.startswith("-")]
            piped = any(other.piped_to is command for other in self.others)
            if command.body and not plain:
                if tool in _SHELLS:
                    read_script(command.body, replace(self.scope, depth=self.scope.depth + 1), self.line)
                else:
                    self.pushes_in(command.body, f"the text '{tool}' runs")
                return
            if (piped or command.stdin) and not plain and (self.token or self.scope.state.git):
                self.unknown(f"what '{tool}' reads and runs isn't known")
                return
        self.words(words)

    def words(self, words: list[str]) -> None:
        name, rest = words[0], words[1:]
        tool = _tool(name)
        shown = " ".join([tool, *rest[:2]])
        if name in _KEYWORDS or name in self.functions:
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
            for i, word in enumerate(rest):
                if word in ("-exec", "-execdir", "-ok", "-okdir"):
                    self.words([w for w in rest[i + 1 :] if w not in ("{}", ";", "+")] or ["$"])
                    break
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
        plain = [w for w in rest if not re.match(r"-|\w+=", w)]
        if tool in _SHELLS or _LANGUAGES.fullmatch(tool):
            self.interpreter(tool, rest, plain, shown)
        elif tool in _BUILD_TOOLS:
            if any(_LOUD_TASK.search(w) for w in plain):
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif "/" in name:
            _run_file(name, shown, self.scope, self.line)
            if any(_PUSHES.search(w) for w in rest):
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif tool in _TASKS:
            texts = [t for file in _TASKS[tool] if (t := self.scope.file(file)) is not None]
            elsewhere = {"-C", "-f", "--file", "--directory"} & set(rest)
            if not texts or elsewhere or any(_PUSHES.search(t) for t in texts):
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif rest and set(rest) <= {"--version", "-v", "-V", "--help"}:
            return
        elif tool in _SAFE_VERBS:
            if not plain or plain[0] not in _SAFE_VERBS[tool]:
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif tool not in _NEVER_PUSH:
            self.unknown(f"'{shown}' may push with the checkout's token")

    def interpreter(self, tool: str, rest: list[str], plain: list[str], shown: str) -> None:
        inline = next(
            (i for i, w in enumerate(rest) if re.fullmatch(r"-\w*[cep]|--eval|--print|-Command", w)), None
        )
        if inline is not None and tool not in ("source", ".") and "-m" not in rest[:inline]:
            code = rest[inline + 1] if inline + 1 < len(rest) else "$"
            if tool in _SHELLS:
                read_script(code, replace(self.scope, depth=self.scope.depth + 1), self.line)
            else:
                self.pushes_in(code, f"the text '{tool}' runs")
        elif "-m" in rest and tool.startswith(("python", "py")):
            at = rest.index("-m")
            module = rest[at + 1 : at + 2]
            if module in (
                ["build"],
                ["venv"],
                ["pip"],
                ["unittest"],
                ["compileall"],
                ["json.tool"],
                ["ensurepip"],
            ):
                return
            self.words([*(module or ["$"]), *rest[at + 2 :]])
        elif tool == "deno":
            if not plain or plain[0] not in _SAFE_VERBS["deno"]:
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif not plain:
            if rest and not set(rest) <= {"--version", "-v", "-V", "--help", "--test"}:
                self.unknown(f"'{shown}' may push with the checkout's token")
        elif tool == "ruby" and "-S" in rest:
            self.unknown(f"'{shown}' may push with the checkout's token")
        else:
            _run_file(plain[0], shown, self.scope, self.line)

    # --- npm ---

    def npm(self, tool: str, rest: list[str], shown: str) -> None:
        plain = [w for w in rest if not w.startswith("-")]
        verb = plain[0] if plain else ""
        if "publish" in plain:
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
        elif any(w in _NPM_ELSEWHERE or re.match(r"--(?:filter|prefix|cwd|workspace)", w) for w in rest):
            self.unknown(f"'{shown}' may push with the checkout's token")
        elif tool == "bun" and verb in ("test", "build"):
            return
        else:
            name = (plain[1:] or [""])[0] if verb in ("run", "run-script") else verb
            name = {"t": "test", "tst": "test"}.get(name, name)
            if not self.scripts((f"pre{name}", name, f"post{name}"), shown, missing=True) and verb == name:
                self.words([name, *rest[rest.index(verb) + 1 :]])  # yarn tsc: a tool of the project

    def scripts(self, names: tuple[str, ...], shown: str, missing: bool) -> bool:
        """Reads scripts of ``package.json``; whether the one in the middle is there."""
        text = self.scope.file("package.json")
        try:
            known = json.loads(text)["scripts"] if text is not None else {}
        except (ValueError, KeyError, TypeError):
            known = {}
        if not isinstance(known, dict):
            known = {}
        if text is None and missing:
            self.unknown(f"what '{shown}' runs isn't known: package.json isn't here")
            return True
        for name in names:
            if isinstance(known.get(name), str):
                read_script(
                    known[name], replace(self.scope, env=frozenset(), depth=self.scope.depth + 1), self.line
                )
        if missing and names[1] not in known and shown.split()[1:2] in (["run"], ["run-script"], ["test"]):
            self.unknown(f"what '{shown}' runs isn't known")
            return True
        return names[1] in known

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
            "run" in rest and re.search(r"(?:^| )(?:-v|--volume|--mount)\b", text)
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
                read_script(" ".join(inner), replace(self.scope, depth=self.scope.depth + 1), self.line)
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
        if "statusCheckRollup" in text:
            known += " checks:read statuses:read"
        if "--discussion-category" in text:
            known += " discussions:write"
        self.add(known, f"gh {command}")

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
