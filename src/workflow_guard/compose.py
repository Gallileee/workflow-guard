"""Text to YAML nodes: with libyaml where that gives the same nodes, else with PyYAML's own parser.

libyaml is about ten times faster, but the two don't read every text alike, and the lines and
messages in the reports are those of the Python parser. Known differences, each of which hands the
text to the Python parser:

- a tab, a byte order mark, or a line break other than ``\\n`` (accepted or counted differently);
- ``?`` for an explicit key, and any ``?`` or left out value inside ``[...]`` or ``{...}``;
- a comment right behind the sign of a block (``|#``), a tag (``!x``), a file without a value;
- deep nesting (the Python parser stops at Python's recursion limit);
- any error, so that the message is always the same one.

Still different after that, and used by no rule: a plain scalar's ``style`` is ``""`` instead of
None, and a block that ends the file without a line break ends on the next line. ``--fix`` cuts
the text at the marks, so it always asks for the Python parser.
"""

from __future__ import annotations

import re
from bisect import bisect_right

import yaml
from yaml.composer import Composer
from yaml.nodes import CollectionNode, MappingNode, Node
from yaml.resolver import Resolver

try:
    from yaml._yaml import CParser, get_version

    LIBYAML = get_version() >= (0, 2, 5)
    """Older versions read plain text inside ``[...]`` in ways that weren't compared."""
except ImportError:  # PyYAML built without libyaml
    LIBYAML = False

    class CParser:  # so that ``_Loader`` can be defined; it isn't used
        pass


_READ_DIFFERENTLY = re.compile("[\t\r\x85\u2028\u2029\ufeff]|(?<![^ \n])[|>][-+0-9]*#")
_KEY_MARK = re.compile(r"^[ ?:-]*?\?(?![^ \n])", re.MULTILINE)
"""What starts a line with an explicit key, and also a line of a script with ``? a : b``."""
_MAX_DEPTH = 50


class _Differs(Exception):
    """libyaml may read this text differently."""


class _Loader(Composer, CParser, Resolver):
    """libyaml's events, put together by PyYAML's Python composer (``CSafeLoader`` does that in C,
    where very deep nesting could end the process)."""

    def __init__(self, text: str) -> None:
        CParser.__init__(self, text)
        Composer.__init__(self)
        Resolver.__init__(self)
        self._text = text
        self._depth = 0
        self._key_marks = [match.end() for match in _KEY_MARK.finditer(text)]
        self._in_scalars = 0  # how many of them are inside a value

    def get_single_node(self) -> Node | None:
        root = super().get_single_node()
        if self._in_scalars != len(self._key_marks):
            raise _Differs
        return root

    def compose_node(self, parent: Node | None, index: object) -> Node:
        if self._depth > _MAX_DEPTH or getattr(self.peek_event(), "tag", None) is not None:
            raise _Differs
        self._depth += 1
        node = super().compose_node(parent, index)
        self._depth -= 1
        return node

    def compose_scalar_node(self, anchor: str | None) -> Node:
        node = super().compose_scalar_node(anchor)
        if self._key_marks:
            start, end = node.start_mark.index, node.end_mark.index
            self._in_scalars += bisect_right(self._key_marks, end) - bisect_right(self._key_marks, start)
        return node

    def compose_sequence_node(self, anchor: str | None) -> Node:
        return self._checked(super().compose_sequence_node(anchor))

    def compose_mapping_node(self, anchor: str | None) -> Node:
        return self._checked(super().compose_mapping_node(anchor))

    def _checked(self, node: CollectionNode) -> CollectionNode:
        if node.flow_style:
            parts = [p for pair in node.value for p in pair] if isinstance(node, MappingNode) else node.value
            if "?" in self._text[node.start_mark.index : node.end_mark.index] or any(
                part.start_mark.index == part.end_mark.index for part in parts
            ):
                raise _Differs
        return node


def compose(text: str, exact_marks: bool = False) -> Node | None:
    """``yaml.compose``, faster. With ``exact_marks``, ``end_mark`` and ``index`` are certain to be
    the Python parser's too."""
    if LIBYAML and not exact_marks and not _READ_DIFFERENTLY.search(text):
        try:
            if isinstance(root := yaml.compose(text, Loader=_Loader), CollectionNode):
                return root
        except Exception:  # not readable, or not surely the same: the Python parser decides
            pass
    return yaml.compose(text, Loader=yaml.SafeLoader)
