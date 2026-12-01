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

from bs4 import BeautifulSoup, Tag
from markdownify import ATX, MarkdownConverter

from .images import Image, classify_image

_BLANK = " \t\r\n\xa0"
_QL_INDENT = re.compile(r"\bql-indent-(\d+)\b")
_INLINE_SPECIAL = re.compile(r"([\\*_~|`])")
# Things at the start of a line that Discord would treat as block markup.
_LINE_START_MARKUP = re.compile(r"^(\s*)(?:(?P<sym>#{1,3}\s|>|-\s|\+\s)|(?P<num>\d+)(?P<dot>[.)]\s))", re.M)
# Discord refuses masked links whose label contains a URL (even "https://x.com/a /").
_URL_LIKE = re.compile(r"https?://|www\.", re.I)
_MULTI_BLANK = re.compile(r"\n{3,}")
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

# Formatting markers are emitted as OPEN+marker / marker+CLOSE so that later
# steps can tell real markup from text and see where one run ends and the next
# begins. The sentinels are removed before the markdown leaves this module.
OPEN, CLOSE = "", ""
# Marks the end of a bare URL. Discord's auto-linking swallows whatever follows
# a URL up to whitespace (including "**" and Thai text), so a space is inserted
# there unless the next character is one Discord stops at.
URL_END = ""
_BARE_URL = re.compile(r"(https?://[^\s<-]+[^\s<.,:;\"')\]-])")
_URL_NEEDS_SPACE = re.compile(f"{URL_END}(?=[^\\s.,:;\"')\\]{URL_END}])")
_MARKERS = r"(?:\*\*|\*|__|~~)"
_MARKUP_TOKEN = re.compile(f"{OPEN}{_MARKERS}|{_MARKERS}{CLOSE}")
# A run closing right where another opens, e.g. <strong><em>a</em></strong><strong>b</strong>.
_TOUCHING_RUNS = re.compile(f"({_MARKERS}){CLOSE}{OPEN}({_MARKERS})")
_LEADING_OPENS = re.compile(f"^(?:{OPEN}{_MARKERS})+")
_TRAILING_CLOSES = re.compile(f"(?:{_MARKERS}{CLOSE})+$")


def _inline_markup(marker: str):
    """Inline formatting (bold, italic, ...) as sentinel-delimited markers.

    Formatting wrapped around block content (e.g. <strong><table>…</table></strong>,
    which browsers tolerate) is dropped: Discord formatting cannot span lines.
    """

    def implementation(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if "_noformat" in parent_tags or el.find(_BLOCK_TAGS):
            return text
        # Keep surrounding whitespace (including &nbsp;) outside the markers:
        # Discord does not close "**bold **".
        content = text.strip(_BLANK)
        if not content:
            return text
        start = text.index(content)
        prefix, suffix = text[:start], text[start + len(content) :]
        return f"{prefix}{OPEN}{marker}{content}{marker}{CLOSE}{suffix}"

    return implementation


def _join_touching_runs(markdown: str) -> str:
    """Fix runs that touch, which Discord misparses ("**a****b**", "***a*****b**").

    Identical markers are merged ("**a****b**" -> "**ab**"); different ones are
    kept apart with a zero-width space.
    """

    def join(match: re.Match[str]) -> str:
        if match[1] == match[2]:
            return ""
        return f"{match[1]}{CLOSE}​{OPEN}{match[2]}"

    previous = None
    while previous != markdown:  # merging can make new runs touch
        previous = markdown
        markdown = _TOUCHING_RUNS.sub(join, markdown)
    markdown = markdown.replace(OPEN, "").replace(CLOSE, "")
    return _URL_NEEDS_SPACE.sub(" ", markdown).replace(URL_END, "")


def strip_markup(text: str) -> str:
    return _MARKUP_TOKEN.sub("", text)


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
        # URLs in text are auto-linked by Discord; a backslash inside one
        # would break it, so only the text around them is escaped.
        parts = _BARE_URL.split(text)
        return "".join(
            part + URL_END if index % 2 else _INLINE_SPECIAL.sub(r"\\\1", part) for index, part in enumerate(parts)
        )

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
        if not strip_markup(label).strip(_BLANK):
            return ""
        # Formatting around the whole label is moved outside the link
        # (**[a](b)**); formatting inside a label is dropped, as Discord does
        # not reliably render it.
        opens = _LEADING_OPENS.match(label)
        closes = _TRAILING_CLOSES.search(label)
        outer_open = opens[0] if opens and closes else ""
        outer_close = closes[0] if opens and closes else ""
        inner = strip_markup(label[len(outer_open) : len(label) - len(outer_close)]).strip(_BLANK)
        if _URL_LIKE.search(re.sub(r"\\(.)", r"\1", inner)):
            # Discord refuses masked links whose label is a URL, and a URL
            # touching ** would swallow it, so show where the link really goes
            # (on the site the label is sometimes stale, e.g. InternCompany.html
            # linking to InternCompany63.html).
            link = href + URL_END
        else:
            label_text = inner.replace("[", "(").replace("]", ")")
            link = f"{outer_open}[{label_text}]({href}){outer_close}"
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
        return "\n" + text.strip("\n") + "\n"

    convert_ul = convert_list
    convert_ol = convert_list

    def convert_li(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        text = text.strip(_BLANK)
        if not text:
            return ""
        if el.has_attr(_DEPTH_ATTR):  # top-level list, see normalize_lists()
            prefix = "  " * int(el[_DEPTH_ATTR]) + str(el[_MARKER_ATTR]) + " "
        else:  # real nested <ul>/<ol>: indented by the parent item's continuation
            prefix = _li_marker(el) + " "
        continuation = " " * len(prefix)
        # A blank line inside an item (e.g. from <br> before a nested list)
        # would end the list in Discord.
        text = re.sub(r"\n[ \t]*(?=\n)", "", text)
        text = text.replace("\n", "\n" + continuation)
        # A blank line starts a new list; without it Discord renumbers a bullet
        # that follows a numbered item ("1. a" / "- b" shows "2. b").
        separator = "\n\n" if el.has_attr(_NEW_LIST_ATTR) else ""
        return f"{separator}{prefix}{text}\n"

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
    """Marker for an item of a real nested list (non-Quill HTML)."""
    if _li_kind(el) == "bullet":
        return "-"
    start = str(el.parent.get("start") or "1") if el.parent is not None else "1"
    number = (int(start) if start.isdigit() else 1) + len(el.find_previous_siblings("li"))
    return f"{number}."


_DEPTH_ATTR = "data-md-depth"
_MARKER_ATTR = "data-md-marker"
_NEW_LIST_ATTR = "data-md-new-list"


def _following_lists(lst: Tag) -> list[Tag]:
    """Lists directly after ``lst`` with nothing but whitespace in between."""
    found = []
    for sibling in lst.next_siblings:
        if isinstance(sibling, Tag):
            if sibling.name not in ("ol", "ul"):
                break
            found.append(sibling)
        elif str(sibling).strip(_BLANK):
            break
    return found


def normalize_lists(soup: Tag) -> None:
    """Turn Quill's lists into ones Discord can display.

    Quill writes one level of nesting as a flat run of lists, e.g.
    ``<ol><li>1</li></ol><ul><li class="ql-indent-1">a</li></ul>``, and lets
    indentation skip levels (0 -> 2). Discord only nests properly when a list
    starts unindented and goes one level deeper at a time, and it renumbers a
    bullet that follows a numbered item at the same level. So adjacent lists
    are merged into one, each item's depth becomes its number of actual
    ancestors (a 0 -> 2 jump becomes 0 -> 1), and a new list is started where a
    top-level item switches between numbered and bulleted.

    The results are stored as attributes on each <li> for convert_li().
    """
    for lst in soup.find_all(["ol", "ul"]):
        if lst.parent is None or lst.find_parent("li"):
            continue  # already merged into an earlier list, or a nested list
        group = [lst, *_following_lists(lst)]
        items = [(li, _li_kind(li)) for part in group for li in part.find_all("li", recursive=False)]
        start = str(lst.get("start") or "")
        ancestors: list[int] = []  # Quill indents of the current item's ancestors
        counters: dict[int, tuple[str, int]] = {}  # depth -> (kind, last number)
        top_kind = None
        top_number = int(start) - 1 if start.isdigit() else 0
        for li, kind in items:
            indent = _li_indent(li)
            while ancestors and ancestors[-1] >= indent:
                ancestors.pop()
            depth = len(ancestors)
            ancestors.append(indent)
            for deeper in [d for d in counters if d > depth]:
                del counters[deeper]
            if depth == 0:
                if top_kind is not None and kind != top_kind:
                    li[_NEW_LIST_ATTR] = ""
                top_kind = kind
            if kind == "ordered":
                previous = counters.get(depth)
                if depth == 0:
                    # Numbering continues past top-level bullets: Quill starts
                    # every <ol> at 1, but "1. a / - b / 1. c" means 1, 2.
                    number = top_number + 1
                    top_number = number
                elif previous and previous[0] == "ordered":
                    number = previous[1] + 1
                else:
                    number = 1
                counters[depth] = ("ordered", number)
                marker = f"{number}."
            else:
                counters[depth] = ("bullet", 0)
                marker = "-"
            li[_DEPTH_ATTR] = str(depth)
            li[_MARKER_ATTR] = marker
            if li.parent is not lst:
                lst.append(li.extract())
        for part in group[1:]:
            part.decompose()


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
    soup = BeautifulSoup(html.replace("\ufeff", ""), "html.parser")  # U+FEFF: Quill's ql-cursor placeholder
    normalize_lists(soup)
    markdown = converter.convert_soup(soup)
    markdown = _join_touching_runs(markdown)
    markdown = _MARKER_SPACING.sub(_tidy_marker, markdown)
    markdown = re.sub(r"(?m) +$", "", markdown)
    markdown = _MULTI_BLANK.sub("\n\n", markdown).strip("\n")
    return Converted(markdown=markdown, images=converter.images)
