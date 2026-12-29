"""The set of files checked together, and which local file a ``uses: ./...`` points to.

A job's ``uses: ./.github/workflows/x.yml`` runs a reusable workflow; a step's ``uses: ./dir``
runs the action in ``dir/action.yml`` (or ``action.yaml``). Paths are relative to the
repository root, the folder that holds ``.github``.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from yaml.nodes import MappingNode, Node

from .workflow import ACTION_FILES, Workflow, file_key, get, repo_root, scalar

__all__ = ["Project", "call_site", "file_key", "repo_root"]


def call_site(wf: Workflow, uses: Node | None) -> str:
    """``file:line`` of a step's ``uses:``, for messages."""
    return f"{wf.path}:{uses.start_mark.line + 1}" if uses is not None else wf.path


class Project:
    def __init__(self, workflows: Sequence[Workflow]) -> None:
        self.files = {wf.key: wf for wf in workflows}
        self._keys: dict[Path, str] = {}  # of the files ``uses:`` values name, each looked up once
        self._callers: dict[str, list[tuple[Workflow, MappingNode]]] | None = None

    def _file(self, path: Path) -> Workflow | None:
        if path not in self._keys:
            self._keys[path] = file_key(path)
        return self.files.get(self._keys[path])

    def reusable_workflow(self, caller: Workflow, uses: str | None) -> Workflow | None:
        """The checked workflow a job's ``uses: ./...yml`` runs, if any."""
        if not uses or not uses.startswith("./") or (root := caller.repo) is None:
            return None
        callee = self._file(root / uses[2:])
        return callee if callee is not None and not callee.is_action else None

    def callers(self, callee: Workflow) -> list[tuple[Workflow, MappingNode]]:
        """The jobs of checked workflows that call this one."""
        if self._callers is None:
            self._callers = {}
            for wf in self.files.values():
                for _, job in wf.jobs():
                    if (called := self.reusable_workflow(wf, scalar(get(job, "uses")))) is not None:
                        self._callers.setdefault(called.key, []).append((wf, job))
        return self._callers.get(callee.key, [])

    def local_action(self, caller: Workflow, uses: str | None) -> Workflow | None:
        """The checked action a step's ``uses: ./dir`` runs, if any."""
        if not uses or not uses.startswith("./") or uses.endswith((".yml", ".yaml")):
            return None
        if (root := caller.repo) is None:
            return None
        for name in ACTION_FILES:
            callee = self._file(root / uses[2:] / name)
            if callee is not None and callee.is_action:
                return callee
        return None
