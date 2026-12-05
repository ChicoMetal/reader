"""html_text.py: HTML copiado de una web -> texto estructurado para normalize.py.

Usa solo la librería estándar. La salida usa lo que el limpiador ya entiende:
  <h1>..<h6>   -> "# Título"           párrafos separados por línea en blanco
  <ol>/<ul>    -> "1. item" / "- item"  <div>, <li>, <br> -> salto de línea
  <pre>        -> bloque ``` (se lee como "bloque de código")
Se omiten script, style, svg, elementos ocultos (hidden, aria-hidden, display:none).
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

_SKIP = {"script", "style", "noscript", "svg", "template", "head", "title", "iframe", "canvas",
         "select", "option", "button"}
_VOID = {"br", "hr", "img", "meta", "link", "input", "wbr", "source", "col", "area", "base",
         "embed", "param", "track"}
_HEAD = {"h1", "h2", "h3", "h4", "h5", "h6"}
_PARA = {"p", "blockquote", "ul", "ol", "table", "section", "article", "header", "footer",
         "figure", "figcaption", "dl"}                      # separan con línea en blanco
_LINE = {"div", "li", "tr", "dd", "dt", "main", "aside", "nav", "form", "fieldset", "details",
         "summary", "address"}                               # separan con salto de línea
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


class _Converter(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buf: list[str] = []
        self.nl = 2                       # saltos de línea al final de buf (2 = inicio de documento)
        self.stack: list[tuple[str, bool]] = []
        self.hide = 0
        self.pre = 0
        self.lists: list[list] = []       # ["ol", siguiente_número] | ["ul", 0]

    def _brk(self, n: int) -> None:
        if self.nl < n:
            self.buf.append("\n" * (n - self.nl))
            self.nl = n

    def _add(self, s: str) -> None:
        if s:
            self.buf.append(s)
            body = s.rstrip("\n")
            self.nl = len(s) - len(body) if body else min(self.nl + len(s), 2)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in _VOID:
            if tag == "br" and not self.hide:
                self.buf.append("\n")
                self.nl = min(self.nl + 1, 2)
            return
        hidden = (tag in _SKIP or "hidden" in a or (a.get("aria-hidden") or "").lower() == "true"
                  or bool(_HIDDEN_STYLE.search(a.get("style") or "")))
        self.stack.append((tag, hidden))
        if hidden:
            self.hide += 1
        if self.hide:
            return
        if tag in ("ol", "ul"):
            self._brk(1 if self.lists else 2)
            start = a.get("start", "")
            self.lists.append([tag, int(start) if tag == "ol" and start.isdigit() else 1])
        elif tag == "li":
            self._brk(1)
            if self.lists and self.lists[-1][0] == "ol":
                self._add(f"{self.lists[-1][1]}. ")
                self.lists[-1][1] += 1
            else:
                self._add("- ")
        elif tag in _HEAD:
            self._brk(2)
            self._add("# ")
        elif tag == "pre":
            self._brk(2)
            self._add("```\n")
            self.pre += 1
        elif tag in ("td", "th"):
            if self.nl == 0:
                self._add(" | ")
        elif tag in _PARA:
            self._brk(2)
        elif tag in _LINE:
            self._brk(1)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        idx = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if idx is None:
            return
        while len(self.stack) > idx:
            t, hidden = self.stack.pop()
            if hidden:
                self.hide -= 1
                continue
            if self.hide:
                continue
            if t in ("ol", "ul") and self.lists:
                self.lists.pop()
                self._brk(1 if self.lists else 2)
            elif t == "pre":
                self.pre = max(0, self.pre - 1)
                self._brk(1)
                self._add("```")
                self._brk(2)
            elif t in _HEAD or t in _PARA:
                self._brk(2)
            elif t in _LINE:
                self._brk(1)

    def handle_data(self, data):
        if self.hide:
            return
        if self.pre:
            self._add(data)
            return
        data = re.sub(r"\s+", " ", data)
        if self.nl:
            data = data.lstrip()
        self._add(data)


def html_to_text(html: str) -> str:
    conv = _Converter()
    conv.feed(html)
    conv.close()
    text = "".join(conv.buf)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


if __name__ == "__main__":
    import sys

    print(html_to_text(sys.stdin.read()))
