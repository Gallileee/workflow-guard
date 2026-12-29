"""Can a value in a bash script still run as code once it sits in a variable? For ``--fix``.

``"$X"`` keeps a value in one piece, but the script may run that piece later: ``eval "$X"``, or
``N="$X"`` and then ``$((N + 1))``, which runs the command in ``a[$(command)]``. A value can get there by
many ways: copies, ``read``, a function's arguments, a file that is read back, ``BASH_REMATCH``. They
aren't followed. Instead there are two kinds of use:

- **an argument that is used up**: ``curl -d "$X"``, ``echo "$X" | tr a b``. Only the commands that get it
  matter;
- **everything else keeps the value** (a variable, a file, a function, a loop). Then nothing in the whole
  script may run text that isn't written there word for word.

What a program or a script file does with an argument isn't visible and isn't judged.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

VALUE = "\0"
"""An expression, in the text of a word."""

ASSIGNS = re.compile(r"([A-Za-z_]\w*)(?:\[[^]]*\])?\+?=")
_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time"}
_CLOSERS = {"}", "done", "fi", "esac"}
_WRAPPERS = {"sudo", "env", "command", "exec", "nohup", "builtin", "nice"}

# --- what runs text ---

_RUN_ARGUMENTS = {
    *("eval", "ssh", "sshpass", "su", "runuser", "xargs", "parallel", "chroot", "nsenter"),
    *("sed", "gsed", "awk", "gawk", "mawk", "nawk"),
    *(
        "psql",
        "mysql",
        "mariadb",
        "sqlite3",
        "mongosh",
        "mongo",
        "concurrently",
        "hyperfine",
        "clickhouse",
        "ansible",
        "entr",
    ),
    *("nodemon", "run-command", "send-command"),
}
"""Their arguments are programs, wherever they stand (``docker exec db psql ...``)."""
_RUN_ARGUMENTS_AS_COMMAND = {
    *("source", ".", "trap", "watch", "let", "expect", "osascript", "crontab", "at", "batch", "adb"),
    *(
        "make",
        "gmake",
        "tmux",
        "screen",
        "script",
        "heroku",
        "vagrant",
        "gdb",
        "ed",
        "ex",
        "vi",
        "vim",
        "nvim",
    ),
    *("m4", "dc", "gnuplot"),
}
"""The same, for names that are ordinary words elsewhere (``docker build .``)."""
_SHELLS = re.compile(r"(?:ba|z|da|k|a|fi)?sh|busybox")
_INTERPRETERS = re.compile(
    r"pwsh|powershell|cmd|python[\d.]*|ipython|node|nodejs|deno|bun|tsx|ts-node|perl|ruby|php|lua|Rscript|R"
    r"|julia|elixir|erl|ghci|runghc|groovy|scala|kotlinc?|swift|irb|tclsh|osascript|sqlcmd|clickhouse-client"
)
_CODE_FLAG = re.compile(r"-[A-Za-z]*[ceErpC]|/[cC]")
_CODE_OPTION = re.compile(
    r"(?:--(?:eval|print|command|commands|execute|exec|run|call|init-command|rsh)|-(?:eval|[Cc]ommand|EncodedCommand))"
    r"(?:=.*)?",
    re.DOTALL,
)
_RUNS_FOR_NPM = {"npm", "npx", "pnpm", "yarn", "flock", "nix-shell", "nix", "fly", "flyctl"}
_GIT_RUNS = {"foreach", "filter-branch", "bisect", "difftool", "mergetool"}
_GIT_SETTING = re.compile(
    r"alias\.|core\.|include|.*(?:cmd|command|tool|program|helper|driver)\b", re.IGNORECASE
)
_FILTERS = {"jq", "yq", "gojq", "xq", "dasel"}
_NUMBER_TESTS = {"-eq", "-ne", "-lt", "-le", "-gt", "-ge"}
_TAKES_NAMES = {"unset", "read", "declare", "typeset", "local", "export", "readonly", "mapfile", "readarray"}
_KEEPS = {"for", "select", "read", "mapfile", "readarray", "set", "getopts"}
_DUMPS_ENV = re.compile(
    r"(?:^|[\s;|&(])(?:env|set|export -p|declare -p|typeset -p|declare -x)\s*(?:$|[|>;&)])"
    r"|\bprintenv\b|\benvsubst\b|\bcompgen\b|\benviron\b|\bENVIRON\b|\bgetenv\b|process\.env|\bENV\[|/proc/|\$_\b|\$\{_\}",
    re.MULTILINE,
)
"""What shows a script its environment, in which the new variable is."""
_READ_BY_PROGRAMS = {
    *("PS4", "PROMPT_COMMAND", "BASH_ENV", "ENV", "IFS", "PATH", "SHELL", "EDITOR", "VISUAL", "PAGER"),
    *("LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "NODE_OPTIONS", "NODE_PATH", "PYTHONPATH"),
    *("PYTHONSTARTUP", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB", "JAVA_TOOL_OPTIONS", "MAKEFLAGS"),
    *("GIT_SSH_COMMAND", "GIT_SSH", "GIT_EDITOR", "GIT_PAGER", "GIT_EXTERNAL_DIFF"),
}

# --- files that hold data ---

_ACTED_ON = re.compile(
    r"(?:.*/)?(?:package\.json|composer\.json|(?:docker-)?compose[\w.-]*\.ya?ml|action\.ya?ml|playbook[\w.-]*\.ya?ml"
    r"|\.pre-commit-config\.yaml|\.gitlab-ci\.yml|\.git/config)|(?:.*/)?\.github/.*|.*/cron.*",
    re.DOTALL,
)
"""Data by its name, but with commands in it."""

_DATA_FILE = re.compile(
    r"/dev/(?:null|stdout|stderr|tty)|\d+|-"
    r"|\$\{?GITHUB_(?:OUTPUT|ENV|PATH|STATE|STEP_SUMMARY)\}?"
    r"|.*\.(?:txt|text|log|md|markdown|rst|json|jsonl|json5|ya?ml|toml|xml|plist|csv|tsv|html?|properties|cfg"
    r"|tfvars|env|npmrc|yarnrc|netrc|pypirc|lock|sum|sha\d*|md5|asc|sig|gpg|pgp|key|pem|crt|cer|csr|der|p8|p12"
    r"|pfx|jks|keystore|b64|base64|bin|zip|tgz|gz|diff|patch|mobileprovision|pub)"
    r"|(?:.*/)?(?:\.env[\w.-]*|\.git-credentials|\.?kube/config|kubeconfig|credentials|known_hosts|id_\w+"
    r"|VERSION|version|CHANGELOG|\.nojekyll|CNAME)",
    re.DOTALL,
)


@dataclass
class Word:
    text: str = ""
    """Without quotes; ``VALUE`` for an expression, ``$NAME`` and ``${...}`` as written."""
    redirect: str = ""
    """``>`` or ``<`` for the name of a file, ``<<<`` for text."""


@dataclass
class Command:
    parent: Command | None = None
    """The command this one is inside of (``$(...)``, ``<(...)``, ``(...)``)."""
    array: bool = False
    """The elements of ``name=(...)``, which aren't a command."""
    words: list[Word] = field(default_factory=list)
    stdin: bool = False
    """Reads a heredoc, ``<<<`` or a file."""
    heredoc: str = ""
    body: str = ""
    """What a heredoc says, also one in which nothing is replaced."""
    piped_to: Command | None = None
    pattern: bool = False
    """The ``a|b)`` of a ``case``, which isn't a command either."""

    def first(self) -> int:
        """The index in ``words`` of the command's name (or past the end)."""
        wrapped = False
        for i, word in enumerate(self.words):
            if word.redirect or word.text in _KEYWORDS or ASSIGNS.match(word.text):
                continue
            if word.text in _WRAPPERS:
                wrapped = True
            elif not (wrapped and word.text.startswith("-")):
                return i
        return len(self.words)

    @property
    def name(self) -> str:
        first = self.first()
        return self.words[first].text if first < len(self.words) else ""

    def args(self) -> list[str]:
        return [w.text for w in self.words if not w.redirect]

    def rest(self) -> list[str]:
        """What follows its name."""
        return [w.text for w in self.words[self.first() + 1 :] if not w.redirect]

    def pipeline(self) -> Iterator[Command]:
        """This command and what reads its output."""
        command: Command | None = self
        while command is not None:
            yield command
            command = command.piped_to

    def runs(self, piped: bool) -> str:
        """The name of what runs the command's arguments, or what it reads, as code; or ""."""
        name, words = self.name, self.args()
        if name.startswith("$"):  # a command kept in a variable, or put together
            return "$(...)" if name.startswith("$(") else name.replace(VALUE, "...")
        if name in _RUN_ARGUMENTS_AS_COMMAND:
            return name
        for i, word in enumerate(words):
            tool, rest = posixpath.basename(word).removesuffix(".exe"), words[i + 1 :]
            if tool in _RUN_ARGUMENTS:
                return tool
            shell = _SHELLS.fullmatch(tool)
            if shell or _INTERPRETERS.fullmatch(tool):
                if any(re.fullmatch(r"-\w*c\w*", a) if shell else _CODE_FLAG.fullmatch(a) for a in rest):
                    return tool
                if (self.stdin or piped) and (not rest or rest[0].startswith("-")):
                    return tool
                if rest and rest[0].startswith(("<(", "/dev/")):
                    return tool
            if tool == "git":
                if _GIT_RUNS & set(rest) or ("rebase" in rest and "-x" in rest):
                    return tool
                if {"-c", "config"} & set(rest) and any(_GIT_SETTING.match(a) for a in rest):
                    return tool
            if "-c" in rest and (tool in _RUNS_FOR_NPM or word.startswith("$")):
                return tool.replace(VALUE, "...")
            if tool in ("docker", "podman", "buildah") and "build" in rest and "-" in rest:
                return tool  # a Dockerfile
        return self._name(name) if any(_CODE_OPTION.fullmatch(a) for a in words) else ""

    @staticmethod
    def _name(text: str) -> str:
        return posixpath.basename(text) or "the command"

    def files(self) -> list[str]:
        """The files it writes."""
        found = [w.text for w in self.words if w.redirect == ">"]
        args = self.args()
        for i, word in enumerate(args):
            tool, rest = posixpath.basename(word), args[i + 1 :]
            if tool in ("tee", "sponge"):
                found += [a for a in rest if not a.startswith("-")]
            elif tool == "dd":
                found += [a[3:] for a in rest if a.startswith("of=")]
            elif tool == "sort" and "-o" in rest[:-1]:
                found.append(rest[rest.index("-o") + 1])
            elif tool in ("cp", "install", "mv") and {"/dev/stdin", "-"} & set(rest):
                found.append(rest[-1])
        return found

    def varies(self) -> bool:
        """Is it given text that isn't written in the script word for word?"""
        text = "\n".join([*(w.text for w in self.words if w.redirect != ">"), self.heredoc])
        return (
            re.search(r"[$`\0]|<\(", text) is not None or _DUMPS_ENV.search(" ".join(self.args())) is not None
        )


def _is_data(file: str) -> bool:
    file = file.replace(VALUE, "x")
    return _DATA_FILE.fullmatch(file) is not None and not _ACTED_ON.fullmatch(file)


def _is_stream(file: str) -> bool:
    return re.match(r"/dev/|\d+$|-$|\$\{?GITHUB_STEP_SUMMARY\b", file) is not None


class Flow:
    def __init__(self, text: str, commands: list[Command], functions: set[str], sums: list[str]) -> None:
        """``sums``: the text of ``$((...))`` and the like."""
        self.text, self.commands, self.functions, self.sums = text, commands, functions, sums
        self._loose: str | None = None

    def refusal(self, command: Command, word: Word | None) -> str:
        """Why a value that ``command`` gets in ``word`` (None: in its heredoc) may run, or ""."""
        keeps = _DUMPS_ENV.search(self.text) is not None
        for group in self.commands:
            redirects_all = not group.name and "exec" in group.args()
            if (group.name in _CLOSERS or redirects_all) and group is not command:
                # { ...; } | bash: any command in there may write what bash reads
                reason, kept = self._handed_on(group)
                if reason:
                    return reason
                keeps |= kept
        around: Command | None = command
        while around is not None:
            reason, kept = self._given(around, word if around is command else None)
            if reason:
                return reason
            keeps |= kept
            around = around.parent
        return self._anywhere() if keeps else ""

    def _handed_on(self, command: Command) -> tuple[str, bool]:
        """Why what the command gets or prints runs, and whether it is kept."""
        kept = False
        for i, reader in enumerate(command.pipeline()):
            if name := reader.runs(piped=i > 0):
                return f"'{name}' runs it as code", True
            for file in reader.files():
                if not _is_data(file):
                    return f"it is written to {file.replace(VALUE, '...')}, which may be a script", True
                kept |= not _is_stream(file)
            if i and (
                not reader.name or reader.name in _KEEPS | self.functions or reader.words[0].text in _KEYWORDS
            ):
                kept = True
        return "", kept

    def _given(self, command: Command, word: Word | None) -> tuple[str, bool]:
        reason, kept = self._handed_on(command)
        if reason:
            return reason, True
        name, args = command.name, command.args()
        if name == "[[" and _NUMBER_TESTS & set(args):
            return "it is part of a calculation", True
        if name in ("[[", "[", "test") and {"-v", "-R"} & set(args):
            return "it is used as the name of a variable", True
        if word is not None and not word.redirect:
            if (
                name in _TAKES_NAMES
                and not ASSIGNS.match(word.text)
                or (name == "printf" and command.rest()[:1] == ["-v"] and command.rest()[1:2] == [word.text])
            ):
                return "it is used as the name of a variable", True
            if re.match(r"\w+\[[^]]*\0", word.text):
                return "it is part of a calculation", True
            if filtered := self._filter(command, word):
                return filtered, True
        assigned = [
            m[1]
            for w in command.words
            if (m := ASSIGNS.match(w.text)) and not w.redirect and (word is None or w is word)
        ]
        for variable in assigned:
            if variable in _READ_BY_PROGRAMS:
                return f"it is kept in ${variable}, which programs act on", True
        kept |= bool(assigned) or not name or name in _KEEPS | _CLOSERS | _TAKES_NAMES | self.functions
        return "", kept or (name == "printf" and "-v" in args) or "=~" in args

    @staticmethod
    def _filter(command: Command, word: Word) -> str:
        """Is it in a program for jq or the like?"""
        at = next(i for i, w in enumerate(command.words) if w is word)
        before = [w.text for w in command.words[max(at - 2, 0) : at]]
        if command.name == "gh":
            in_filter = {"--jq", "-q", "--template"} & set(before[-1:]) or re.match(
                r"--(jq|template)=", word.text
            )
            return "'gh' runs it as a filter" if in_filter else ""
        tool = next((t for w in command.words[:at] if (t := posixpath.basename(w.text)) in _FILTERS), "")
        return f"'{tool}' runs it as a filter" if tool and not {"--arg", "--argjson"} & set(before) else ""

    # --- the whole script ---

    def _anywhere(self) -> str:
        """Why a value that is kept may run."""
        if self._loose is None:
            self._loose = self._find_loose()
        return self._loose

    def _find_loose(self) -> str:
        if self._calculates():
            return "it may become part of a calculation"
        writes = moves = False
        for command in self.commands:
            fixed, name, args = True, command.name, command.args()
            for i, reader in enumerate(command.pipeline()):
                if i == 0:
                    # Another command's output isn't fixed text, unless that is all it gets and prints.
                    fixed = not reader.varies() and (
                        name in ("echo", "printf", "curl", "wget") or not reader.piped_to
                    )
                    fixed &= not {"-f", "--file"} & set(args) or name in ("curl", "wget")
                else:
                    fixed &= not reader.varies()
                if not fixed and (runs := reader.runs(piped=i > 0)):
                    return f"it may reach '{runs}', which runs text as code"
                for file in reader.files():
                    if not fixed and not _is_data(file):
                        return "it may be written to a script"
                    writes |= not fixed and not _is_stream(file)
            if name in ("mv", "cp", "ln", "install", "rename", "rsync"):
                files = [a for a in command.rest() if not a.startswith("-")]
                into_folder = files[-1:] and re.search(r"(?:^|/)\.?$", files[-1])
                moves |= not all(_is_data(f) for f in (files[:-1] if into_folder else files[-1:]))
            if "exec" in args and not name and not all(_is_data(f) for f in command.files()):
                return "it may be written to a script"
        if writes and (moves or self._runs_files()):
            return "it may be written to a file that the script runs"
        return ""

    def _calculates(self) -> bool:
        """May the script calculate with, or name a variable by, a text it doesn't know?"""
        for text in self.sums:
            if self._unknown(text):
                return True
        for body in re.findall(r"\$\{([^}]*)\}?", self.text):
            if "[" in body and "]" not in body:
                return True  # ${A[${N}]}
            if body.startswith("{") or re.fullmatch(r"#?\w+", body):
                continue
            if body.startswith("!") or body.endswith("@P"):
                return True
            index = re.match(r"#?\w+\[([^]]*)\]", body)
            if index and index[1] not in ("@", "*") and self._unknown(index[1]):
                return True
            part = re.match(r"(?:\w+(?:\[[^]]*\])?|[@*]):(?![-=+?])(.*)", body, re.DOTALL)
            if part and self._unknown(part[1]):
                return True
        for command in self.commands:
            name, args = command.name, command.args()
            if name == "let":
                return True
            if name == "[[" and _NUMBER_TESTS & set(args):
                numbers = [
                    a for i, a in enumerate(args) if _NUMBER_TESTS & {*args[i - 1 : i], *args[i + 1 : i + 2]}
                ]
                if any(self._unknown(n) for n in numbers):
                    return True
            if name in ("[[", "[", "test") and "-v" in args and command.varies():
                return True
            if any((m := re.match(r"\w+\[([^]]*)\]\+?=", a)) and self._unknown(m[1]) for a in args):
                return True
            if name in _TAKES_NAMES or (name == "printf" and "-v" in args):
                names = command.rest()[:2] if name == "printf" else command.rest()
                if any(
                    re.search(r"[$`\0]", a.split("=", 1)[0]) or re.fullmatch(r"-\w*[in]\w*", a) for a in names
                ):
                    return name != "read" or any("$" in a for a in names)
        return False

    def _unknown(self, text: str) -> bool:
        """Is there anything but numbers, and variables that only ever hold numbers?"""
        text = re.sub(r"\$[#?$!]|\$\{#\w+(?:\[[@*]\])?\}|\b0[xX][0-9a-fA-F]+", "0", text)
        if re.search(r"\$[\d@*]|\$\(|`|\0|\$\{\d", text):
            return True
        return any(not self._is_number(name) for name in set(re.findall(r"[A-Za-z_]\w*", text)))

    def _is_number(self, name: str) -> bool:
        if name in (
            "RANDOM",
            "SECONDS",
            "LINENO",
            "GITHUB_RUN_NUMBER",
            "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT",
        ):
            return True
        given = False
        for command in self.commands:
            if (command.name in _KEEPS or command.name == "printf") and name in command.args():
                return False
            for word in command.words:
                match = ASSIGNS.match(word.text)
                if match and match[1] == name:
                    given = True
                    if not re.fullmatch(r"-?\d+", word.text[match.end() :]):
                        return False
        return given

    def _runs_files(self) -> bool:
        """Does the script run a file that isn't plainly one of the repository's scripts?"""
        for command in self.commands:
            name, args = command.name, command.args()
            if name in (".", "source", "eval", "crontab", "at", "batch", "parallel", "ansible-playbook") or (
                name == "chmod" and any("x" in a or "7" in a for a in command.rest()[:1])
            ):
                return True
            for i, word in enumerate(args[:-1]):
                tool = posixpath.basename(word)
                if _SHELLS.fullmatch(tool) or _INTERPRETERS.fullmatch(tool):
                    file = next((a for a in args[i + 1 :] if not a.startswith("-")), "")
                    if file and not re.search(r"\.(?:sh|bash|py|[cm]?[jt]s|rb|pl|php|lua|ps1|r|R)$", file):
                        return True
            if command.stdin and any(w.redirect == "<" for w in command.words) and command.runs(piped=False):
                return True
        return False
