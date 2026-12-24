"""A baseline: the findings a repository already had when it started using workflow-guard.

``--write-baseline`` saves them to a JSON file that is committed, and later runs report only what
isn't in it, so the check can fail on new problems from the first day while the old ones are
fixed one by one.

A finding is recognised by its rule, severity, file and message, not by its line, so an edit
above it doesn't bring it back; ``count`` says how often it occurs in the file. When a file has
more of the same finding than the baseline, all of them are reported: they can't be told apart,
and naming one at random would point at the wrong line. A finding that gets more severe is new.

File names are kept relative to the baseline's own folder, so it works from any directory.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .model import Finding, Severity

VERSION = 1
Key = tuple[str, str, str, str, str]
"""File, rule, severity, message, and what the message doesn't name (``Finding.about``)."""

_LINE = re.compile(r"\bline \d+\b")  # "the step at line 12"


@dataclass(frozen=True)
class Scope:
    """What a run looked at; it says nothing about the rest of the baseline."""

    files: Sequence[Path]
    ignore: frozenset[str] = frozenset()
    min_severity: Severity = Severity.LOW


class BaselineError(Exception):
    """The baseline can't be read or isn't one."""


def _file(path: str | Path, folder: Path) -> str:
    """``path`` seen from ``folder``, with ``/`` everywhere."""
    try:
        return Path(os.path.relpath(Path(path).resolve(), folder)).as_posix()
    except ValueError:  # another drive on Windows
        return Path(path).resolve().as_posix()


def _keys(findings: Iterable[Finding], scope: Scope, folder: Path) -> list[Key]:
    """Messages may name another checked file and a line (`.github/workflows/ci.yml:12`), as seen
    from the current directory: there the file is written as seen from ``folder``, without the
    line. Only the checked files are looked for, so other text (`owner/repo/.../ci.yml@v1`) stays."""
    files = {f.as_posix(): _file(f, folder) for f in scope.files}
    names = "|".join(re.escape(name) for name in sorted(files, key=len, reverse=True))
    place = re.compile(rf"(?<![\w./\\-])({names})(?::\d+)?(?![\w/@-])")
    return [
        (
            files.get(f.path) or _file(f.path, folder),
            f.rule_id,
            str(f.severity),
            _LINE.sub("a line", place.sub(lambda m: files[m[1]], f.message)),
            f.about,
        )
        for f in findings
    ]


@dataclass
class Baseline:
    folder: Path = field(default_factory=Path.cwd)
    """The folder of the baseline file, which file names are relative to."""
    counts: Counter[Key] = field(default_factory=Counter)

    @classmethod
    def load(cls, path: Path) -> Baseline:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            raise BaselineError(f"cannot read the baseline: {e}") from None
        except (ValueError, RecursionError) as e:
            raise BaselineError(f"not valid JSON: {e}") from None
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise BaselineError(f'not a workflow-guard baseline (expected "version": {VERSION})')
        entries = data.get("findings")
        if not isinstance(entries, list):
            raise BaselineError("'findings' must be a list")
        counts: Counter[Key] = Counter()
        for i, entry in enumerate(entries, 1):
            counts[cls._entry(entry, i)] += entry.get("count", 1)
        return cls(path.resolve().parent, counts)

    @staticmethod
    def _entry(entry: object, number: int) -> Key:
        if isinstance(entry, dict):
            values = [entry.get(name) for name in ("file", "rule", "severity", "message")]
            values.append(entry.get("about", ""))
            count = entry.get("count", 1)
            levels = {str(level) for level in Severity}
            if (
                all(isinstance(v, str) for v in values)
                and values[2] in levels
                and type(count) is int
                and count > 0
            ):
                file, rule, severity, message, about = map(str, values)
                return file, rule, severity, message, about
        raise BaselineError(
            f"finding {number} needs file, rule, severity and message (text) and a count above 0"
        )

    def save(self, path: Path) -> None:
        entries = []
        for (file, rule, severity, message, about), count in sorted(self.counts.items()):
            entry: dict[str, object] = {"file": file, "rule": rule, "severity": severity, "message": message}
            if about:
                entry["about"] = about
            if count > 1:
                entry["count"] = count
            entries.append(entry)
        data = {"version": VERSION, "findings": entries}
        try:
            text = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:  # YAML's "\ud800" is half a character: only JSON's \ud800 can say it
            text = json.dumps(data, indent=2).encode("utf-8")
        # Bytes: the same on Windows, so rewriting it doesn't change every line. Written next to
        # the old file and moved over it, so a failure leaves that one whole.
        target = path.resolve()  # a link stays a link
        draft = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            draft.write_bytes(text + b"\n")
            os.replace(draft, target)
        finally:
            draft.unlink(missing_ok=True)

    def _looked_at(self, scope: Scope) -> set[Key]:
        """The entries this run would have found again if they were still there. A deleted file
        counts as looked at."""
        checked = {_file(f, self.folder) for f in scope.files}
        return {
            key
            for key in self.counts
            if (key[0] in checked or not (self.folder / key[0]).exists())
            and key[1] not in scope.ignore
            and Severity.parse(key[2]) >= scope.min_severity
        }

    def updated(self, path: Path, findings: Iterable[Finding], scope: Scope) -> Baseline:
        """The baseline for ``path`` after a run; what the run didn't look at stays."""
        folder = path.resolve().parent
        looked_at = self._looked_at(scope)
        counts = Counter({key: n for key, n in self.counts.items() if key not in looked_at})
        counts.update(_keys(findings, scope, folder))
        return Baseline(folder, counts)

    def new(self, findings: Sequence[Finding], scope: Scope) -> tuple[list[Finding], list[str]]:
        """The findings that aren't in the baseline, and notes for the person reading them."""
        keys = _keys(findings, scope, self.folder)
        now = Counter(keys)
        notes = []
        for key in dict.fromkeys(keys):
            if 0 < self.counts[key] < now[key]:
                name = next(f.path for f, k in zip(findings, keys, strict=True) if k == key)
                notes.append(
                    f"{name} has {now[key]} {key[1]} findings with the same message and the baseline"
                    f" {self.counts[key]}, so all are shown"
                )
        fixed = sum(max(0, self.counts[key] - now[key]) for key in self._looked_at(scope))
        if fixed:
            notes.append(f"{fixed} finding(s) in the baseline are gone; --write-baseline removes them")
        return [f for f, key in zip(findings, keys, strict=True) if now[key] > self.counts[key]], notes
