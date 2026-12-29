"""Command line: ``workflow-guard [PATH ...]``.

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = a file couldn't be checked or
the arguments were wrong.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from . import __version__
from .annotations import to_annotations
from .baseline import Baseline, BaselineError, Scope
from .calls import link_local_calls
from .config import Config, ConfigError, find_config, load_config
from .console import Console, clean, one_line
from .explain import explain, rule_id, rule_list
from .fix import GitHubResolver, Resolver, fallback_gap, pin_actions
from .grant import grant
from .model import Finding, Severity
from .repair import Repair, repair
from .rules import RULE_IDS, check
from .sarif import to_sarif
from .scripts import merge_script_inputs, parse_script_input
from .workflow import ACTION_FILES, Workflow, WorkflowError

DEFAULT_DIR = Path(".github") / "workflows"
LOCAL_ACTIONS_DIR = Path(".github") / "actions"
DEFAULT_BASELINE = Path(".github") / "workflow-guard-baseline.json"


def default_paths() -> list[Path]:
    """What runs without arguments: the workflows, an action at the repository root (a
    repository that *is* an action), and local actions under .github/actions/<name>/."""
    paths = [DEFAULT_DIR]
    paths += [Path(name) for name in ACTION_FILES if Path(name).is_file()]
    if LOCAL_ACTIONS_DIR.is_dir():
        paths += sorted(p for p in LOCAL_ACTIONS_DIR.rglob("action.y*ml") if p.name in ACTION_FILES)
    return paths


def find_workflows(paths: Sequence[Path]) -> list[Path]:
    """Files given directly, plus *.yml / *.yaml inside given directories (not recursive,
    like GitHub, which only reads .github/workflows itself)."""
    found: list[Path] = []
    for p in paths:
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.suffix in (".yml", ".yaml") and f.is_file())
        else:
            found.append(p)
    return found


def _parse_ids(text: str) -> frozenset[str]:
    ids = frozenset(part.strip().upper() for part in text.split(",") if part.strip())
    unknown = ids - RULE_IDS
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown rule(s): {', '.join(sorted(unknown))}")
    return ids


def _rule_id(text: str) -> str:
    try:
        return rule_id(text) if text else ""
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _severity(text: str) -> Severity:
    try:
        return Severity.parse(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _comment_spaces(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        n = 0
    if not 1 <= n <= 8:
        raise argparse.ArgumentTypeError(f"expected a number from 1 to 8, got {text!r}")
    return n


def _script_input(text: str) -> str:
    try:
        parse_script_input(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None
    return text


class _Union(argparse.Action):
    """``--ignore A --ignore B`` is ``--ignore A,B``."""

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        setattr(namespace, self.dest, (getattr(namespace, self.dest) or frozenset()) | values)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="workflow-guard",
        description="Find common security mistakes in GitHub Actions workflows.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help=f"workflow or action.yml files, or directories (default: {DEFAULT_DIR.as_posix()}, "
        "action.yml and .github/actions/*/action.yml)",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "sarif", "github"),
        default="text",
        help="text (default), json, sarif for GitHub code scanning, or github for annotations "
        "(workflow commands) inside a GitHub Actions run",
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="FILE",
        help="write the report to FILE (UTF-8) instead of standard output",
    )
    parser.add_argument(
        "--ignore",
        type=_parse_ids,
        action=_Union,
        metavar="IDS",
        help="comma-separated rule ids to skip, e.g. WG006 (added to the config file's)",
    )
    parser.add_argument(
        "--min-severity",
        type=_severity,
        metavar="LEVEL",
        help="only show findings at this level or above (low, medium, high; default: the config "
        "file's, else low)",
    )
    parser.add_argument(
        "--fail-on",
        type=_severity,
        metavar="LEVEL",
        help="exit with 1 if a shown finding is at this level or above (default: the config "
        "file's, else low)",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="repair what can be repaired safely, in place: pin actions to the commit SHA of their tag "
        "(WG001, via the GitHub API; uses GITHUB_TOKEN or GH_TOKEN if set), move ${{ }} from scripts "
        "to env: (WG004, WG008), set persist-credentials: false (WG006). --ignore leaves rules out",
    )
    parser.add_argument(
        "--diff",
        action="store_true",
        help="print what --fix would change, write nothing, and exit with 1 if there is something",
    )
    parser.add_argument(
        "--comment-spaces",
        type=_comment_spaces,
        metavar="N",
        help="with --fix: spaces before the added '# v4' comment (default: what the file's "
        "comments already use; without any, 1 if the repository uses Prettier, else 2)",
    )
    parser.add_argument(
        "--script-input",
        type=_script_input,
        action="append",
        default=[],
        metavar="ACTION:INPUTS",
        help="an action of yours that runs an input as a script, e.g. my-org/deploy:commands "
        "(several inputs separated by commas; repeat the option for more actions); WG004 and "
        "WG008 then check those inputs like run:",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        metavar="FILE",
        help="findings accepted earlier: only new ones are reported (default: the config file's)",
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="save what is found now as the baseline and exit with 0 (to --baseline, else the config "
        f"file's, else {DEFAULT_BASELINE.as_posix()})",
    )
    parser.add_argument(
        "--config",
        type=Path,
        metavar="FILE",
        help="settings file (default: .github/workflow-guard.yml in this folder or the nearest "
        "one above it, up to the repository root)",
    )
    parser.add_argument("--no-config", action="store_true", help="don't read a settings file")
    parser.add_argument("--list-rules", action="store_true", help="print the rules and exit")
    parser.add_argument(
        "--explain",
        nargs="?",
        const="",
        type=_rule_id,
        metavar="ID",
        help="print what a rule finds, an example with its fix and how to accept a finding, and "
        "exit; without an id, list the rules",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _fix(
    args: argparse.Namespace,
    files: list[Path],
    resolver: Resolver | None,
    err: TextIO,
    failed: Callable[[str, str], None],
) -> dict[Path, str]:
    """The files ``--fix`` changes, with their new text."""
    if resolver is None and "WG001" not in args.ignore:
        resolver = GitHubResolver(token=_token())
    gap = " " * args.comment_spaces if args.comment_spaces else None
    old: dict[Path, str] = {}
    new: dict[Path, str] = {}
    parsed: dict[Path, Workflow] = {}
    for path in files:
        display = path.as_posix()
        try:
            # newline="" keeps \r\n as it is, so only the fixed lines change on Windows checkouts too.
            with open(path, encoding="utf-8", newline="") as fh:
                text = fh.read()
            fixed = text
            if "WG001" not in args.ignore:
                result = pin_actions(text, resolver, display, gap, fallback_gap(path))
                for pin in result.pinned:
                    print(f"{display}:{pin.line}: pinned {pin.old} -> {pin.new}", file=err)
                for line, uses, reason in result.failed:
                    print(f"{display}:{line}: could not pin {uses}: {reason}", file=err)
                fixed = result.text
            parsed[path] = Workflow.parse(fixed, display, exact_marks=True)
        except (OSError, UnicodeDecodeError, WorkflowError) as e:
            if args.diff:  # without it, the check that follows says so
                why = str(e) if isinstance(e, WorkflowError) else f"cannot read: {e}"
                failed(display, why)
            continue
        except Exception as e:
            failed(display, _crash(e))
            continue
        old[path], new[path] = text, fixed
    _link(args, list(parsed.values()))
    if not {"WG002", "WG003"} <= args.ignore:
        while _grant(args, parsed, new, err, failed):  # a caller may be understood once its workflow is
            _link(args, list(parsed.values()))
    for path, wf in parsed.items():
        try:
            repaired = repair(new[path], wf, args.ignore)
        except Exception as e:
            failed(wf.path, _crash(e))
            continue
        _tell(repaired, wf.path, err)
        new[path] = repaired.text
    return {path: text for path, text in new.items() if text != old[path]}


def _grant(
    args: argparse.Namespace,
    parsed: dict[Path, Workflow],
    new: dict[Path, str],
    err: TextIO,
    failed: Callable[[str, str], None],
) -> bool:
    """One round of WG002 and WG003 over the files; whether it changed one."""
    changed, kept = False, []
    for path, wf in list(parsed.items()):
        try:
            granted = grant(new[path], wf, args.ignore)
            kept.append((Repair("", kept=granted.kept), wf.path))
            if granted.text == new[path]:
                continue
            _tell(Repair("", fixed=granted.fixed), wf.path, err)
            new[path], changed = granted.text, True
            parsed[path] = Workflow.parse(granted.text, wf.path, exact_marks=True)
        except Exception as e:
            del parsed[path]
            failed(wf.path, _crash(e))
    if not changed:
        for repaired, name in kept:
            _tell(repaired, name, err)
    return changed


def _tell(repaired: Repair, path: str, err: TextIO) -> None:
    for note in repaired.fixed:
        print(f"{path}:{note.line}: {note.rule_id} fixed: {note.text}", file=err)
    for note in repaired.kept:
        print(f"{path}:{note.line}: {note.rule_id} not fixed: {note.text}", file=err)


def _diff(files: dict[Path, str], out: TextIO, terminal: bool) -> None:
    """In the form ``git apply`` takes: the lines as they are, with their own line breaks."""
    for path, new in files.items():
        with open(path, encoding="utf-8", newline="") as fh:
            old = fh.read()
        root, full = Path.cwd().resolve(), path.resolve()
        name = (full.relative_to(root) if full.is_relative_to(root) else path).as_posix()
        lines = [re.findall(r"[^\n]*\n|[^\n]+$", text) for text in (old, new)]
        for line in difflib.unified_diff(*lines, f"a/{name}", f"b/{name}"):
            text, end = (
                (line[:-1], "\n") if line.endswith("\n") else (line, "\n\\ No newline at end of file\n")
            )
            if terminal:  # there, some characters could hide a part of the line
                text = "\t".join(one_line(part) for part in text.rstrip("\r").split("\t"))
            out.write(text + end)


def _link(args: argparse.Namespace, workflows: list[Workflow]) -> None:
    script_inputs = merge_script_inputs(args.script_input)
    for wf in workflows:
        wf.script_inputs = script_inputs
    # All files first: a reusable workflow's inputs depend on what its callers pass in.
    link_local_calls(workflows)


def _crash(e: Exception) -> str:
    """What to say when checking a file failed in a way nobody expected."""
    if isinstance(e, RecursionError):
        return "nested too deeply to check"
    return f"could not be checked, a bug in workflow-guard: {type(e).__name__}: {e}"


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None


def _settings(args: argparse.Namespace) -> Config:
    """The settings file this run uses (an empty Config for none)."""
    if args.no_config:
        return Config()
    if args.config is not None:
        return load_config(args.config)
    found = find_config(Path.cwd())
    return load_config(found) if found is not None else Config()


def _apply(args: argparse.Namespace, config: Config) -> None:
    """Command-line options win; ignore and script-inputs from both add up."""
    args.ignore = (args.ignore or frozenset()) | config.ignore
    args.min_severity = args.min_severity or config.min_severity or Severity.LOW
    args.fail_on = args.fail_on or config.fail_on or Severity.LOW
    args.script_input = [*config.script_inputs, *args.script_input]
    args.baseline = args.baseline or config.baseline


def run(
    argv: Sequence[str] | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    resolver: Resolver | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    stdout, out, err = out, Console(out), Console(err)
    if args.list_rules:
        print(rule_list(), file=out)
        return 0
    if args.explain == "":
        print(f"{rule_list()}\n\nMore on one of them: workflow-guard --explain WG001", file=out)
        return 0
    if args.explain is not None:
        print(explain(args.explain), file=out)
        return 0

    try:
        config = _settings(args)
    except ConfigError as e:
        path = (args.config or find_config(Path.cwd()) or Path("config")).resolve()
        cwd = Path.cwd().resolve()
        shown = path.relative_to(cwd) if path.is_relative_to(cwd) else path
        print(f"workflow-guard: {shown.as_posix()}: {e}", file=err)
        return 2
    _apply(args, config)
    baseline = Baseline()
    if args.write_baseline:
        args.baseline = args.baseline or DEFAULT_BASELINE
    if args.baseline is not None and (args.baseline.exists() or not args.write_baseline):
        # Read before anything is checked (or fixed): a wrong name mustn't look like "all new".
        try:
            baseline = Baseline.load(args.baseline)
        except BaselineError as e:
            print(f"workflow-guard: {args.baseline.as_posix()}: {e}", file=err)
            return 2

    paths = args.paths or default_paths()
    missing = [p for p in paths if not p.exists()]
    if missing and args.paths:
        for p in missing:
            print(f"workflow-guard: {p.as_posix()}: no such file or directory", file=err)
        return 2
    files = find_workflows([p for p in paths if p.exists()])
    if not files:
        shown = ", ".join(p.as_posix() for p in paths)
        print(f"workflow-guard: no workflow files found in {shown}", file=err)
        return 2

    errors: list[tuple[str, str]] = []
    loaded: list[Workflow] = []

    def failed(path: str, why: str) -> None:
        print(f"{path}: error: {why}", file=err)
        errors.append((path, why))

    if args.fix or args.diff:
        fixed = _fix(args, files, resolver, err, failed)
        if args.diff:
            if out_is_console := getattr(stdout, "reconfigure", None):
                out_is_console(encoding="utf-8", newline="\n")  # a patch: no \r\n for \n on Windows
            _diff(fixed, out, stdout.isatty())
            return 2 if errors else 1 if fixed else 0
        for path, text in fixed.items():
            try:
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
            except OSError as e:
                failed(path.as_posix(), f"cannot write: {e}")

    # Whatever is wrong with one file (it may come from a stranger's pull request), the others
    # are still checked, and the exit code says that not all were.
    for f in files:
        try:
            loaded.append(Workflow.load(f, f.as_posix()))
        except WorkflowError as e:
            failed(f.as_posix(), str(e))
        except Exception as e:
            failed(f.as_posix(), _crash(e))
    _link(args, loaded)
    findings: list[Finding] = []
    for wf in loaded:
        try:
            findings += [x for x in check(wf, args.ignore) if x.severity >= args.min_severity]
        except Exception as e:
            failed(wf.path, _crash(e))

    scope = Scope(files, args.ignore, args.min_severity)
    if args.write_baseline:
        return _write_baseline(args.baseline, baseline, findings, scope, bool(errors), err)
    accepted: int | None = None
    if args.baseline is not None:
        found = len(findings)
        findings, notes = baseline.new(findings, scope)
        accepted = found - len(findings)
        for note in notes:
            print(f"workflow-guard: {note}", file=err)

    try:
        _report(args, findings, errors, len(files), out, err, accepted)
    except OSError as e:
        print(f"workflow-guard: cannot write {args.output}: {e}", file=err)
        return 2

    if errors:
        return 2
    return 1 if any(x.severity >= args.fail_on for x in findings) else 0


def _write_baseline(
    path: Path, old: Baseline, findings: list[Finding], scope: Scope, failed: bool, err: TextIO
) -> int:
    if failed:
        print("workflow-guard: baseline not written: not every file could be checked", file=err)
        return 2
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old.updated(path, findings, scope).save(path)
    except OSError as e:
        print(f"workflow-guard: cannot write {path.as_posix()}: {e}", file=err)
        return 2
    print(f"{len(findings)} finding(s) in {len(scope.files)} file(s) written to {path.as_posix()}", file=err)
    return 0


def _report(
    args: argparse.Namespace,
    findings: list[Finding],
    errors: list[tuple[str, str]],
    file_count: int,
    out: TextIO,
    err: TextIO,
    accepted: int | None = None,
) -> None:
    """``accepted``: how many findings the baseline hides, None without one."""
    findings = [replace(x, message=clean(x.message), advice=clean(x.advice)) for x in findings]
    errors = [(path, clean(why)) for path, why in errors]
    if args.format == "json":
        data: dict[str, object] = {"files": file_count, "findings": [x.to_dict() for x in findings]}
        if accepted is not None:
            data["baselined"] = accepted
        report = json.dumps(data, indent=2)
    elif args.format == "sarif":
        report = json.dumps(to_sarif(findings, errors), indent=2)
    elif args.format == "github":
        report = to_annotations(findings, errors)
    else:
        report = "\n".join(
            one_line(f"{x.path}:{x.line}:{x.column}: {x.rule_id} [{x.severity}] {x.text}") for x in findings
        )
    if args.output is not None:
        # Written here rather than through shell redirection: PowerShell's ">" writes UTF-16,
        # which code scanning can't read.
        args.output.write_text(clean(report) + "\n", encoding="utf-8")
    elif report:
        out.write(report + "\n")
    if args.format in ("text", "github") or args.output is not None:
        hidden = f", {accepted} more in the baseline" if accepted is not None else ""
        print(f"{len(findings)} finding(s) in {file_count} file(s){hidden}", file=err)


def main() -> None:
    sys.exit(run())
