"""Writes src/workflow_guard/graphql_types.py: the part of GitHub's GraphQL schema that is followed.

The types are those with a permission in src/workflow_guard/graphql.py, the lists of them, and what its
mutations give back. A field that leads to any other type is left out: a query that uses it is unread.

Usage: ``python scripts/graphql_types.py`` (reads the public schema of docs.github.com).
"""

from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from workflow_guard.graphql import MUTATIONS, SCOPES  # noqa: E402

SCHEMA = "https://docs.github.com/public/fpt/schema.docs.graphql"
TARGET = ROOT / "src" / "workflow_guard" / "graphql_types.py"

_PERSON = "avatarUrl databaseId id login name resourcePath url"
# Types with fields that need a permission the GITHUB_TOKEN can't have: only these of them.
ONLY = {
    "Query": "node nodes organization rateLimit repository repositoryOwner search user viewer",
    "User": _PERSON,
    "Organization": _PERSON,
    "Bot": _PERSON,
    "Mannequin": _PERSON,
    "RepositoryOwner": _PERSON,
    "SearchResultItemConnection": "edges issueCount nodes pageInfo",  # the other counts are of other things
    "App": "databaseId description id name slug url",
    "Repository": """
        createdAt databaseId description forkCount hasDiscussionsEnabled hasIssuesEnabled
        homepageUrl id isArchived isFork isPrivate isTemplate name nameWithOwner pushedAt
        resourcePath sshUrl stargazerCount updatedAt url visibility defaultBranchRef discussion
        discussionCategories discussionCategory discussions issue issueOrPullRequest issues label
        labels latestRelease milestone milestones object owner pullRequest pullRequests ref refs
        release releases
    """,
}

HEAD = '''"""The types of GitHub's GraphQL schema that graphql.py follows. Made by scripts/graphql_types.py.

One type a line: its name and its fields, those that have fields themselves with their type.
"""

TYPES = """\\
'''


def parse(schema: str) -> tuple[dict[str, dict[str, str]], set[str]]:
    """The fields of every object and interface with the type's bare name, and the types without fields."""
    schema = re.sub(r'""".*?"""|"(?:[^"\\\n]|\\.)*"|#[^\n]*', "", schema, flags=re.DOTALL)
    schema = re.sub(r"\([^()]*\)", "", schema)  # arguments, of fields and of directives
    found = {}
    for match in re.finditer(r"^(?:type|interface) (\w+)[^{]*\{(.*?)^\}", schema, re.DOTALL | re.MULTILINE):
        fields = re.findall(r"^\s*(\w+)\s*:\s*\[*(\w+)", match[2], re.MULTILINE)
        found[match[1]] = dict(fields)
    found |= {name: {} for name in re.findall(r"^union (\w+)", schema, re.MULTILINE)}
    plain = {*re.findall(r"^(?:enum|scalar) (\w+)", schema, re.MULTILINE), "String", "Int", "Float"}
    return found, plain | {"Boolean", "ID"}


def main() -> None:
    with urllib.request.urlopen(SCHEMA, timeout=60) as answer:
        every, plain = parse(answer.read().decode("utf-8"))
    chosen = {*SCOPES, *(f"{name[0].upper()}{name[1:]}Payload" for name in MUTATIONS)}
    if missing := chosen - set(every):
        raise SystemExit(f"not in the schema: {sorted(missing)}")
    for name, fields in every.items():
        element = fields.get("nodes") or fields.get("node")
        if re.search(r"(?:Connection|Edge)$", name) and element in SCOPES:
            chosen.add(name)
    lines: dict[str, str] = {}
    todo = [name for name in chosen if not re.search(r"(?:Connection|Edge)$", name)]
    while todo:
        if (name := todo.pop()) in lines:
            continue
        only = ONLY[name].split() if name in ONLY else every[name]
        fields = {
            f: to for f, to in sorted(every[name].items()) if f in only and (to in plain or to in chosen)
        }
        lines[name] = " ".join([name, *(f if to in plain else f"{f}:{to}" for f, to in fields.items())])
        todo += [to for to in fields.values() if to not in plain]
    TARGET.write_text(HEAD + "\n".join(sorted(lines.values())) + '\n"""\n', encoding="utf-8", newline="\n")
    print(len(lines), "types")


if __name__ == "__main__":
    main()
