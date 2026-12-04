# MPL-2.2
"""Structural helpers for the article metadata table.

These helpers implement no FH* semantic. The installed Tools-Python package
renders the machine-readable microdata for an approved record and parses it
back; this module only arranges that shared markup into accessible table rows
and reads the shared markup back.

The native tests assert the round trip: the table built here is parsed by the
shared parser and must yield the same approved values, so the visible table and
the downloadable documents cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser


class MicrodataError(ValueError):
    """The shared microdata markup is not a supported item scope."""


@dataclass(frozen=True)
class ItemScope:
    """A shared item scope: its type and its top-level property children."""

    itemtype: str
    children: tuple[tuple[str, str], ...]  # (itemprop, raw child markup)


class _ItemScopeCollector(HTMLParser):
    """Collect the root item scope's type and its top-level children.

    ``convert_charrefs=False`` keeps entity references exactly as the shared
    renderer wrote them, so the reconstructed child markup is byte-identical to
    the shared output.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.itemtype = ""
        self.children: list[tuple[str, str]] = []
        self._root_seen = False
        self._depth = 0
        self._parts: list[str] = []
        self._prop = ""

    # -- raw markup reconstruction -----------------------------------
    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text()
        attributes = dict(attrs)
        if not self._root_seen:
            if tag != "div" or "itemscope" not in attributes:
                raise MicrodataError("shared microdata has no root item scope")
            self._root_seen = True
            self.itemtype = attributes.get("itemtype", "")
            self._depth = 1
            return
        self._depth += 1
        if self._depth == 2:
            self._parts = [raw]
            self._prop = attributes.get("itemprop", "")
            return
        self._parts.append(raw)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self._root_seen and self._depth >= 2:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if not self._root_seen:
            return
        if self._depth == 1:
            # Closing the root item scope.
            self._depth = 0
            return
        self._parts.append(f"</{tag}>")
        self._depth -= 1
        if self._depth == 1:
            self.children.append((self._prop, "".join(self._parts)))
            self._parts = []
            self._prop = ""

    def handle_data(self, data):
        if self._root_seen and self._depth >= 2:
            self._parts.append(data)

    def handle_entityref(self, name):
        if self._root_seen and self._depth >= 2:
            self._parts.append(f"&{name};")

    def handle_charref(self, name):
        if self._root_seen and self._depth >= 2:
            self._parts.append(f"&#{name};")

    def handle_comment(self, data):
        if self._root_seen and self._depth >= 2:
            self._parts.append(f"<!--{data}-->")


def parse_item_scope(microdata_html: str) -> ItemScope:
    """Parse shared microdata markup into its type and top-level children.

    Only the structure is read here. Property names, value types and escaping
    are the shared renderer's business.
    """
    if not isinstance(microdata_html, str) or not microdata_html.strip():
        raise MicrodataError("shared microdata markup is empty")
    collector = _ItemScopeCollector()
    collector.feed(microdata_html)
    collector.close()
    if not collector.itemtype:
        raise MicrodataError("shared microdata has no root item scope")
    return ItemScope(itemtype=collector.itemtype, children=tuple(collector.children))
