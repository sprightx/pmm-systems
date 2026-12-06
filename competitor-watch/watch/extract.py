"""HTML -> normalised text + metadata + hash. Deterministic, no network.

Lessons from the article built in:
- strip navigation, footers and cookie banners, but if that leaves almost
  nothing (a site that wraps content in a class we treat as chrome), fall back
  to a looser extraction and flag the page;
- hash the normalised text, never trust `lastmod`.
"""
from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser

SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe", "object", "canvas"}
CHROME_TAGS = {"nav", "footer", "form", "dialog"}
CHROME_ATTR = re.compile(
    r"(cookie|consent|onetrust|cookiebot|gdpr|cc-banner|cky-|osano|didomi|iubenda)", re.I
)
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}
BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "li", "ul", "ol", "dl", "dt",
    "dd", "h1", "h2", "h3", "h4", "h5", "h6", "table", "tr", "td", "th", "blockquote",
    "figure", "figcaption", "br", "hr", "button", "summary", "details", "aside", "label",
}
META_NAMES = {"description", "og:title", "og:description", "robots"}
ZERO_WIDTH = re.compile(r"[​‌‍⁠﻿]")


class _Extractor(HTMLParser):
    def __init__(self, strip_chrome: bool):
        super().__init__(convert_charrefs=True)
        self.strip_chrome = strip_chrome
        self.skip_tag: str | None = None
        self.skip_depth = 0
        self.parts: list[str] = []
        self.title: list[str] = []
        self.in_title = False
        self.h1: list[str] = []
        self.in_h1 = 0
        self.meta: dict[str, str] = {}
        self.lang = ""
        self.canonical = ""
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "").strip()
        elif tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            if name in META_NAMES:
                self.meta[name] = " ".join(a.get("content", "").split())
        elif tag == "link" and "canonical" in a.get("rel", "").lower():
            self.canonical = a.get("href", "").strip()
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])

        if self.skip_tag:
            if tag == self.skip_tag and tag not in VOID_TAGS:
                self.skip_depth += 1
            return
        if tag == "title":
            self.in_title = True
            return
        if tag in VOID_TAGS:
            if tag in BLOCK_TAGS:
                self.parts.append("\n")
            return
        attr_blob = " ".join((a.get("id", ""), a.get("class", ""), a.get("aria-label", "")))
        if tag in SKIP_TAGS or (
            self.strip_chrome and (tag in CHROME_TAGS or CHROME_ATTR.search(attr_blob))
        ):
            self.skip_tag, self.skip_depth = tag, 1
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "h1":
            self.in_h1 += 1

    def handle_endtag(self, tag):
        if self.skip_tag:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth == 0:
                    self.skip_tag = None
            return
        if tag == "title":
            self.in_title = False
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "h1" and self.in_h1:
            self.in_h1 -= 1
            self.h1.append("\n")

    def handle_data(self, data):
        if self.skip_tag:
            return
        if self.in_title:
            self.title.append(data)
            return
        self.parts.append(data)
        if self.in_h1:
            self.h1.append(data)


def normalise(raw: str, noise: list[re.Pattern] | None = None) -> str:
    raw = ZERO_WIDTH.sub("", raw.replace("\xa0", " "))
    out: list[str] = []
    for line in raw.split("\n"):
        line = " ".join(line.split())
        if not line:
            continue
        if noise and any(p.search(line) for p in noise):
            continue
        if out and out[-1] == line:
            continue
        out.append(line)
    return "\n".join(out)


def _run(html: str, strip_chrome: bool) -> _Extractor:
    p = _Extractor(strip_chrome)
    try:
        p.feed(html)
        p.close()
    except Exception:  # malformed markup: keep what was parsed
        pass
    return p


def extract(html: str, min_chars: int = 200, noise: list[re.Pattern] | None = None) -> dict:
    p = _run(html, strip_chrome=True)
    text = normalise("".join(p.parts), noise)
    flags = []
    if len(text) < min_chars:
        loose = _run(html, strip_chrome=False)
        loose_text = normalise("".join(loose.parts), noise)
        if len(loose_text) > len(text):
            flags.append("fallback_extract")
            p, text = loose, loose_text
        if len(text) < min_chars:
            flags.append("short_extract")
    meta = {
        "title": " ".join("".join(p.title).split()),
        "description": p.meta.get("description", ""),
        "og_title": p.meta.get("og:title", ""),
        "h1": " | ".join(x for x in (" ".join(s.split()) for s in "".join(p.h1).split("\n")) if x),
        "lang": p.lang,
        "canonical": p.canonical,
        "robots": p.meta.get("robots", ""),
    }
    return {
        "text": text,
        "meta": meta,
        "hash": sha256(text),
        "meta_hash": sha256("\n".join(f"{k}={meta[k]}" for k in sorted(meta) if k != "canonical")),
        "chars": len(text),
        "flags": flags,
        "links": p.links,
    }


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def decode(body: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    enc = m.group(1) if m else "utf-8"
    try:
        return body.decode(enc, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")
