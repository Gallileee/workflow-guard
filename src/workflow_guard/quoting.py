"""Where a ``${{ }}`` stands in a script, and how to read a variable there instead (``--fix``).

GitHub pastes the value of an expression into the script text, so the quotes around it decide
what ``--fix`` has to write::

    echo ${{ x }}            echo "$X"
    echo "v${{ x }}a"        echo "v${X}a"
    echo '{"a": "${{ x }}"}' echo '{"a": "'"$X"'"}'
    f('a ${{ x }}')          f(`a ${process.env.X}`)        in a github-script

``in_shell`` and ``in_javascript`` give a ``Place`` for each expression: the edits, or the reason why
a variable wouldn't do. There are two kinds of reasons. The script would mean something else (a list
of words, a pattern, a quoted heredoc). Or the value would still run as code: in ``eval``, ``ssh``,
``bash -c``, a ``sed`` program, a script written to a file. Such a finding has to stay.

This reads scripts, it doesn't check them. Whatever doesn't add up raises ``Unclear``.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from .expressions import Expression

Edit = tuple[int, int, str]
"""Replace ``script[start:end]`` with the text."""


class Unclear(Exception):
    """The script's quotes or brackets don't add up."""


@dataclass
class Place:
    start: int = 0
    end: int = 0
    before: str = ""
    after: str = ""
    """``script[start:end]`` becomes ``before + NAME + after``."""
    also: tuple[Edit, ...] = ()
    """Edits next to it: other quotes around the text it is in."""
    reason: str = ""
    """Why a variable can't replace it ("" if it can)."""
    alone: bool = False
    """An argument of its own without quotes: the pasted text may have been several arguments."""

    def refusal(self, several: bool) -> str:
        """Why it has to stay, or "". ``several``: the value may be meant as several arguments."""
        if self.reason:
            return self.reason
        return "without quotes it may be several arguments" if several and self.alone else ""

    def edits(self, name: str) -> tuple[Edit, ...]:
        return ((self.start, self.end, f"{self.before}{name}{self.after}"), *self.also)


# --- shell --------------------------------------------------------------------------------------

_VALUE = "\0"  # an expression, in the text of a word
_NAME_GOES_ON = re.compile(r"[A-Za-z0-9_\[]")  # after $NAME these would belong to the name
_ASSIGNS = re.compile(r"([A-Za-z_]\w*)(?:\[[^]]*\])?\+?=")
_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time"}
_WRAPPERS = {"sudo", "env", "command", "exec", "nohup", "builtin", "nice"}
_RUNS_TEXT = {
    *("eval", "ssh", "sshpass", "su", "trap", "watch", "parallel", "xargs", "expect", "osascript"),
    *("sed", "gsed", "awk", "gawk", "mawk", "nawk"),
}
"""Commands whose arguments are programs, in the shell's language or their own."""
_INTERPRETERS = re.compile(
    r"(?:ba|z|da|k|a|fi)?sh|pwsh|powershell|cmd|python[\d.]*|node|deno|bun|perl|ruby|php|lua|Rscript"
    r"|psql|mysql|mariadb|sqlite3"
)
_CODE_FLAG = re.compile(
    r"-[A-Za-z]*[ceErpC]|--?(?:eval|print|command|execute|Command|EncodedCommand)(?:=.*)?|/[cC]", re.DOTALL
)
_CODE_FILE = re.compile(
    r"\.(?:(?:ba|z)?sh|py|[cm]?[jt]s|rb|pl|php|lua|ps1|bat|cmd|groovy|mk|(?:bash|z)rc|(?:bash_)?profile)$"
    r"|(?:^|/)(?:Dockerfile|Makefile|Jenkinsfile)[^/]*$"
)
_ONE_WORD = {"echo", "printf", "[", "[[", "test", "cd", "case", "export", "local", "readonly", "declare"}
"""Commands for which one argument is the same as its words, or that take only one there."""


@dataclass
class _Word:
    text: str = ""
    redirect: str = ""
    """``>`` or ``<`` for the name of a file."""


@dataclass
class _Command:
    parent: _Command | None = None
    """The command this one is inside of (``$(...)``)."""
    array: bool = False
    words: list[_Word] = field(default_factory=list)
    stdin: bool = False
    """Has a heredoc or ``<<<``."""
    piped_to: _Command | None = None

    def first(self) -> int:
        """The index in ``words`` of the command's name (or past the end)."""
        wrapped = False
        for i, word in enumerate(self.words):
            if word.redirect or word.text in _KEYWORDS or _ASSIGNS.match(word.text):
                continue
            if word.text in _WRAPPERS:
                wrapped = True
            elif not (wrapped and word.text.startswith("-")):
                return i
        return len(self.words)

    def runs_code(self, piped: bool = False) -> str:
        """The name of what runs this command's text (or what it reads) as code, or ""."""
        words = [w.text for w in self.words if not w.redirect]
        for i, word in enumerate(words):
            name = posixpath.basename(word).removesuffix(".exe")
            if name in _RUNS_TEXT:
                return name
            if _INTERPRETERS.fullmatch(name):
                rest = words[i + 1 :]
                if any(_CODE_FLAG.fullmatch(a) for a in rest):
                    return name
                if (self.stdin or piped) and (not rest or rest[0].startswith("-")):
                    return name
        return ""


@dataclass
class _Found:
    place: Place
    command: _Command
    word: _Word | None
    """None in a comment and in a heredoc."""
    quoted: bool


class _Shell:
    def __init__(self, text: str, exprs: Sequence[Expression]) -> None:
        self.text = text
        self.at = {e.start: e for e in exprs}
        self.found: dict[int, _Found] = {}
        self.commands: list[_Command] = []

    # Each method below reads from ``i`` and returns where it stopped.

    def put(self, i: int, command: _Command, word: _Word | None, quoted: bool, place: Place) -> int:
        """The expression at ``i``."""
        before = self.text[i - 1] if i else ""
        if before in ("$", "\\") and not self._escaped(i - 1):
            place.reason = place.reason or f"a '{before}' is in front of it"
        self.found[i] = _Found(place, command, word, quoted)
        if word is not None:
            word.text += _VALUE
        return self.at[i].end

    def _escaped(self, i: int) -> bool:
        n = 0
        while i - n > 0 and self.text[i - n - 1] == "\\":
            n += 1
        return n % 2 == 1

    def refuse(self, i: int, end: int, command: _Command, word: _Word | None, reason: str) -> None:
        for start in self.at:
            if i <= start < end:
                self.put(start, command, word, True, Place(reason=reason))

    def new(self, parent: _Command | None, array: bool = False) -> _Command:
        command = _Command(parent, array)
        self.commands.append(command)
        return command

    def code(self, i: int, close: str, parent: _Command | None, array: bool = False) -> int:
        """Commands up to ``close`` (or the end of the script for "")."""
        text, cases = self.text, 0
        command = self.new(parent, array)
        word: _Word | None = None
        redirect = ""
        heredocs: list[tuple[str, bool, bool, _Command]] = []

        def end_word() -> None:
            nonlocal word, cases
            if word is not None and word.text in ("case", "esac"):
                if command.first() == len(command.words) - 1:
                    cases += 1 if word.text == "case" else -1
            word = None

        def current() -> _Word:
            nonlocal word, redirect
            if word is None:
                word = _Word(redirect=redirect)
                redirect = ""
                command.words.append(word)
            return word

        while i < len(text):
            c = text[i]
            if i in self.at:
                i = self.put(i, command, current(), False, Place(i, self.at[i].end, '"$', '"'))
            elif c == "\\":
                if text.startswith("\\\n", i):
                    i += 2
                elif i + 1 in self.at:
                    i += 1
                else:
                    current().text += text[i + 1 : i + 2]
                    i += 2
            elif c == "'":
                i = self.single(i, command, current())
            elif c == '"':
                i = self.double(i + 1, command, current(), '"')
            elif c == "$":
                i = self.dollar(i, command, current(), False)
            elif c == "`":
                i = self.backquotes(i, command, current())
            elif c == "#" and word is None:
                while i < len(text) and text[i] != "\n":
                    if i in self.at:
                        i = self.put(i, _Command(), None, True, Place(i, self.at[i].end, "$"))
                    else:
                        i += 1
            elif c in " \t\r":
                end_word()
                i += 1
            elif c == "\n":
                end_word()
                i += 1
                for delimiter, strip, raw, owner in heredocs:
                    i = self.heredoc(i, delimiter, strip, raw, owner)
                heredocs.clear()
                command = self.new(parent, array)
            elif c in "<>":
                if word is not None and word.text.isdigit():
                    command.words.pop()  # the 2 of 2>
                    word = None
                end_word()
                if text.startswith("<<<", i):
                    command.stdin = True
                    redirect, i = "<", i + 3
                elif text.startswith("<<", i):
                    command.stdin = True
                    i, delimiter, strip, raw = self.delimiter(i + 2)
                    heredocs.append((delimiter, strip, raw, command))
                elif text.startswith("(", i + 1):
                    current()
                    i = self.code(i + 2, ")", command)
                else:
                    redirect, i = c, i + 1
                    while i < len(text) and text[i] in ">&|":
                        i += 1
            elif c == "&" and text.startswith(">", i + 1):  # &> file
                end_word()
                i += 1
            elif c in ";&|":
                end_word()
                pipe = c == "|" and not text.startswith("||", i)
                while i < len(text) and text[i] in ";&|":
                    i += 1
                last, command = command, self.new(parent, array)
                if pipe:
                    last.piped_to = command
            elif c == "(":
                if word is not None and _ASSIGNS.fullmatch(word.text):
                    i = self.code(i + 1, ")", command, array=True)
                elif word is not None and re.match(r"\(\s*\)", text[i:]):  # name()
                    i = text.index(")", i) + 1
                    word, command = None, self.new(parent, array)
                elif text.startswith("((", i) and command.first() == len(command.words):
                    i = self.brackets(i, "(", ")", command, None, "it is part of a calculation")
                else:
                    end_word()
                    i = self.code(i + 1, ")", command)
            elif c == ")":
                end_word()
                i += 1
                if close and not cases:
                    if heredocs:
                        raise Unclear
                    return i
                command = self.new(parent, array)
            else:
                current().text += c
                i += 1
        if close:
            raise Unclear
        return i

    def single(self, i: int, command: _Command, word: _Word) -> int:
        """``'...'``: the variable goes between a closing and an opening quote."""
        inside, j = [], i + 1
        while j < len(self.text) and self.text[j] != "'":
            if j in self.at:
                inside.append(j)
                j = self.at[j].end
            else:
                word.text += self.text[j]
                j += 1
        if j >= len(self.text):
            raise Unclear
        for start in inside:
            end = self.at[start].end
            opens, closes = start == i + 1, end == j
            place = Place(start - opens, end + closes, '"$' if opens else "'\"$", '"' if closes else "\"'")
            self.put(start, command, word, True, place)
        return j + 1

    def double(self, i: int, command: _Command, word: _Word | None, close: str, stop: int = -1) -> int:
        """Text in which variables are replaced: up to ``"``, or a heredoc's up to ``stop``."""
        text, stop = self.text, len(self.text) if stop < 0 else stop
        while i < stop:
            c = text[i]
            if i in self.at:
                end = self.at[i].end
                braces = _NAME_GOES_ON.match(text, end)
                self.put(
                    i, command, word, True, Place(i, end, "${" if braces else "$", "}" if braces else "")
                )
                i = end
            elif close and c == close:
                return i + 1
            elif c == "\\":
                if i + 1 in self.at:
                    i += 1
                    continue
                if word is not None:
                    word.text += text[i + 1 : i + 2]
                i += 2
            elif c == "$":
                i = self.dollar(i, command, word, True)
            elif c == "`":
                i = self.backquotes(i, command, word)
            else:
                if word is not None:
                    word.text += c
                i += 1
        if close:
            raise Unclear
        return i

    def dollar(self, i: int, command: _Command, word: _Word | None, quoted: bool) -> int:
        text = self.text
        if text.startswith("$((", i):
            return self.brackets(i + 1, "(", ")", command, word, "it is part of a calculation")
        if text.startswith("$(", i):
            if word is not None:
                word.text += "$("
            return self.code(i + 2, ")", command)
        if text.startswith("${", i) and i + 1 not in self.at:
            end = self.brackets(i + 1, "{", "}", command, word, "it is in ${...}")
            if word is not None:
                word.text += text[i:end]
            return end
        if text.startswith("$'", i) and not quoted:
            j = i + 2
            while j < len(text) and text[j] != "'":
                j = self.at[j].end if j in self.at else j + (2 if text[j] == "\\" else 1)
            if j >= len(text):
                raise Unclear
            self.refuse(i, j, command, word, "it is in $'...'")
            return j + 1
        if word is not None:
            word.text += "$"
        return i + 1

    def backquotes(self, i: int, command: _Command, word: _Word | None) -> int:
        j = i + 1
        while j < len(self.text) and self.text[j] != "`":
            j = self.at[j].end if j in self.at else j + (2 if self.text[j] == "\\" else 1)
        if j >= len(self.text):
            raise Unclear
        self.refuse(i, j, command, word, "it is in backquotes")
        if word is not None:
            word.text += self.text[i : j + 1]
        return j + 1

    def brackets(
        self, i: int, opens: str, closes: str, command: _Command, word: _Word | None, reason: str
    ) -> int:
        """To the bracket that closes the one at ``i``; brackets in quotes don't count."""
        text, depth, j = self.text, 0, i
        while j < len(text):
            c = text[j]
            if j in self.at:
                j = self.at[j].end
                continue
            if c == "\\":
                j += 2
                continue
            if c in "'\"":
                j += 1
                while j < len(text) and text[j] != c:
                    j = self.at[j].end if j in self.at else j + (2 if text[j] == "\\" and c == '"' else 1)
            elif c == opens:
                depth += 1
            elif c == closes:
                depth -= 1
                if not depth:
                    self.refuse(i, j, command, word, reason)
                    return j + 1
            j += 1
        raise Unclear

    def delimiter(self, i: int) -> tuple[int, str, bool, bool]:
        """What ends a heredoc: where it stops, the word, whether it is ``<<-``, and quoted."""
        pattern = re.compile(r"-?[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)")
        match = pattern.match(self.text, i)
        if match is None or any(i <= start < match.end() for start in self.at):
            raise Unclear
        word = match[1]
        quoted = bool(re.search(r"['\"\\]", word))
        return match.end(), re.sub(r"['\"\\]", "", word), self.text.startswith("-", i), quoted

    def heredoc(self, i: int, delimiter: str, strip: bool, raw: bool, command: _Command) -> int:
        end = i
        while end < len(self.text):
            line_end = self.text.find("\n", end)
            line_end = len(self.text) if line_end < 0 else line_end
            line = self.text[end:line_end].rstrip("\r")
            if (line.lstrip("\t") if strip else line) == delimiter:
                break
            end = line_end + 1
        end = min(end, len(self.text))
        if raw:
            self.refuse(i, end, command, None, "nothing is replaced in a quoted heredoc")
        else:
            self.double(i, command, None, "", end)
        line_end = self.text.find("\n", end)
        return len(self.text) if line_end < 0 else line_end + 1

    # --- what the command does with it ---

    def judge(self, found: _Found) -> None:
        place, command, word = found.place, found.command, found.word
        if place.reason:
            return
        around: _Command | None = command
        while around is not None:
            name, reader = around.runs_code(), around.piped_to
            while not name and reader is not None:
                name, reader = reader.runs_code(piped=True), reader.piped_to
            if name:
                place.reason = f"'{name}' runs it as code"
                return
            for w in around.words:
                if w.redirect == ">" and _CODE_FILE.search(w.text):
                    file = w.text.replace(_VALUE, "...")
                    place.reason = f"it is written to {file}, a file with code"
                    return
                if (assigned := _ASSIGNS.match(w.text)) and (
                    around is not command or w is word or command.array
                ):
                    if name := self.runs_variable(assigned[1]):
                        place.reason = f"it is kept in ${assigned[1]}, and '{name}' runs text as code"
                        return
            around = around.parent
        if word is None:
            return
        first = command.first()
        name = command.words[first].text if first < len(command.words) else ""
        if command.array:
            place.reason = "" if found.quoted else "it may be a list of several words"
        elif first < len(command.words) and command.words[first] is word:
            place.reason = "it is the command itself"
        elif found.quoted or word.redirect:
            pass
        elif name in ("for", "select"):
            place.reason = "the loop may split it into several words"
        elif any(w.text == "=~" for w in command.words):
            place.reason = "it is a pattern after =~"
        else:
            place.alone = word.text == _VALUE and name not in _ONE_WORD

    def runs_variable(self, name: str) -> str:
        """The command that runs ``$name`` as code, also after it was copied to other variables."""
        names = {name}
        while True:
            uses = re.compile(r"\$\{?[#!]?(?:" + "|".join(map(re.escape, sorted(names))) + r")\b")
            copies = {
                m[1]
                for command in self.commands
                for word in command.words
                if (m := _ASSIGNS.match(word.text)) and uses.search(word.text)
            }
            if copies <= names:
                break
            names |= copies
        for command in self.commands:
            readers, reader = [command], command.piped_to
            while reader is not None:
                readers.append(reader)
                reader = reader.piped_to
            for i, reader in enumerate(readers):
                if ran := reader.runs_code(piped=i > 0):
                    # What a heredoc says isn't kept, so it counts as naming the variable.
                    if command.stdin or any(uses.search(w.text) for w in command.words):
                        return ran
        return ""


def in_shell(script: str, exprs: Sequence[Expression]) -> list[Place]:
    """A place for each of ``exprs`` (all the expressions of ``script``) in a bash or sh script."""
    shell = _Shell(script, exprs)
    shell.code(0, "", None)
    if len(shell.found) != len(exprs):
        raise Unclear
    for found in shell.found.values():
        shell.judge(found)
    return [shell.found[e.start].place for e in exprs]


# --- JavaScript ---------------------------------------------------------------------------------

_ENV = "process.env."
_TOJSON = re.compile(r"\s*tojson\s*\(", re.IGNORECASE)
_RUNS_JS = re.compile(r"\beval\s*\(|\bFunction\s*\(|\bvm\b")
_RUNS_SHELL = re.compile(r"\bchild_process\b|\bexecSync\b|\bspawnSync\b|\bshell\s*:\s*true|['\"`]-\w*c['\"`]")
_NAME = re.compile(r"[\w$]+")
_BEFORE_REGEX = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "do", "else"}


def _is_tojson(inner: str) -> bool:
    """True if all of the expression is one ``toJSON(...)``."""
    match = _TOJSON.match(inner)
    if match is None:
        return False
    depth, quoted = 0, False
    for i in range(match.end() - 1, len(inner)):
        quoted ^= inner[i] == "'"
        if not quoted:
            depth += (inner[i] == "(") - (inner[i] == ")")
            if not depth:
                return not inner[i + 1 :].strip()
    return False


class _JavaScript:
    def __init__(self, text: str, exprs: Sequence[Expression]) -> None:
        self.text = text
        self.at = {e.start: e for e in exprs}
        self.places: dict[int, Place] = {}

    def code(self, i: int, nested: bool) -> int:
        """Code up to the end, or up to the ``}`` that ends a ``${`` in a template."""
        text, depth, previous = self.text, 0, ""
        while i < len(text):
            c = text[i]
            if i in self.at:
                expr = self.at[i]
                if _is_tojson(expr.inner):
                    self.places[i] = Place(i, expr.end, f"JSON.parse({_ENV}", ")")
                else:
                    self.places[i] = Place(reason="it is code, not text in quotes")
                i, previous = expr.end, ")"
            elif c.isspace():
                i += 1
            elif text.startswith("//", i):
                i = self.comment(i, "\n")
            elif text.startswith("/*", i):
                i = self.comment(i, "*/")
            elif c in "'\"":
                i, previous = self.string(i, previous), ")"
            elif c == "`":
                i, previous = self.template(i + 1), ")"
            elif c == "/" and (
                not previous
                or previous in _BEFORE_REGEX
                or not (_NAME.fullmatch(previous) or previous in ")]}")
            ):
                i, previous = self.regex(i), ")"
            elif match := _NAME.match(text, i):
                previous, i = match[0], match.end()
            else:
                if c == "{":
                    depth += 1
                elif c == "}":
                    if not depth and nested:
                        return i + 1
                    depth -= 1
                previous = c
                i += 1
        if nested:
            raise Unclear
        return i

    def comment(self, i: int, close: str) -> int:
        while i < len(self.text) and not self.text.startswith(close, i):
            if i in self.at:
                self.places[i] = Place(i, self.at[i].end)
                i = self.at[i].end
            else:
                i += 1
        if i >= len(self.text) and close != "\n":
            raise Unclear
        return i + len(close)

    def string(self, i: int, previous: str) -> int:
        text, quote, j = self.text, self.text[i], i + 1
        inside: list[int] = []
        rest = ""
        while j < len(text) and text[j] != quote:
            if j in self.at:
                inside.append(j)
                j = self.at[j].end
            elif text[j] == "\n":
                raise Unclear
            else:
                n = 2 if text[j] == "\\" else 1
                rest += text[j : j + n]
                j += n
        if j >= len(text):
            raise Unclear
        end, reason = j + 1, ""
        if previous in ("{", ",") and re.match(r"\s*:", text[end:]):
            reason = "it is the name of a property"
        elif "`" in rest or "${" in rest:
            reason = "the text around it has a ` or ${"
        for start in inside:
            if reason:
                self.places[start] = Place(reason=reason)
            elif len(inside) == 1 and not rest:
                self.places[start] = Place(i, end, _ENV)
            else:
                quotes = ((i, i + 1, "`"), (j, end, "`"))
                self.places[start] = Place(start, self.at[start].end, "${" + _ENV, "}", quotes)
        return end

    def template(self, i: int) -> int:
        while i < len(self.text):
            c = self.text[i]
            if i in self.at:
                self.places[i] = Place(i, self.at[i].end, "${" + _ENV, "}")
                i = self.at[i].end
            elif c == "`":
                return i + 1
            elif c == "\\":
                i += 2
            elif self.text.startswith("${", i):
                i = self.code(i + 2, True)
            else:
                i += 1
        raise Unclear

    def regex(self, i: int) -> int:
        j, in_class = i + 1, False
        while j < len(self.text) and (in_class or self.text[j] != "/"):
            c = self.text[j]
            if j in self.at:
                self.places[j] = Place(reason="it is in a regular expression")
                j = self.at[j].end
                continue
            if c == "\n":
                raise Unclear
            in_class = c == "[" or (in_class and c != "]")
            j += 2 if c == "\\" else 1
        if j >= len(self.text):
            raise Unclear
        return j + 1


def in_javascript(script: str, exprs: Sequence[Expression]) -> list[Place]:
    """A place for each of ``exprs`` (all the expressions of ``script``) in a github-script."""
    reader = _JavaScript(script, exprs)
    reader.code(0, False)
    if len(reader.places) != len(exprs):
        raise Unclear
    runs = ""
    if _RUNS_JS.search(script):
        runs = "the script runs text as code"
    elif _RUNS_SHELL.search(script):
        runs = "the script runs commands with a shell"
    places = [reader.places[e.start] for e in exprs]
    for place in places:
        place.reason = place.reason or runs
    return places
