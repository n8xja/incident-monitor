"""Read every <table> on a page into plain text rows, using only the standard library.
Each table carries the nearest heading text before it, so "Active" and "Closed" tables can be told apart."""
from __future__ import annotations

import re
from html.parser import HTMLParser


class _Tables(HTMLParser):
    HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6", "caption", "strong", "b", "legend"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self.stack: list[dict] = []
        self.cell: list[str] | None = None
        self.cell_is_th = False
        self.row: list[tuple[str, bool]] | None = None
        self.heading_buf: list[str] | None = None
        self.last_heading = ""
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "table":
            self.stack.append({"context": self.last_heading, "rows": [], "attrs": dict(attrs)})
        elif tag == "tr" and self.stack:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell, self.cell_is_th = [], tag == "th"
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")
        elif tag in self.HEADINGS and self.cell is None:
            self.heading_buf = []

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append((re.sub(r"\s+", " ", "".join(self.cell)).strip(), self.cell_is_th))
            self.cell = None
        elif tag == "tr" and self.row is not None and self.stack:
            if self.row:
                self.stack[-1]["rows"].append(self.row)
            self.row = None
        elif tag == "table" and self.stack:
            self.tables.append(self.stack.pop())
        elif tag in self.HEADINGS and self.heading_buf is not None:
            text = re.sub(r"\s+", " ", "".join(self.heading_buf)).strip()
            if text:
                self.last_heading = text
            self.heading_buf = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif self.heading_buf is not None:
            self.heading_buf.append(data)


def tables(html_text: str) -> list[dict]:
    """[{context, headers: [...], rows: [[...], ...]}] with the header row taken from <th> cells (or the first row)."""
    p = _Tables()
    p.feed(html_text or "")
    out = []
    for t in p.tables:
        rows = t["rows"]
        if not rows:
            continue
        if all(is_th for _, is_th in rows[0]) or len(rows) == 1:
            headers, body = [c for c, _ in rows[0]], rows[1:]
        else:
            headers, body = [c for c, _ in rows[0]], rows[1:]
        out.append({"context": t["context"], "headers": headers, "rows": [[c for c, _ in r] for r in body]})
    return out


def find_columns(headers: list[str], wanted: dict[str, list[str]]) -> dict[str, int]:
    """Map our field names to column positions by header words, e.g. {"time": ["time", "reported"]}."""
    norm = [re.sub(r"[^a-z ]", "", h.lower()) for h in headers]
    found = {}
    for field, words in wanted.items():
        for i, h in enumerate(norm):
            if any(w in h for w in words) and i not in found.values():
                found[field] = i
                break
    return found


class _Lines(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td", "th",
             "dt", "dd", "span"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def lines(html_text: str) -> list[str]:
    """The page's visible text, one block per line, scripts and styles removed."""
    p = _Lines()
    p.feed(html_text or "")
    p.close()
    return [" ".join(x.split()) for x in "".join(p.parts).split("\n") if x.strip()]
