"""Build the lookup page (docs/index.html) as one self-contained HTML string.

The page answers one question: pick a slide, then see where its figures come
from. It uses inline CSS and JS only and makes no outside requests. The same
data always gives the same bytes.

render_page(data) reads a dict with these keys. Every key is optional.
  title, company, command   text for the header and the footer
  counts                    numbers for the one-line summary
  decks                     decks, each with slides, queries and dependency nodes
                            (a node with "repeat": true was already drawn earlier in the same query)
  names                     the reverse lookup: a name and the slide ids that use it
"""
from __future__ import annotations

import html
from collections.abc import Iterator

__all__ = ["COLOR_PAIRS", "render_page"]

DEFAULT_TITLE = "Where each slide's figures come from"
DEFAULT_COMMAND = "python -m lineage_check --page docs/index.html"
INTRO = (
    "Rename or delete a column or measure in the model and some slides break. "
    "Pick a slide to see exactly what it depends on."
)
MAX_DEPTH = 12  # how many levels of "uses" are drawn
KIND_BADGES = {"measure": "MEASURE", "column": "COLUMN", "table": "TABLE"}
NAME_GROUPS = (("table", "Tables"), ("column", "Columns"), ("measure", "Measures"))
COUNT_WORDS = (
    ("tables", "table", "tables"),
    ("columns", "column", "columns"),
    ("measures", "measure", "measures"),
    ("queries", "query", "queries"),
    ("slides", "slide", "slides"),
)

# Every colour on the page. The CSS variables are made from this table.
# "line" only draws thin dividers. It carries no text, so it is not in a pair.
PALETTE = {
    "page": "#f3f5f8",
    "card": "#ffffff",
    "line": "#d5dce4",
    "ink": "#1b2733",
    "muted": "#4a5866",
    "link": "#0b4f9c",
    "btn": "#0b4f9c",
    "btn-ink": "#ffffff",
    "btn-hover": "#073a73",
    "btn-off": "#e4e8ed",
    "btn-off-ink": "#4f5b68",
    "border": "#5a6877",
    "focus": "#0b1f3a",
    "code": "#eef1f5",
    "code-ink": "#1b2733",
    "skip": "#0b1f3a",
    "skip-ink": "#ffffff",
    "measure": "#ece4f7",
    "measure-ink": "#4b2a7b",
    "column": "#ddf3ea",
    "column-ink": "#0a5a45",
    "table": "#fbe9d0",
    "table-ink": "#7a3f00",
    "other": "#e4e8ed",
    "other-ink": "#34414e",
}

# Each text/background pair the page uses: (foreground, background, label).
# The tests check that every pair is at least 4.5 to 1 (WCAG AA).
_PAIR_NAMES = (
    ("ink", "page", "body text and headings on the page"),
    ("ink", "card", "body text and headings on a card"),
    ("muted", "page", "small grey text on the page"),
    ("muted", "card", "small grey text on a card"),
    ("link", "card", "links and summaries on a card"),
    ("btn-ink", "btn", "button text"),
    ("btn-ink", "btn-hover", "button text under the pointer"),
    ("btn-off-ink", "btn-off", "button text at the first or last slide"),
    ("border", "card", "outline of selects and buttons on a card"),
    ("focus", "card", "focus ring on a card"),
    ("focus", "page", "focus ring on the page"),
    ("code-ink", "code", "code text on a code background"),
    ("skip-ink", "skip", "skip link text"),
    ("measure-ink", "measure", "MEASURE badge"),
    ("column-ink", "column", "COLUMN badge"),
    ("table-ink", "table", "TABLE badge"),
    ("other-ink", "other", "badge for any other kind of name"),
)
COLOR_PAIRS = [(PALETTE[fore], PALETTE[back], label) for fore, back, label in _PAIR_NAMES]


# ---------------------------------------------------------------- small helpers


def _plain(value: object) -> str:
    """Make any value into text with LF line ends. None becomes empty text."""
    text = "" if value is None else str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _text(value: object) -> str:
    """Escape a value for use between tags."""
    return html.escape(_plain(value), quote=False)


def _attr(value: object) -> str:
    """Escape a value for use inside a double-quoted attribute."""
    return html.escape(_plain(value), quote=True)


def _code(value: object) -> str:
    return "<code>{}</code>".format(_text(value))


def _count(number: int, one: str, many: str) -> str:
    """Give '1 slide' or '3 slides'."""
    return "{} {}".format(number, one if number == 1 else many)


def _place(path: object, line: object) -> str:
    """Give 'reports/x.py:12', or only the path when the line is not known."""
    if line is None or line == "":
        return _plain(path)
    return "{}:{}".format(_plain(path), line)


def _label_of(item: dict) -> str:
    return _plain(item.get("label") or item.get("name") or "(unnamed)")


def _breaks_sentence(number: int) -> str:
    if number == 0:
        return "No slides break if this name changes."
    if number == 1:
        return "1 slide breaks if this name changes."
    return "{} slides break if this name changes.".format(number)


def _counts_line(counts: dict) -> str:
    """Give '6 tables, 37 columns, ...' from the numbers that are present."""
    parts = []
    for key, one, many in COUNT_WORDS:
        value = counts.get(key)
        if isinstance(value, int):
            parts.append(_count(value, one, many))
    return ", ".join(parts)


# ----------------------------------------------------------------- reading data


def _collect(data: dict) -> list[tuple[str, list[dict]]]:
    """Group the slides by deck, in the order of the data. Empty decks are left out."""
    groups = []
    total = 0
    for deck in data.get("decks") or []:
        slides = deck.get("slides") or []
        deck_name = deck.get("name") or "Deck"
        entries = []
        for position, slide in enumerate(slides, start=1):
            total += 1
            number = slide.get("number") or position
            entries.append(
                {
                    "id": slide.get("id") or "slide-{}".format(total),
                    "number": number,
                    "title": slide.get("title") or "Slide {}".format(number),
                    "deck": deck_name,
                    "deck_size": len(slides),
                    "slide": slide,
                }
            )
        if entries:
            groups.append((deck_name, entries))
    return groups


def _walk(nodes: list | None, depth: int = 0) -> Iterator[dict]:
    """Yield every node in a tree, each parent before its children."""
    for node in nodes or []:
        yield node
        if depth < MAX_DEPTH:
            yield from _walk(node.get("uses"), depth + 1)


def _node_key(node: dict) -> tuple[str, str, str]:
    """Two nodes with the same key are the same thing in the model."""
    return (
        _plain(node.get("kind")),
        _plain(node.get("table")),
        _plain(node.get("name") or node.get("label")),
    )


def _summary_line(queries: list[dict]) -> str:
    """Say how many different measures, columns and tables a slide depends on.

    A table counts when a query names it, and also when a column it reaches lives in it.
    """
    if not queries:
        return "This slide does not ask the model for anything."
    seen = {}
    tables = set()
    for query in queries:
        for node in _walk(query.get("asks")):
            seen[_node_key(node)] = node.get("kind")
            if node.get("kind") == "table":
                tables.add(_plain(node.get("name") or node.get("label")))
            elif node.get("kind") == "column" and node.get("table"):
                tables.add(_plain(node["table"]))
    found = list(seen.values())
    return "This slide depends on {}, {} and {}.".format(
        _count(found.count("measure"), "measure", "measures"),
        _count(found.count("column"), "column", "columns"),
        _count(len(tables), "table", "tables"),
    )


# ----------------------------------------------------------------- page pieces


def _dax_block(dax: object, label: str) -> str:
    """Show code in a box that scrolls sideways and can be reached by keyboard."""
    return '<pre tabindex="0" role="region" aria-label="{}"><code>{}</code></pre>'.format(
        _attr(label), _text(dax)
    )


def _source_line(node: dict) -> str:
    """Say which table and which base file a column or table is loaded from."""
    table = node.get("table") if node.get("kind") == "column" else None
    source = node.get("source_file")
    if table and source:
        text = "Table {}, loaded from {}".format(_code(table), _code(source))
    elif table:
        text = "Table {}".format(_code(table))
    elif source:
        text = "Loaded from {}".format(_code(source))
    else:
        text = ""
    detail = []
    if node.get("source_column"):
        detail.append("column " + _code(node["source_column"]))
    if node.get("data_type"):
        detail.append(_text(node["data_type"]))
    if detail:
        text = (text + " (" + ", ".join(detail) + ")").strip()
    return '<p class="meta">{}.</p>'.format(text) if text else ""


def _node_html(node: dict, depth: int) -> str:
    """One name in the tree: badge, label, DAX, where it is defined, and what it uses."""
    kind = node.get("kind")
    label = _label_of(node)
    badge = '<span class="badge badge-{}">{}</span>'.format(
        kind if kind in KIND_BADGES else "other", KIND_BADGES.get(kind, "NAME")
    )
    parts = [
        '<li class="node">',
        '<div class="node-head">{} <code class="label">{}</code></div>'.format(badge, _text(label)),
    ]
    if node.get("repeat"):
        parts.append('<p class="meta">Shown above.</p>')
        parts.append("</li>")
        return "\n".join(parts)
    if node.get("model_file"):
        place = _place(node["model_file"], node.get("model_line"))
        parts.append('<p class="meta">Defined at {}.</p>'.format(_code(place)))
    source = _source_line(node)
    if source:
        parts.append(source)
    if node.get("dax"):
        parts.append(
            "<details><summary>Show the DAX</summary>{}</details>".format(
                _dax_block(node["dax"], "DAX of " + label)
            )
        )
    children = node.get("uses") or []
    if children and depth >= MAX_DEPTH:
        parts.append('<p class="meta">More levels are not shown.</p>')
    elif children:
        parts.append('<p class="uses-label">Uses</p>')
        parts.append(_tree_html(children, depth + 1))
    parts.append("</li>")
    return "\n".join(parts)


def _tree_html(nodes: list[dict], depth: int) -> str:
    items = [_node_html(node, depth) for node in nodes]
    return '<ul class="tree">\n' + "\n".join(items) + "\n</ul>"


def _query_html(query: dict, number: int) -> str:
    """One query block: name, where it is written, its DAX, and what it asks for."""
    name = _plain(query.get("name") or "query {}".format(number))
    where = ""
    if query.get("script"):
        where = "Written at " + _code(_place(query["script"], query.get("line")))
    if query.get("call_line") is not None:
        where += (", called" if where else "Called") + " at line " + _text(query["call_line"])
    parts = ['<div class="query">', "<h3>Query {}</h3>".format(_code(name))]
    if where:
        parts.append('<p class="meta">{}.</p>'.format(where))
    if query.get("dax"):
        parts.append(
            "<details><summary>Show the DAX this script sends</summary>{}</details>".format(
                _dax_block(query["dax"], "DAX sent by query " + name)
            )
        )
    parts.append("<h4>Asks the model for</h4>")
    asks = query.get("asks") or []
    if asks:
        parts.append(_tree_html(asks, 0))
    else:
        parts.append('<p class="meta">No model names found in this query.</p>')
    parts.append("</div>")
    return "\n".join(parts)


def _built_by(slide: dict) -> str:
    if not slide.get("script"):
        return ""
    text = "Built by " + _code(_place(slide["script"], slide.get("line")))
    if slide.get("function"):
        text += " in function " + _code(slide["function"])
    return '<p class="built">{}.</p>'.format(text)


def _slide_html(entry: dict, index: int) -> str:
    """The detail card for one slide. Without JavaScript every card is shown."""
    slide = entry["slide"]
    queries = slide.get("queries") or []
    heading = "heading_{}".format(index)
    announce = "Showing slide {} of {} in {}: {}".format(
        entry["number"], entry["deck_size"], entry["deck"], entry["title"]
    )
    parts = [
        '<section class="slide" id="{}" tabindex="-1" aria-labelledby="{}" data-announce="{}">'.format(
            _attr(entry["id"]), heading, _attr(announce)
        ),
        '<p class="eyebrow">{}, slide {} of {}</p>'.format(
            _text(entry["deck"]), _text(entry["number"]), entry["deck_size"]
        ),
        '<h2 id="{}">{}</h2>'.format(heading, _text(entry["title"])),
    ]
    built = _built_by(slide)
    if built:
        parts.append(built)
    parts.append('<p class="summary">{}</p>'.format(_summary_line(queries)))
    for number, query in enumerate(queries, start=1):
        parts.append(_query_html(query, number))
    parts.append("</section>")
    return "\n".join(parts)


def _picker_html(groups: list[tuple[str, list[dict]]]) -> str:
    parts = ['<label for="slide-picker">Pick a slide</label>', '<select id="slide-picker">']
    for deck_name, entries in groups:
        parts.append('<optgroup label="{}">'.format(_attr(deck_name)))
        for entry in entries:
            parts.append(
                '<option value="{}">{}. {}</option>'.format(
                    _attr(entry["id"]), _text(entry["number"]), _text(entry["title"])
                )
            )
        parts.append("</optgroup>")
    parts.append("</select>")
    return "\n".join(parts)


def _answer_html(answer_id: str, item: dict, titles: dict) -> str:
    """The slides that use one name. Slide ids that are not in the page are skipped."""
    wanted = [slide_id for slide_id in item.get("slides") or [] if slide_id in titles]
    found = list(dict.fromkeys(wanted))  # each slide once, in the order given
    sentence = _breaks_sentence(len(found))
    announce = "{}: {}".format(_label_of(item), sentence)
    parts = [
        '<div class="name-result" id="{}" data-announce="{}">'.format(answer_id, _attr(announce)),
        '<p class="summary">{}</p>'.format(sentence),
    ]
    if found:
        parts.append('<ul class="links">')
        for slide_id in found:
            parts.append('<li><a href="#{}">{}</a></li>'.format(_attr(slide_id), _text(titles[slide_id])))
        parts.append("</ul>")
    parts.append("</div>")
    return "\n".join(parts)


def _names_html(names: list[dict] | None, titles: dict) -> str:
    """The 'Or start from a name' control. It is left out when there are no names."""
    shown_kinds = dict(NAME_GROUPS)
    names = [item for item in names or [] if item.get("kind") in shown_kinds]
    if not names:
        return ""
    options = ['<option value="">Choose a table, column or measure</option>']
    answers = []
    for kind, heading in NAME_GROUPS:
        group = [item for item in names if item.get("kind") == kind]
        if not group:
            continue
        options.append('<optgroup label="{}">'.format(heading))
        for item in group:
            answer_id = "by_name_{}".format(len(answers))
            options.append('<option value="{}">{}</option>'.format(answer_id, _text(_label_of(item))))
            answers.append(_answer_html(answer_id, item, titles))
        options.append("</optgroup>")
    parts = [
        '<div class="field by-name">',
        '<label for="name-picker">Or start from a name</label>',
        '<select id="name-picker">',
    ]
    return "\n".join(parts + options + ["</select>"] + answers + ["</div>"])


def _controls_html(groups: list[tuple[str, list[dict]]], names_block: str) -> str:
    """The pickers. They are hidden until JavaScript runs, because they need it."""
    parts = [
        '<div class="panel js-only">',
        '<div class="pick-row">',
        '<div class="field">',
        _picker_html(groups),
        "</div>",
        '<div class="steps">',
        '<button type="button" id="prev-slide">Previous</button>',
        '<button type="button" id="next-slide">Next</button>',
        "</div>",
        "</div>",
    ]
    if names_block:
        parts.append(names_block)
    parts.append("</div>")
    return "\n".join(parts)


def _toc_html(groups: list[tuple[str, list[dict]]]) -> str:
    """A list of links, shown only when JavaScript is off."""
    parts = ['<nav class="toc no-js-only" aria-label="Slides on this page">', "<h2>Slides on this page</h2>"]
    for deck_name, entries in groups:
        parts.append("<h3>{}</h3>".format(_text(deck_name)))
        parts.append('<ul class="links">')
        for entry in entries:
            parts.append(
                '<li><a href="#{}">{}. {}</a></li>'.format(
                    _attr(entry["id"]), _text(entry["number"]), _text(entry["title"])
                )
            )
        parts.append("</ul>")
    parts.append("</nav>")
    return "\n".join(parts)


def _main_html(data: dict, groups: list[tuple[str, list[dict]]], entries: list[dict]) -> str:
    if not entries:
        return '<p class="empty">No slides found.</p>'
    titles = {
        entry["id"]: "{} {}: {}".format(entry["deck"], entry["number"], entry["title"])
        for entry in entries
    }
    parts = [
        '<p id="live-status" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></p>',
        _controls_html(groups, _names_html(data.get("names"), titles)),
        _toc_html(groups),
        '<div id="slides" tabindex="-1">',
    ]
    parts.extend(_slide_html(entry, index) for index, entry in enumerate(entries))
    parts.append("</div>")
    return "\n".join(parts)


def _header_html(data: dict, title: str) -> str:
    parts = ['<header class="top">']
    if data.get("company"):
        parts.append('<p class="company">{}</p>'.format(_text(data["company"])))
    parts.append("<h1>{}</h1>".format(_text(title)))
    parts.append('<p class="intro">{}</p>'.format(INTRO))
    counts = _counts_line(data.get("counts") or {})
    if counts:
        parts.append('<p class="counts">{}</p>'.format(counts))
    parts.append("</header>")
    return "\n".join(parts)


def _footer_html(data: dict) -> str:
    command = data.get("command") or DEFAULT_COMMAND
    return (
        "<footer><p>Made by {} from the model and report scripts in this repository. "
        "All names and figures are invented.</p></footer>"
    ).format(_code(command))


def _root_css() -> str:
    """The colour variables, made from PALETTE so the CSS and COLOR_PAIRS agree."""
    lines = ["  --{}: {};".format(name, value) for name, value in PALETTE.items()]
    return ":root {\n  color-scheme: light;\n" + "\n".join(lines) + "\n}\n"


def _head_html(title: str) -> str:
    return "\n".join(
        [
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="color-scheme" content="light">',
            "<title>{}</title>".format(_text(title)),
            "<style>",
            _root_css() + CSS,
            "</style>",
            "</head>",
        ]
    )


def render_page(data: dict) -> str:
    """Return the whole lookup page as one HTML string."""
    data = data or {}
    title = data.get("title") or DEFAULT_TITLE
    groups = _collect(data)
    entries = [entry for _, group in groups for entry in group]
    parts = ["<!DOCTYPE html>", '<html lang="en">', _head_html(title), "<body>"]
    if entries:
        parts.append('<a class="skip" id="skip-link" href="#slides">Skip to the slide</a>')
    parts.append('<div class="page">')
    parts.append(_header_html(data, title))
    parts.append("<main>")
    parts.append(_main_html(data, groups, entries))
    parts.append("</main>")
    parts.append(_footer_html(data))
    parts.append("</div>")
    if entries:
        parts.append("<script>\n" + SCRIPT + "</script>")
    parts.extend(["</body>", "</html>", ""])
    return "\n".join(parts)


# ------------------------------------------------------- style sheet and script
# Plain text. No data is ever put into these two blocks.

CSS = """\
*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }
/* Long names wrap instead of pushing the page wider. Old browsers keep the first line. */
body {
  margin: 0;
  background: var(--page);
  color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  font-size: 1rem;
  line-height: 1.55;
  overflow-wrap: break-word;
  overflow-wrap: anywhere;
}
code, pre {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  font-size: 0.9375rem;
}
p { margin: 0 0 0.75rem; }
h1, h2, h3, h4 { margin: 0; line-height: 1.3; }
a { color: var(--link); text-decoration: underline; text-underline-offset: 0.15em; }
:focus-visible { outline: 3px solid var(--focus); outline-offset: 2px; }

.page { max-width: 56rem; margin: 0 auto; padding: 1rem; }
.sr-only {
  position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}
.skip {
  position: absolute; top: -6rem; left: 0.5rem; z-index: 10;
  display: flex; align-items: center; min-height: 44px; padding: 0.5rem 1rem;
  color: var(--skip-ink); background: var(--skip);
  border-radius: 0.5rem; font-weight: 600; text-decoration: none;
}
.skip:focus { top: 0.5rem; }

.top { padding: 0.5rem 0 0.75rem; }
.company { margin: 0; color: var(--muted); font-weight: 600; }
h1 { margin: 0.15rem 0 0.75rem; font-size: 1.625rem; }
.intro { max-width: 42rem; }
.counts { margin: 0 0 0.5rem; color: var(--muted); font-size: 0.9375rem; }

.panel, .toc, .slide, .empty {
  margin: 0 0 1rem; padding: 1rem;
  background: var(--card); border: 1px solid var(--line); border-radius: 0.75rem;
}
.slide { scroll-margin-top: 0.5rem; }

label { display: block; margin: 0 0 0.35rem; font-weight: 600; }
select {
  display: block; width: 100%; min-height: 48px; padding: 0.5rem 0.75rem;
  font: inherit; color: var(--ink); background: var(--card);
  border: 2px solid var(--border); border-radius: 0.5rem;
}
.field { margin: 0; }
.pick-row .field { margin-bottom: 0.75rem; }
.steps { display: flex; gap: 0.75rem; }
button {
  flex: 1 1 0; min-height: 44px; padding: 0.5rem 1rem;
  font: inherit; font-weight: 600; color: var(--btn-ink); background: var(--btn);
  border: 2px solid var(--btn); border-radius: 0.5rem;
}
button:hover { background: var(--btn-hover); border-color: var(--btn-hover); }
button[aria-disabled="true"] {
  color: var(--btn-off-ink); background: var(--btn-off); border: 2px dashed var(--border);
}
.by-name { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid var(--line); }
.name-result { display: none; margin-top: 1rem; }
.name-result.on { display: block; }

.js-only { display: none; }
html.js .js-only { display: block; }
html.js .no-js-only { display: none; }
html.js .slide { display: none; }
html.js .slide.current { display: block; }

.toc h2 { font-size: 1.125rem; }
.toc h3 { margin: 0.75rem 0 0; font-size: 1rem; }
.links { margin: 0; padding: 0; list-style: none; }
.links a { display: flex; align-items: center; min-height: 44px; padding: 0.35rem 0; }

.eyebrow { margin: 0; color: var(--muted); font-size: 0.9375rem; }
.slide h2 { margin: 0.1rem 0 0.75rem; font-size: 1.375rem; }
.summary { font-weight: 600; }
.query { margin: 1.25rem 0 0; padding-top: 1rem; border-top: 1px solid var(--line); }
.query h3 { margin: 0 0 0.25rem; font-size: 1.0625rem; }
.query h4 { margin: 1rem 0 0; font-size: 1rem; }

details { margin: 0.25rem 0; }
summary { min-height: 44px; padding: 0.6rem 0; color: var(--link); font-weight: 600; }
summary:hover { text-decoration: underline; }
code {
  padding: 0.05rem 0.25rem; background: var(--code); color: var(--code-ink);
  border-radius: 0.25rem;
}
pre {
  margin: 0.25rem 0 0.75rem; padding: 0.75rem; max-width: 100%; overflow-x: auto;
  background: var(--code); color: var(--code-ink);
  border: 1px solid var(--line); border-radius: 0.5rem; line-height: 1.5;
}
pre code { padding: 0; background: none; }

.tree, .tree ul { margin: 0; padding: 0; list-style: none; }
.tree ul { margin: 0.25rem 0 0; padding-left: 0.6rem; border-left: 3px solid var(--line); }
.node { margin: 0.75rem 0 0; }
.node-head { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
.label { font-weight: 600; }
.meta { margin: 0.25rem 0 0; color: var(--muted); font-size: 0.9375rem; }
.uses-label { margin: 0.5rem 0 0; color: var(--muted); font-size: 0.9375rem; font-weight: 600; }
.badge {
  display: inline-block; padding: 0.1rem 0.5rem; border-radius: 0.25rem;
  font-size: 0.875rem; font-weight: 700; letter-spacing: 0.03em; line-height: 1.5;
}
.badge-measure { color: var(--measure-ink); background: var(--measure); }
.badge-column { color: var(--column-ink); background: var(--column); }
.badge-table { color: var(--table-ink); background: var(--table); }
.badge-other { color: var(--other-ink); background: var(--other); }

footer { margin: 1rem 0 0; padding: 1rem 0 1.5rem; border-top: 1px solid var(--line); }
footer p { margin: 0; color: var(--muted); font-size: 0.9375rem; }

@media (min-width: 40rem) {
  .page { padding: 1.5rem; }
  h1 { font-size: 2rem; }
  .panel, .toc, .slide, .empty { padding: 1.5rem; }
  .tree ul { margin-left: 0.25rem; padding-left: 1rem; }
  .pick-row { display: flex; align-items: flex-end; gap: 1rem; }
  .pick-row .field { flex: 1 1 0; min-width: 0; margin-bottom: 0; }
  button { flex: 0 0 auto; min-width: 8rem; }
}

@media (prefers-reduced-motion: reduce) {
  * { animation: none !important; transition: none !important; scroll-behavior: auto !important; }
}
"""

SCRIPT = """\
(function () {
  var picker = document.getElementById('slide-picker');
  var cards = document.querySelectorAll('#slides .slide');
  var prev = document.getElementById('prev-slide');
  var next = document.getElementById('next-slide');
  var live = document.getElementById('live-status');
  var names = document.getElementById('name-picker');
  var skip = document.getElementById('skip-link');
  var now = -1;
  if (!picker || !prev || !next || !live || !cards.length) { return; }

  function find(id) {
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].id === id) { return i; }
    }
    return -1;
  }

  function show(i, byUser) {
    if (i < 0 || i >= cards.length || i === now) { return; }
    if (now >= 0) { cards[now].classList.remove('current'); }
    now = i;
    cards[i].classList.add('current');
    picker.value = cards[i].id;
    prev.setAttribute('aria-disabled', String(i === 0));
    next.setAttribute('aria-disabled', String(i === cards.length - 1));
    if (!byUser) { return; }
    live.textContent = cards[i].getAttribute('data-announce');
    try { history.replaceState(null, '', '#' + cards[i].id); }
    catch (err) { location.hash = cards[i].id; }
  }

  show(Math.max(find(location.hash.slice(1)), 0), false);
  document.documentElement.classList.add('js');
  picker.addEventListener('change', function () { show(find(picker.value), true); });
  prev.addEventListener('click', function () { show(now - 1, true); });
  next.addEventListener('click', function () { show(now + 1, true); });
  window.addEventListener('hashchange', function () {
    var i = find(location.hash.slice(1));
    if (i >= 0 && i !== now) { show(i, true); cards[i].focus(); }
  });
  if (skip) {
    skip.addEventListener('click', function (e) { e.preventDefault(); cards[now].focus(); });
  }
  if (names) {
    names.addEventListener('change', function () {
      var shown = document.querySelector('.name-result.on');
      var hit = document.getElementById(names.value);
      if (shown) { shown.classList.remove('on'); }
      if (hit) { hit.classList.add('on'); live.textContent = hit.getAttribute('data-announce'); }
    });
  }
})();
"""
