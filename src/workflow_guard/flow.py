"""Can a value in a bash script still run as code once it sits in a variable? For ``--fix``.

``"$X"`` keeps a value in one piece, but the script may run that piece later: ``eval "$X"``, or
``N="$X"`` and then ``$((N + 1))``, which runs the command in ``a[$(command)]``. ``Flow`` follows a value
from the command it is given to: into variables and their copies, through pipes, out of ``$(...)``
and into files. No list of what runs its text can be complete, so two rules make up for it:

- where the value can't be followed (a function's arguments, ``read``, a loop, ``set --``), it may
  turn up anywhere: then nothing in the script may run text that isn't written there word for word;
- a file it is written to must have a name that says data.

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
    *("psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo"),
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
    r"--?(?:eval|print|command|commands|execute|exec|run|call|init-command|rsh|Command|EncodedCommand)(?:=.*)?",
    re.DOTALL,
)
_RUNS_FOR_NPM = {"npm", "npx", "pnpm", "yarn", "flock", "nix-shell", "nix", "fly", "flyctl"}
_GIT_RUNS = {"foreach", "filter-branch", "bisect", "difftool", "mergetool"}
_FILTERS = {"jq", "yq", "gojq", "xq", "dasel"}
_NUMBER_TESTS = {"-eq", "-ne", "-lt", "-le", "-gt", "-ge"}
_TAKES_NAMES = {"unset", "read", "declare", "typeset", "local", "export", "readonly", "mapfile", "readarray"}
_LOSES_TRACK = {"for", "select", "read", "mapfile", "readarray", "set", "getopts"}
_READ_BY_PROGRAMS = {
    *("PS4", "PROMPT_COMMAND", "BASH_ENV", "ENV", "IFS", "PATH", "SHELL", "EDITOR", "VISUAL", "PAGER"),
    *("LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "NODE_OPTIONS", "NODE_PATH", "PYTHONPATH"),
    *("PYTHONSTARTUP", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB", "JAVA_TOOL_OPTIONS", "MAKEFLAGS"),
    *("GIT_SSH_COMMAND", "GIT_SSH", "GIT_EDITOR", "GIT_PAGER", "GIT_EXTERNAL_DIFF"),
}

# --- files that hold data ---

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
    piped_to: Command | None = None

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

    def text(self) -> str:
        """Everything it is given that isn't fixed text shows in here."""
        return "\n".join([w.text for w in self.words] + [self.heredoc])

    def pipeline(self) -> Iterator[Command]:
        """This command and what reads its output."""
        command: Command | None = self
        while command is not None:
            yield command
            command = command.piped_to

    def runs(self, piped: bool) -> str:
        """The name of what runs the command's arguments, or what it reads, as code; or ""."""
        name, words = self.name, self.args()
        if name.startswith("$") and not name.startswith("$("):
            return name.replace(VALUE, "...")  # a command kept in a variable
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
            if tool == "git" and (
                _GIT_RUNS & set(rest)
                or ("rebase" in rest and "-x" in rest)
                or "-c" in rest
                or "config" in rest
            ):
                if "config" not in rest or any(
                    re.match(r"alias\.|core\.|.*\.(cmd|command|tool)", a) for a in rest
                ):
                    return tool
            if tool in _RUNS_FOR_NPM and "-c" in rest:
                return tool
        return self._name(name) if any(_CODE_OPTION.fullmatch(a) for a in words) else ""

    @staticmethod
    def _name(text: str) -> str:
        return posixpath.basename(text) or "the command"

    def files(self) -> list[str]:
        """The files it writes."""
        found = [w.text for w in self.words if w.redirect == ">"]
        if posixpath.basename(self.name) in ("tee", "sponge"):
            found += [a for a in self.args()[1:] if not a.startswith("-") and a != self.name]
        return found


class Flow:
    def __init__(self, text: str, commands: list[Command], functions: set[str], sums: list[str]) -> None:
        """``sums``: the text of ``$((...))`` and the like."""
        self.text, self.commands, self.functions, self.sums = text, commands, functions, sums
        self.integers: set[str] = set()
        """Variables whose values are worked out when they are set (``declare -i``)."""
        for command in commands:
            if command.name == "let":
                self.sums.append(command.text())
            elif command.name in _TAKES_NAMES and any(re.fullmatch(r"-\w*i\w*", a) for a in command.args()):
                self.integers |= {a.split("=")[0].rstrip("+") for a in command.args()[1:]}
        self._loose: str | None = None

    def refusal(self, command: Command, word: Word | None) -> str:
        """Why a value that ``command`` gets in ``word`` (None: in its heredoc) may run, or ""."""
        for group in self.commands:
            if group.name in _CLOSERS and group is not command and (reason := self._handed_on(group)):
                return reason  # { ...; } | bash: any command in there may write what bash reads
        return self._follow(command, word, set())

    def _follow(self, command: Command, word: Word | None, seen: set[str]) -> str:
        around: Command | None = command
        while around is not None:
            if reason := self._given(around, word if around is command else None, seen):
                return reason
            around = around.parent
        return ""

    def _handed_on(self, command: Command) -> str:
        """Why what the command gets or prints may run."""
        for i, reader in enumerate(command.pipeline()):
            if name := reader.runs(piped=i > 0):
                return f"'{name}' runs it as code"
            for file in reader.files():
                shown = file.replace(VALUE, "...")
                if not _DATA_FILE.fullmatch(file.replace(VALUE, "x")):
                    return f"it is written to {shown}, which may be a script"
                if "GITHUB_" not in file and not re.match(r"/dev/|\d+$|-$", file) and self._runs_files():
                    return f"it is written to {shown}, and the script runs files"
        return ""

    def _given(self, command: Command, word: Word | None, seen: set[str]) -> str:
        if reason := self._handed_on(command):
            return reason
        name, args = command.name, command.args()
        if name == "[[" and _NUMBER_TESTS & set(args):
            return "it is part of a calculation"
        if name in ("[[", "[", "test") and {"-v", "-R"} & set(args):
            return "it is used as the name of a variable"
        if word is not None and not word.redirect:
            if name in _TAKES_NAMES and not ASSIGNS.match(word.text):
                return "it is used as the name of a variable"
            if re.match(r"\w+\[[^]]*[\0$]", word.text):
                return "it is part of a calculation"
            if _FILTERS & {posixpath.basename(a) for a in args} or name == "gh":
                at = next(i for i, w in enumerate(command.words) if w is word)
                before = [w.text for w in command.words[max(at - 2, 0) : at]]
                if name == "gh":
                    if {"--jq", "-q", "--template"} & set(before[-1:]) or re.match(
                        r"--(jq|template)=", word.text
                    ):
                        return "'gh' runs it as a filter"
                elif not any(b in ("--arg", "--argjson") for b in before):
                    return "'jq' runs it as a filter" if "jq" in args else "it is part of a filter"
        if (
            name in self.functions
            or name in _LOSES_TRACK
            or name in _CLOSERS
            or (name == "printf" and "-v" in args)
            or any(
                not r.name or r.name in _LOSES_TRACK | self.functions or r.words[0].text in _KEYWORDS
                for r in list(command.pipeline())[1:]
            )
        ):
            if reason := self._anywhere():
                return reason
        for w in command.words:
            if (match := ASSIGNS.match(w.text)) and not w.redirect and (word is None or w is word):
                if match[1] in self.integers:
                    return "it is part of a calculation"
                if match[1] in _READ_BY_PROGRAMS:
                    return f"it is kept in ${match[1]}, which programs act on"
                if match[1] not in seen:
                    seen.add(match[1])
                    if reason := self._kept(match[1], seen):
                        return reason
        return ""

    def _kept(self, name: str, seen: set[str]) -> str:
        """Why the value of ``$name`` may run."""
        named = re.compile(rf"(?<![\w$]){name}\b|\$\{{?[#!]?{name}\b")
        used = re.compile(rf"\$\{{?[#!]?{name}\b")
        inside = re.compile(rf"\$\{{(?:!{name}\b|[^}}]*[\[:][^}}]*\b{name}\b|{name}@)")
        if any(named.search(s) for s in self.sums):
            return "it is part of a calculation"
        for command in self.commands:
            words = [w for w in command.words if used.search(w.text) or inside.search(w.text)]
            for word in words:
                if inside.search(word.text):
                    return "it is part of a calculation"
                if reason := self._follow(command, word, seen):
                    return reason
            if used.search(command.heredoc) and (reason := self._follow(command, None, seen)):
                return reason
        return ""

    def _anywhere(self) -> str:
        """Why a value that may be in any variable may run."""
        if self._loose is None:
            self._loose = self._find_loose()
        return self._loose

    def _find_loose(self) -> str:
        if (
            self.integers
            or any(re.search(r"[A-Za-z_$]", s) for s in self.sums)
            or re.search(r"\$\{\w+(?:@P|\[[^]}]*\$)", self.text)
        ):
            return "it may become part of a calculation"
        for command in self.commands:
            given = ""
            for i, reader in enumerate(command.pipeline()):
                given += reader.text()
                varies = re.search(r"[$`\0]|<\(", given) is not None
                if varies and (name := reader.runs(piped=i > 0)):
                    return f"it may reach '{name}', which runs text as code"
                if varies and not all(_DATA_FILE.fullmatch(f.replace(VALUE, "x")) for f in reader.files()):
                    return "it may be written to a script"
            if command.name == "[[" and _NUMBER_TESTS & set(command.args()):
                return "it may become part of a calculation"
        return ""

    def _runs_files(self) -> bool:
        """Does the script run a file that isn't plainly one of the repository's scripts?"""
        for command in self.commands:
            name, args = command.name, command.args()
            if name in (".", "source", "eval") or (
                name == "chmod" and any("x" in a or "7" in a for a in args[1:2])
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
