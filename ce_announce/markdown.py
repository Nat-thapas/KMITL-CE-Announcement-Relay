"""HTML (Quill editor output) to Discord-flavoured markdown.

Notes on how the CE website renders announcements, which this mirrors:

* Content is Quill HTML inside ``.ql-editor`` where ``<p>`` has no margin, so
  every ``<p>`` is exactly one line and an empty ``<p>`` (``<p><br></p>`` or
  ``<p>&nbsp;</p>``) is a blank line.
* Nested lists are flat ``<li class="ql-indent-N">`` elements.
* 1x1 spacer images are invisible; real images are numbered and replaced by an
  inline ``[Image N]`` marker, and collected for the Discord embed.

Discord's markdown differs from CommonMark in ways that matter here: a list
keeps swallowing lines until a blank line, only ``#``..``###`` headings exist,
``__x__`` is underline and masked links may not use a URL as their label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import Tag
from markdownify import ATX, MarkdownConverter, abstract_inline_conversion

from .images import Image, classify_image

_BLANK = " \t\r\n\xa0"
_QL_INDENT = re.compile(r"\bql-indent-(\d+)\b")
_INLINE_SPECIAL = re.compile(r"([\\*_~|`])")
# Things at the start of a line that Discord would treat as block markup.
_LINE_START_MARKUP = re.compile(r"^(\s*)(?:(?P<sym>#{1,3}\s|>|-\s|\+\s)|(?P<num>\d+)(?P<dot>[.)]\s))", re.M)
_URL_LIKE = re.compile(r"^(https?://|www\.)\S+$", re.I)
_MULTI_BLANK = re.compile(r"\n{3,}")
# Quill often splits formatting into neighbouring tags (<strong>a</strong><strong>b</strong>),
# giving "**a****b**", which Discord renders literally. Merge such runs.
_ADJACENT_RUNS = re.compile(r"(?<![\\*])\*\*\*\*(?!\*)|(?<![\\_])____(?!_)|(?<![\\~])~~~~(?!~)")
# An image marker plus the extra spaces convert_img put around it.
_MARKER_SPACING = re.compile(r"( *\\\[Image \d+(?:: [^\n]*?)?\\\]) +")
# Click-tracking wrappers: host -> query parameter holding the real URL.
_REDIRECTORS = {"l.facebook.com": "u", "lm.facebook.com": "u", "www.google.com": "q", "google.com": "q"}


def unwrap_redirect(href: str) -> str:
    parts = urlsplit(href)
    param = _REDIRECTORS.get(parts.netloc.lower())
    if param and parts.path in ("/l.php", "/url"):
        target = parse_qs(parts.query).get(param, [""])[0]
        if target.lower().startswith(("http://", "https://")):
            return target
    return href


_BLOCK_TAGS = ["p", "div", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"]


def _inline_markup(marker: str):
    """Like markdownify's inline conversion, but formatting wrapped around block
    content (e.g. <strong><table>…</table></strong>, which browsers tolerate) is
    dropped: Discord formatting cannot span lines."""
    convert = abstract_inline_conversion(lambda self: marker)

    def implementation(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if el.find(_BLOCK_TAGS):
            return text
        return convert(self, el, text, parent_tags)

    return implementation


@dataclass
class Converted:
    markdown: str
    images: list[Image] = field(default_factory=list)


class DiscordMarkdownConverter(MarkdownConverter):
    def __init__(self, base_url: str) -> None:
        # wrap=True (with no width) makes source newlines plain whitespace, as
        # in a browser; every converter that would wrap text is overridden.
        super().__init__(heading_style=ATX, bullets="-", strong_em_symbol="*", wrap=True, wrap_width=None)
        self.base_url = base_url
        self.images: list[Image] = []

    # -- text ---------------------------------------------------------------

    def escape(self, text: str, parent_tags: set[str]) -> str:
        if not text or "_noformat" in parent_tags:
            return text
        return _INLINE_SPECIAL.sub(r"\\\1", text)

    convert_b = convert_strong = _inline_markup("**")
    convert_i = convert_em = _inline_markup("*")
    convert_u = convert_ins = _inline_markup("__")
    convert_s = convert_del = convert_strike = _inline_markup("~~")

    def convert_a(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "_noformat" in parent_tags:
            return text
        href = str(el.get("href") or "").strip()
        label = text.strip()
        if not href or href.lower().startswith("javascript:"):
            return text
        href = unwrap_redirect(urljoin(self.base_url + "/", href)).replace(" ", "%20").replace(")", "%29")
        if not label:
            return ""
        plain_label = re.sub(r"\\(.)", r"\1", label)
        if plain_label == href:
            link = href
        elif _URL_LIKE.match(plain_label):
            # Discord does not render masked links whose label is a URL, so
            # show the URL readers see on the website.
            link = plain_label
        else:
            link = f"[{label.replace('[', '(').replace(']', ')')}]({href})"
        leading = text[: len(text) - len(text.lstrip())]
        trailing = text[len(text.rstrip()) :]
        return f"{leading}{link}{trailing}"

    def convert_br(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return " " if "_inline" in parent_tags else "\n"

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        image = classify_image(el, self.base_url, number=len(self.images) + 1)
        if isinstance(image, str):
            return self.escape(image, parent_tags)
        self.images.append(image)
        label = f"Image {image.number}: {image.alt}" if image.alt else f"Image {image.number}"
        # Spaces keep adjacent markers apart; paragraph/list stripping and
        # whitespace normalisation remove the extras.
        return f" \\[{self.escape(label, parent_tags)}\\] "

    # -- blocks -------------------------------------------------------------

    def convert_p(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "_inline" in parent_tags:
            return " " + text.strip(_BLANK) + " "
        if not text.strip(_BLANK):
            return "\n\n"  # an empty Quill line
        lines = [line.rstrip(_BLANK) for line in text.strip(" \t\r\n").split("\n")]
        body = _LINE_START_MARKUP.sub(_escape_line_start, "\n".join(lines))
        return f"\n{body}\n"

    convert_div = convert_p

    def convert_hN(self, n: int, el: Tag, text: str, parent_tags: set[str]) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        if "_inline" in parent_tags or not text:
            return text
        if n <= 3:
            return f"\n{'#' * n} {text}\n"
        return f"\n**{text}**\n"

    def convert_blockquote(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        text = text.strip("\n")
        if not text:
            return ""
        return "\n" + "\n".join(f"> {line}" for line in text.split("\n")) + "\n\n"

    def convert_hr(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return "\n\n"

    def convert_list(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "li" in parent_tags:  # real nested list (non-Quill HTML)
            return "\n" + text.rstrip("\n") + "\n"
        # Discord keeps adding lines to the last list item until a blank line.
        return "\n" + text.strip("\n") + "\n\n"

    convert_ul = convert_list
    convert_ol = convert_list

    def convert_li(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        text = text.strip(_BLANK)
        if not text:
            return ""
        # Quill nests with ql-indent-N on flat items; real nested <ul>/<ol>
        # are indented by the parent item's continuation indent instead.
        prefix = "  " * _li_indent(el) + _li_marker(el) + " "
        continuation = " " * len(prefix)
        text = text.replace("\n", "\n" + continuation)
        return f"{prefix}{text}\n"

    def convert_table(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return "\n" + text.strip("\n") + "\n\n"

    def convert_tr(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        cells = [c.strip() for c in text.split("\x1f") if c.strip()]
        return " | ".join(cells) + "\n" if cells else ""

    def convert_td(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return re.sub(r" {2,}", " ", text.strip()) + "\x1f"

    convert_th = convert_td

    def convert_thead(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        return text

    convert_tbody = convert_thead
    convert_tfoot = convert_thead


def _escape_line_start(match: re.Match[str]) -> str:
    # A backslash only escapes punctuation in Discord, so "1." becomes "1\.".
    if match["sym"]:
        return match[1] + "\\" + match["sym"]
    return match[1] + match["num"] + "\\" + match["dot"]


def _li_indent(el: Tag) -> int:
    match = _QL_INDENT.search(" ".join(el.get("class") or []))
    return int(match[1]) if match else 0


def _li_kind(el: Tag) -> str:
    kind = el.get("data-list")  # Quill 2 puts bullets and numbers in one <ol>
    if kind in ("bullet", "ordered"):
        return str(kind)
    return "ordered" if el.parent is not None and el.parent.name == "ol" else "bullet"


def _li_marker(el: Tag) -> str:
    kind = _li_kind(el)
    if kind == "bullet":
        return "-"
    # Count preceding items at the same Quill indent, stopping at a shallower one.
    indent = _li_indent(el)
    number = 1
    for sibling in el.find_previous_siblings("li"):
        sibling_indent = _li_indent(sibling)
        if sibling_indent < indent:
            break
        if sibling_indent == indent and _li_kind(sibling) == kind:
            number += 1
    start = str(el.parent.get("start") or "") if el.parent is not None else ""
    if indent == 0 and start.isdigit():
        number += int(start) - 1
    return f"{number}."


def _tidy_marker(match: re.Match[str]) -> str:
    """Leave exactly one space on each side of an image marker, none at line start."""
    text = match.string
    marker = match[1].lstrip(" ")
    starts_line = match.start() == 0 or text[match.start() - 1] == "\n"
    leading = match[1][: len(match[1]) - len(marker)]
    if starts_line:
        # keep list-continuation indentation, drop the space convert_img added
        leading = leading[:-1] if leading else ""
    elif leading:
        leading = " "
    return leading + marker + " "


def html_to_markdown(html: str, base_url: str) -> Converted:
    converter = DiscordMarkdownConverter(base_url)
    markdown = converter.convert(html.replace("﻿", ""))  # Quill's ql-cursor placeholder
    markdown = _ADJACENT_RUNS.sub("", markdown)
    markdown = _MARKER_SPACING.sub(_tidy_marker, markdown)
    markdown = re.sub(r"(?m) +$", "", markdown)
    markdown = _MULTI_BLANK.sub("\n\n", markdown).strip("\n")
    return Converted(markdown=markdown, images=converter.images)
