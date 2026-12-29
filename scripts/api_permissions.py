"""Writes src/workflow_guard/api.py: which permission each REST call on a repository needs.

Two public files are joined by route: GitHub's own table behind "Permissions required for GitHub
Apps" (github/docs, CC BY 4.0) and the method names of Octokit (octokit/plugin-rest-endpoint-methods.js,
MIT), which is what ``github.rest.*`` is in actions/github-script.

Usage: ``python scripts/api_permissions.py`` (needs the GitHub CLI; reads only public files).
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

DOCS = "repos/github/docs/contents/src/github-apps/data/fpt-2022-11-28/server-to-server-permissions.json"
OCTOKIT = "repos/octokit/plugin-rest-endpoint-methods.js/contents/src/generated/endpoints.ts"
TARGET = Path(__file__).resolve().parents[1] / "src" / "workflow_guard" / "api.py"

# What `permissions:` can give the GITHUB_TOKEN; the rest (administration, secrets, ...) it can't have.
SCOPES = {
    *("actions", "artifact-metadata", "attestations", "checks", "contents", "deployments", "discussions"),
    *("issues", "packages", "pages", "pull-requests", "security-events", "statuses", "vulnerability-alerts"),
}
# Where the table is silent, or lists a permission next to the one that is enough.
BY_HAND = {
    "actions.deleteActionsCacheByKey": "actions:write",
    "activity.listStargazersForRepo": "",
    "activity.listWatchersForRepo": "",
    "codeScanning.deleteAnalysis": "security-events:write",
    "git.createRef": "contents:write",
    "git.updateRef": "contents:write",
    "pulls.get": "pull-requests:read",
    "pulls.merge": "contents:write,pull-requests:write",  # the table has the first; authors give both
    "pulls.updateBranch": "contents:write,pull-requests:write",
    "reactions.createForRelease": "contents:write",
    "reactions.deleteForRelease": "contents:write",
    "reactions.listForRelease": "contents:read",
    # on a pull request's comments its own permission does, too
    "reactions.createForIssue": "issues:write|pull-requests:write",
    "reactions.createForIssueComment": "issues:write|pull-requests:write",
    "reactions.deleteForIssue": "issues:write|pull-requests:write",
    "reactions.deleteForIssueComment": "issues:write|pull-requests:write",
    "repos.compareCommits": "contents:read",
    "repos.createOrUpdateFileContents": "contents:write",
    "repos.createRelease": "contents:write",
    "repos.deleteFile": "contents:write",
    "repos.updateRelease": "contents:write",
    "repos.uploadReleaseAsset": "contents:write",
}

HEAD = '''"""Which permission each REST call on a repository needs. Made by scripts/api_permissions.py.

One call a line: its name in Octokit, its method and route, and the permissions, of which one marked
with ``|`` is enough. ``-`` is a call every token may make, or one ``permissions:`` can't allow.
"""

CALLS = """\\
'''


def fetch(path: str) -> str:
    command = ["gh", "api", path, "-H", "Accept: application/vnd.github.raw"]
    return subprocess.run(command, check=True, capture_output=True, encoding="utf-8").stdout


def plain(route: str) -> str:
    return re.sub(r"\{[?&][^}]*\}$", "", re.sub(r"\{(?![?&])[^}]*\}", "{}", route))


def main() -> None:
    needs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for name, about in json.loads(fetch(DOCS)).items():
        for call in about["permissions"]:
            key = call["verb"].upper(), plain(call["requestPath"])
            needs[key].add(f"{name.replace('_', '-')}:{call['access']}")
    lines, area = [], ""
    for match in re.finditer(r'^  (\w+): \{|^    (\w+): \[\s*"(\w+) ([^"]+)"', fetch(OCTOKIT), re.MULTILINE):
        if match[1]:
            area = match[1]
            continue
        name, verb, route = f"{area}.{match[2]}", match[3], plain(match[4])
        if not route.startswith("/repos/{}/{}"):
            continue
        # Dependabot alerts can only be read.
        found = sorted(
            n for n in needs[verb, route] if n.split(":")[0] in SCOPES and n != "vulnerability-alerts:write"
        )
        permission = BY_HAND.get(name, "|".join(found))
        lines.append(f"{name} {verb} {route} {permission or '-'}")
    TARGET.write_text(HEAD + "\n".join(sorted(lines)) + '\n"""\n', encoding="utf-8", newline="\n")
    print(len(lines), "calls")


if __name__ == "__main__":
    main()
