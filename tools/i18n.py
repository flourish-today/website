#!/usr/bin/env python3
"""Builds the Beeswax site's translated pages from the English ones.

The English pages in beeswax/ are the only source. Each language's translations live in
i18n/<code>.txt as pairs of lines: "en: <English>" then "<code>: <translation>", where "=" keeps the English. A translation
replaces one block of text (a heading, a paragraph, a list item, a link) with its inline markup.

  python3 tools/i18n.py extract es   adds the English text that has no Spanish yet to i18n/es.txt
  python3 tools/i18n.py build        writes every language's pages and the files that list them
  python3 tools/i18n.py check        fails if a build would change anything (stale or missing text)
"""
import hashlib
import html
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from posixpath import dirname, join, normpath

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "beeswax"
ORIGIN = "https://beeswax.getflourish.org"

# (path code, BCP 47 tag, own name, direction, Accept-Language tags that pick it)
LANGUAGES = [
    ("de", "de", "Deutsch", "ltr", ["de"]),
    ("es", "es", "Español", "ltr", ["es"]),
    ("fr", "fr", "Français", "ltr", ["fr"]),
    ("it", "it", "Italiano", "ltr", ["it"]),
    ("nl", "nl", "Nederlands", "ltr", ["nl"]),
    ("pl", "pl", "Polski", "ltr", ["pl"]),
    ("pt-br", "pt-BR", "Português (Brasil)", "ltr", ["pt"]),
    ("ja", "ja", "日本語", "ltr", ["ja"]),
    ("zh-hant", "zh-Hant", "繁體中文", "ltr", ["zh-hant", "zh-tw", "zh-hk", "zh-mo"]),
    ("hi", "hi", "हिन्दी", "ltr", ["hi"]),
    ("ar", "ar", "العربية", "rtl", ["ar"]),
]
# English page file, its address. The blog stays English only.
PAGES = [
    ("index.html", "/"),
    ("features/index.html", "/features/"),
    ("setup/index.html", "/setup/"),
    ("faq/index.html", "/faq/"),
    ("privacy/index.html", "/privacy/"),
    ("privacy-policy/index.html", "/privacy-policy/"),
    ("monero/index.html", "/monero/"),
    ("license/index.html", "/license/"),
    ("404.html", None),
]
PAGE_PATHS = {path for _, path in PAGES if path}
# Text that only appears on translated pages, so it's never found in the English ones.
UI = ["Language", "Human-written", "Translated"]

# Rounded heading fonts in Fredoka's style for the scripts it lacks, trimmed to the characters each language's
# pages use. Fetched from Google Fonts when the text needs a character the kept file lacks; visitors never contact Google.
# (family, weight of the file, replaces Fredoka entirely): Polish does, so a word never mixes two fonts.
DISPLAY_FONTS = {
    "pl": ("Baloo 2", 700, True),
    "hi": ("Baloo 2", 700, False),
    "ar": ("Baloo Bhaijaan 2", 700, False),
    "ja": ("M PLUS Rounded 1c", 800, False),
    "zh-hant": ("Huninn", 400, False),
}
FONTS_RECORD = ROOT / "i18n" / "fonts.json"
# Google Fonts sends woff2 only to browsers it recognises
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SKIP = {"script", "style", "svg", "pre", "code", "template", "head"}
TEXT_ATTRS = {"alt", "aria-label", "title", "placeholder"}
META_TEXT = {"description", "og:title", "og:description", "og:image:alt"}
VERBATIM = {"code", "kbd", "pre"}  # must come through a translation unchanged


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def has_words(s):
    """Letters or a number: a number alone can need words in some languages (German "Eine", not "1")."""
    return any(unicodedata.category(c)[0] in "LN" for c in html.unescape(re.sub(r"<[^>]*>", "", s)))


class Node:
    def __init__(self, tag, attrs, start, inner, parent):
        self.tag, self.attrs, self.start, self.inner, self.parent = tag, dict(attrs), start, inner, parent
        self.end = inner  # where the inner HTML ends
        self.children, self.text = [], False


class Tree(HTMLParser):
    """Element tree with source offsets, so text can be swapped without touching anything else."""

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.root = Node("#root", [], 0, 0, None)
        self.open = [self.root]
        self.feed(source)
        self.close()
        if len(self.open) != 1:
            raise SystemExit(f"unclosed <{self.open[-1].tag}>")

    def all(self):
        todo = [self.root]
        while todo:
            node = todo.pop()
            todo += node.children
            yield node

    def at(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self.at()
        node = Node(tag, attrs, start, start + len(self.get_starttag_text()), self.open[-1])
        self.open[-1].children.append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_startendtag(self, tag, attrs):
        start = self.at()
        self.open[-1].children.append(Node(tag, attrs, start, start + len(self.get_starttag_text()), self.open[-1]))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if tag not in (n.tag for n in self.open[1:]):
            raise SystemExit(f"stray </{tag}> at line {self.getpos()[0]}")
        while True:
            node = self.open.pop()
            node.end = self.at()
            if node.tag == tag:
                break

    def handle_data(self, data):
        if data.strip():
            self.open[-1].text = True

    def handle_entityref(self, name):
        self.open[-1].text = True

    handle_charref = handle_entityref


def skipped(node):
    return (node.tag in SKIP or node.attrs.get("translate") == "no" or node.attrs.get("aria-hidden") == "true"
            or "langs" in node.attrs.get("class", "").split())


def units(source):
    """Every piece of translatable text in a page: (start, end, English, kind)."""
    tree = Tree(source)
    found = []

    def attrs(node):
        for name in TEXT_ATTRS & node.attrs.keys():
            found.append(("attr", node, name))
        if node.tag == "meta" and (node.attrs.get("name") in META_TEXT or node.attrs.get("property") in META_TEXT):
            found.append(("attr", node, "content"))

    def walk(node):
        for child in node.children:
            if child.tag == "head":
                for c in child.children:
                    if c.tag == "title":
                        found.append(("inner", c, None))
                    attrs(c)
                continue
            if skipped(child):
                continue
            attrs(child)
            if child.text:
                found.append(("inner", child, None))
            else:
                walk(child)

    walk(tree.root)
    out = []
    for kind, node, name in sorted(found, key=lambda f: f[1].start):
        if kind == "inner":
            text = source[node.inner:node.end]
            out.append((node.inner, node.end, norm(text), "html"))
        else:
            raw = node.attrs[name]
            if raw is None:
                continue
            tag_src = source[node.start:node.inner]
            m = re.search(r'\s%s="([^"]*)"' % re.escape(name), tag_src)
            if not m:
                raise SystemExit(f"can't find {name}= in {tag_src}")
            out.append((node.start + m.start(1), node.start + m.end(1), norm(html.unescape(raw)), "attr"))
    return [u for u in out if has_words(u[2])]


def load(code):
    path = ROOT / "i18n" / f"{code}.txt"
    pairs, en = {}, None
    if not path.exists():
        return pairs
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.startswith("en: "):
            en = line[4:].strip()
        elif line.startswith(f"{code}: "):
            if en is None:
                raise SystemExit(f"{path.name}:{n}: translation without English")
            tr = line[len(code) + 2:].strip()
            pairs[en], en = (en if tr == "=" else tr or None), None
        elif line.strip() and not line.startswith("#"):
            raise SystemExit(f"{path.name}:{n}: expected 'en: ' or '{code}: '")
    return pairs


def tags(fragment):
    """Start tags with their attributes (text attributes left out), and the text inside code."""
    found, verbatim = Counter(), Counter()

    class P(HTMLParser):
        depth = 0
        buf = ""

        def handle_starttag(self, tag, attrs):
            found[(tag, tuple(sorted((k, v) for k, v in attrs if k not in TEXT_ATTRS)))] += 1
            if tag in VERBATIM:
                self.depth += 1

        def handle_endtag(self, tag):
            if tag in VERBATIM:
                self.depth -= 1
                if not self.depth:
                    verbatim[self.buf] += 1
                    self.buf = ""

        def handle_data(self, data):
            if self.depth:
                self.buf += data

    P(convert_charrefs=True).feed(fragment)
    return found, verbatim


def check_pair(en, tr):
    if tags(en) != tags(tr):
        a, b = tags(en), tags(tr)
        return f"markup differs: English has {dict((a[0] - b[0]) + (a[1] - b[1]))}, translation has {dict((b[0] - a[0]) + (b[1] - a[1]))}"
    return None


def localize_links(page, path, code):
    """Point links to translated pages at this language, and relative addresses at the site root."""
    here = dirname(path or "/")

    def fix(m):
        attr, value = m.group(1), m.group(2)
        if value.startswith(("#", "http:", "https:", "mailto:", "data:", "//")):
            return m.group(0)
        if not value.startswith("/"):
            absolute = normpath(join(here, value))
            value = absolute + ("/" if value.endswith("/") and not absolute.endswith("/") else "")
        bare = re.split(r"[?#]", value)[0]
        if bare in PAGE_PATHS:
            value = f"/{code}{value}"
        # Each language has its own screenshots, made by Beeswax's screenshots.py; a picture it lacks stays English
        elif value.startswith("/screenshots/") and (SITE / "screenshots" / code / value.removeprefix("/screenshots/")).is_file():
            value = f"/screenshots/{code}/" + value.removeprefix("/screenshots/")
        return f'{attr}="{value}"'

    page = re.sub(r'\b(href|src)="([^"]*)"', fix, page)
    if path:
        page = page.replace(f'href="{ORIGIN}{path}"', f'href="{ORIGIN}/{code}{path}"')
        page = page.replace(f'content="{ORIGIN}{path}"', f'content="{ORIGIN}/{code}{path}"')
    return page


GLOBE = ('<svg viewBox="0 0 24 24" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">'
         '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="3.8" ry="9"/><path d="M3 12h18"/></g></svg>')
HUMAN = ('<svg viewBox="0 0 24 24" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">'
         '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/></g></svg>')
ROBOT = ('<svg viewBox="0 0 24 24" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
         '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4.5M1.5 13v3M22.5 13v3"/></g>'
         '<circle cx="12" cy="3.6" r="1.6" fill="currentColor"/><circle cx="9" cy="13.5" r="1.6" fill="currentColor"/>'
         '<circle cx="15" cy="13.5" r="1.6" fill="currentColor"/></svg>')


def menu(path, current, t):
    def link(code, tag, name, href):
        here = ' aria-current="page"' if code == current else ""
        return f'<li><a href="{href}" hreflang="{tag}" lang="{tag}"{here}>{name}</a></li>'

    others = "".join(link(c, tag, name, f"/{c}{path}") for c, tag, name, _, _ in LANGUAGES)
    # On translated pages, narrow screens show a robot and the language code in place of the globe
    badge = f'<span class="mt-pill">{ROBOT}<b>{current.split("-")[0].upper()}</b></span>' if current != "en" else ""
    return (f'<details class="langs"><summary aria-label="{t("Language")}" title="{t("Language")}">{GLOBE}{badge}</summary>'
            f'<div class="lang-menu card"><p>{HUMAN}{t("Human-written")}</p><ul>{link("en", "en", "English", path)}</ul>'
            f'<p>{ROBOT}{t("Translated")}</p><ul translate="no">{others}</ul></div></details>')


def alternates(path):
    lines = [f'<link rel="alternate" hreflang="en" href="{ORIGIN}{path}">']
    lines += [f'<link rel="alternate" hreflang="{tag}" href="{ORIGIN}/{c}{path}">' for c, tag, _, _, _ in LANGUAGES]
    lines.append(f'<link rel="alternate" hreflang="x-default" href="{ORIGIN}{path}">')
    return "\n".join(lines) + "\n"


def versioned(page):
    """Links style.css and site.js with the first 8 characters of their SHA-256, so browsers fetch new versions."""
    for name in ("style.css", "site.js"):
        digest = hashlib.sha256((SITE / name).read_bytes()).hexdigest()[:8]
        page = re.sub(r"/%s\?v=[0-9a-f]+" % re.escape(name), f"/{name}?v={digest}", page)
    return page


def with_blocks(page, path, current, t):
    """Adds or refreshes the language menu and the head's list of language versions."""
    page = versioned(page)
    page = re.sub(r'<link rel="alternate" hreflang="[^"]*" href="[^"]*">\n', "", page)
    page = re.sub(r'<details class="langs">.*?</details>\n?\s*', "", page, flags=re.S)
    if path is None:
        return page
    page = re.sub(r'(<link rel="canonical" href="[^"]*">\n)', lambda m: m.group(1) + alternates(path), page, count=1)
    page = re.sub(r'(<div class="acts">\n)(\s*)', lambda m: m.group(1) + m.group(2) + menu(path, current, t) + "\n" + m.group(2), page, count=1)
    return page


def kept_english(page, found, pairs, direction):
    """A card whose text all stays English (a legal text with no official translation) is marked as English."""
    marks = []
    for node in Tree(page).all():
        if "sheet" not in node.attrs.get("class", "").split():
            continue
        inside = [en for start, end, en, kind in found if node.inner <= start and end <= node.end]
        if inside and all(pairs.get(en) == en for en in inside):
            tag_src = page[node.start:node.inner]
            marks.append((node.start, node.inner, tag_src[:-1] + ' lang="en"' + (' dir="ltr"' if direction == "rtl" else "") + ">"))
    return marks


def translate(page, path, code, tag, direction, pairs, missing, bad):
    pieces, last = [], 0
    found = units(page)
    changes = kept_english(page, found, pairs, direction)
    for start, end, en, kind in found:
        tr = pairs.get(en)
        if tr is None:
            missing.setdefault(en, path)
            tr = en
        elif kind == "html" and (err := check_pair(en, tr)):
            bad.append(f"{code} {path}: {err}\n  en: {en}\n  {code}: {tr}")
        changes.append((start, end, html.escape(tr) if kind == "attr" else tr))
    for start, end, text in sorted(changes):
        pieces += [page[last:start], text]
        last = end
    page = "".join(pieces) + page[last:]
    # data-site-lang is for styles: a browser's translate button rewrites lang but leaves it alone
    page = page.replace('<html lang="en">', f'<html lang="{tag}" data-site-lang="{code}"' + (' dir="rtl"' if direction == "rtl" else "") + ">", 1)
    page = localize_links(page, path, code)
    t = lambda s: html.escape(pairs.get(s) or s)
    page = with_blocks(page, path, code, t)
    if path:
        note = f'<span class="mt-note">{ROBOT}<span>{t("Translated")}</span></span>'
        page = page.replace('<details class="langs">', note + '<details class="langs">', 1)
    return page


def worker_block():
    tags = {alias: c for c, _, _, _, aliases in LANGUAGES for alias in aliases}
    return ("// Generated by tools/i18n.py: the translated pages, and which browser language picks which copy.\n"
            f"const PAGES = new Set({sorted(PAGE_PATHS)!r});\n".replace("'", '"')
            + "const LANGUAGES = {" + ", ".join(f'"{k}": "{v}"' for k, v in tags.items()) + "};\n"
            "// End of generated part.\n")


def display_chars(code, whole):
    """The characters a language's pages use that its heading font must draw."""
    text = "".join(html.unescape(re.sub(r"<[^>]*>", "", t)) for t in load(code).values() if t)
    return "".join(sorted({c for c in text if not c.isspace() and (whole or ord(c) > 0xFF)}))


def fetch_font(family, weight, chars):
    url = "https://fonts.googleapis.com/css2?" + urllib.parse.urlencode({"family": f"{family}:wght@{weight}", "text": chars})
    get = lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": BROWSER}), timeout=30).read()
    sources = re.findall(r"url\((https://fonts\.gstatic\.com/[^)]+)\)", get(url).decode())
    if len(sources) != 1:
        raise SystemExit(f"{family}: expected one font file from Google Fonts, got {len(sources)}")
    data = get(sources[0])
    if not data.startswith(b"wOF2"):
        raise SystemExit(f"{family}: not a woff2 file")
    return data


def fonts(fetch):
    """Keeps each heading font covering its language's text; returns what's out of date when not fetching."""
    record = json.loads(FONTS_RECORD.read_text()) if FONTS_RECORD.exists() else {}
    stale = []
    for code, (family, weight, whole) in DISPLAY_FONTS.items():
        need, path, kept = display_chars(code, whole), SITE / "fonts" / f"display-{code}.woff2", record.get(code, {})
        if path.exists() and kept.get("family") == family and set(need) <= set(kept.get("chars", "")):
            continue
        if not fetch:
            stale.append(f"{code}: heading font lacks characters the text uses (run build)")
            continue
        path.write_bytes(fetch_font(family, weight, need))
        record[code] = {"family": family, "weight": weight, "chars": need}
        print(f"fetched {family} for {code}: {path.stat().st_size} bytes")
    if fetch:
        FONTS_RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return stale


def outputs():
    """Every file a build writes, with its content; and the problems found."""
    files, missing, bad = {}, {}, []
    english = lambda s: html.escape(s)
    for name, path in PAGES:
        src = (SITE / name).read_text()
        files[SITE / name] = with_blocks(src, path, "en", english)
    for code, tag, _, direction, _ in LANGUAGES:
        pairs = load(code)
        need = {}
        for name, path in PAGES:
            src = files[SITE / name]
            files[SITE / code / name] = translate(src, path, code, tag, direction, pairs, need, bad)
        for s in UI:
            if s not in pairs:
                need.setdefault(s, "(menu)")
        unused = set(pairs) - {u[2] for name, _ in PAGES for u in units(files[SITE / name])} - set(UI)
        for en in unused:
            bad.append(f"{code}: no longer on any page: {en}")
        if need:
            missing[code] = need
    routes = '{\n  "version": 1,\n  "include": ["/-/*", ' + ", ".join(f'"{p}"' for p in sorted(PAGE_PATHS)) + '],\n  "exclude": []\n}\n'
    files[SITE / "_routes.json"] = routes
    worker = (SITE / "_worker.js").read_text()
    files[SITE / "_worker.js"] = re.sub(r"// Generated by tools/i18n.py.*?// End of generated part.\n", lambda m: worker_block(), worker, flags=re.S)
    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    blog = re.findall(r"<loc>(" + re.escape(ORIGIN) + r"/blog/[^<]*)</loc>", (SITE / "sitemap.xml").read_text())
    for _, path in PAGES:
        if path:
            sitemap += [f"  <url>\n    <loc>{ORIGIN}{p}</loc>\n  </url>" for p in [path] + [f"/{c[0]}{path}" for c in LANGUAGES]]
    sitemap += [f"  <url>\n    <loc>{loc}</loc>\n  </url>" for loc in blog]
    files[SITE / "sitemap.xml"] = "\n".join(sitemap + ["</urlset>"]) + "\n"
    return files, missing, bad


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "extract" and len(sys.argv) == 3:
        code = sys.argv[2]
        files, missing, _ = outputs()
        listed = set(load(code))
        new = {en: path for en, path in missing.get(code, {}).items() if en not in listed}
        if new:
            with open(ROOT / "i18n" / f"{code}.txt", "a") as f:
                page = None
                for en, path in new.items():
                    if path != page:
                        f.write(f"\n# {path or '404'}\n")
                        page = path
                    f.write(f"en: {en}\n{code}: \n")
        print(f"{len(new)} added to i18n/{code}.txt")
        return
    if cmd not in ("build", "check"):
        raise SystemExit(__doc__)
    files, missing, bad = outputs()
    problems = bad + [f"{code}: no translation for {en!r} ({path})" for code, need in missing.items() for en, path in need.items()]
    changed = [p for p, content in files.items() if not p.exists() or p.read_text() != content]
    if cmd == "check":
        problems += fonts(fetch=False)
        if problems or changed:
            print("\n".join(problems + [f"out of date: {p.relative_to(ROOT)}" for p in changed]))
            raise SystemExit(1)
        return
    if problems:
        raise SystemExit("\n".join(problems))
    for p in changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(files[p])
    fonts(fetch=True)
    print(f"{len(changed)} files written")


if __name__ == "__main__":
    main()
