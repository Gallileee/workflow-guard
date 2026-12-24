"""``--explain WG004``: what a rule finds, a workflow it reports, the same workflow fixed, and how
to accept a finding. Also the rows of the README's rule table, which come from the same ``RULES``.

The examples are whole workflows, and tests/test_explain.py checks them: the bad one is reported by
its rule and no other, the fixed one by none.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass

from .rules import RULES, Rule, check
from .workflow import Workflow

EXAMPLE_PATH = ".github/workflows/example.yml"
WIDTH = 88

_CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1"
_SETUP_NODE = "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce  # v7.2.0"


@dataclass(frozen=True)
class Example:
    bad: str
    fixed: str


def _example(text: str, bad: str, fixed: str) -> Example:
    """The two versions of a workflow that differ in ``@@``; an empty one drops the line."""

    def fill(part: str) -> str:
        lines: list[str] = []
        for line in textwrap.dedent(text).strip("\n").split("\n"):
            if line.strip() != "@@":
                lines.append(line.replace("CHECKOUT", _CHECKOUT).replace("SETUP_NODE", _SETUP_NODE))
            elif part:
                block = textwrap.dedent(part).strip("\n").replace("CHECKOUT", _CHECKOUT)
                lines += textwrap.indent(block, line[: line.index("@@")]).split("\n")
        return "\n".join(lines) + "\n"

    return Example(fill(bad), fill(fixed))


EXAMPLES: dict[str, Example] = {
    "WG001": _example(
        """
        on: push
        permissions:
          contents: read
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              @@
                with:
                  persist-credentials: false
              - run: npm test
        """,
        "- uses: actions/checkout@v7",
        "- uses: CHECKOUT",
    ),
    "WG002": _example(
        """
        on: push
        @@
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - run: echo "Hello"
        """,
        "",
        """
        permissions:
          contents: read
        """,
    ),
    "WG003": _example(
        """
        on: workflow_dispatch
        @@
        jobs:
          label:
            runs-on: ubuntu-latest
            steps:
              - run: gh label create triage --repo "$GITHUB_REPOSITORY"
                env:
                  GH_TOKEN: ${{ github.token }}
        """,
        "permissions: write-all",
        """
        permissions:
          issues: write
        """,
    ),
    "WG004": _example(
        """
        on: pull_request
        permissions:
          contents: read
        jobs:
          title:
            runs-on: ubuntu-latest
            steps:
              @@
        """,
        """
        - run: echo "${{ github.event.pull_request.title }}"
        """,
        """
        - run: echo "$TITLE"
          env:
            TITLE: ${{ github.event.pull_request.title }}
        """,
    ),
    "WG005": _example(
        """
        @@
        permissions:
          contents: read
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: CHECKOUT
                with:
                  ref: ${{ github.event.pull_request.head.sha }}
                  persist-credentials: false
              - run: npm test
        """,
        "on: pull_request_target",
        "on: pull_request",
    ),
    "WG006": _example(
        """
        on: push
        permissions:
          contents: read
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: CHECKOUT
                @@
              - run: npm test
        """,
        "",
        """
        with:
          persist-credentials: false
        """,
    ),
    "WG007": _example(
        """
        on: pull_request
        permissions:
          contents: read
        jobs:
          title:
            runs-on: ubuntu-latest
            steps:
              @@
        """,
        """
        - run: echo "TITLE=$PR_TITLE" >> "$GITHUB_ENV"
          env:
            PR_TITLE: ${{ github.event.pull_request.title }}
        - run: echo "$TITLE"
        """,
        """
        - run: echo "$TITLE"
          env:
            TITLE: ${{ github.event.pull_request.title }}
        """,
    ),
    "WG008": _example(
        """
        on: push
        permissions:
          contents: read
        jobs:
          deploy:
            runs-on: ubuntu-latest
            steps:
              @@
        """,
        """
        - run: 'curl -H "X-Token: ${{ secrets.DEPLOY_TOKEN }}" https://deploy.example.com'
        """,
        """
        - run: 'curl -H "X-Token: $DEPLOY_TOKEN" https://deploy.example.com'
          env:
            DEPLOY_TOKEN: ${{ secrets.DEPLOY_TOKEN }}
        """,
    ),
    "WG009": _example(
        """
        on:
          workflow_run:
            workflows: [CI]
            types: [completed]
        permissions:
          contents: read
        jobs:
          deploy:
            @@
            runs-on: ubuntu-latest
            steps:
              - uses: CHECKOUT
                with:
                  ref: ${{ github.event.workflow_run.head_sha }}
                  persist-credentials: false
              - run: ./deploy.sh
        """,
        "",
        "if: github.event.workflow_run.head_repository.full_name == github.repository",
    ),
    "WG010": _example(
        """
        on: issue_comment
        permissions:
          contents: read
        jobs:
          deploy:
            @@
            runs-on: ubuntu-latest
            steps:
              - run: 'curl -H "X-Token: $DEPLOY_TOKEN" https://deploy.example.com'
                env:
                  DEPLOY_TOKEN: ${{ secrets.DEPLOY_TOKEN }}
        """,
        "if: github.event.comment.body == '/deploy'",
        """
        if: >-
          github.event.comment.body == '/deploy' &&
          contains(fromJSON('["OWNER", "MEMBER"]'), github.event.comment.author_association)
        """,
    ),
    "WG011": _example(
        """
        on:
          release:
            types: [published]
        permissions:
          contents: read
          id-token: write
        jobs:
          publish:
            runs-on: ubuntu-latest
            @@
            steps:
              - uses: CHECKOUT
                with:
                  persist-credentials: false
              - uses: SETUP_NODE
                with:
                  node-version: 24
                  cache: npm
              - run: npm ci
              - run: npm publish
        """,
        "",
        "cache-mode: none",
    ),
}


def rule_id(text: str) -> str:
    """The id of the rule ``text`` names (its id or name, in any case). ValueError if none."""
    wanted = text.strip().lower()
    for rule in RULES:
        if wanted in (rule.id.lower(), rule.name):
            return rule.id
    raise ValueError(f"unknown rule {text!r} (use one of: {', '.join(r.id for r in RULES)})")


def rule_list() -> str:
    return "\n".join(f"{rule.id}  {rule.name:<22} {rule.summary}" for rule in RULES)


def silenced_line(rule: Rule) -> str:
    """The first line of the bad example that is reported, with the comment that accepts it."""
    wf = Workflow.parse(EXAMPLES[rule.id].bad, EXAMPLE_PATH)
    line = wf.lines[check(wf)[0].line - 1]
    return f"{line}  # workflow-guard: ignore[{rule.id}]"


def explain(id: str) -> str:
    rule = next(r for r in RULES if r.id == id)
    example = EXAMPLES[id]

    def indent(text: str) -> str:
        return textwrap.indent(text.rstrip("\n"), "    ")

    return "\n\n".join(
        [
            f"{rule.id} {rule.name}",
            textwrap.fill(f"Finds: {rule.summary}", WIDTH, subsequent_indent=" " * 7, break_on_hyphens=False)
            + "\n"
            + textwrap.fill(
                f"Severity: {rule.severity}", WIDTH, subsequent_indent=" " * 10, break_on_hyphens=False
            ),
            textwrap.fill(rule.help, WIDTH, break_long_words=False, break_on_hyphens=False),
            "Reported:",
            indent(example.bad),
            "Fixed:",
            indent(example.fixed),
            "To accept one finding, add a comment on the line it names:",
            indent(silenced_line(rule).strip()),
            f"To switch the rule off: --ignore {id}, or 'ignore: [{id}]' in .github/workflow-guard.yml.\n"
            "To accept all of today's findings and see only new ones: --write-baseline.",
        ]
    )


def readme_table() -> str:
    """The rule table of README.md, one line per rule."""

    def cell(text: str) -> str:
        return text.replace("|", "\\|")

    rows = ["| Id | Name | Severity | What it finds |", "|----|------|----------|---------------|"]
    rows += [f"| {r.id} | {r.name} | {cell(r.severity)} | {cell(r.summary)} |" for r in RULES]
    return "\n".join(rows)
