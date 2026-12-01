"""Turn an announcement into a Discord webhook message."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from .ce_api import Announcement
from .discord import File, Message
from .images import Image
from .markdown import html_to_markdown

# Discord limits (https://discord.com/developers/docs/resources/message#embed-object-embed-limits)
MAX_TITLE = 256
MAX_DESCRIPTION = 4096
MAX_AUTHOR = 256
MAX_FOOTER = 2048
MAX_GALLERY = 4  # embeds sharing a URL are shown as one embed with up to 4 images
MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # stay safely under the 10 MiB per-message limit

MAX_ATTACHMENTS_SECTION = 1600
MAX_IMAGES_SECTION = 800


@dataclass(frozen=True)
class Appearance:
    color: int = 0xF6871F
    icon_url: str | None = None  # small icon next to the author name
    username: str | None = None  # override the webhook's name
    avatar_url: str | None = None  # override the webhook's avatar


def discord_len(text: str) -> int:
    """Length as Discord counts it (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def _clip(text: str, limit: int) -> str:
    if discord_len(text) <= limit:
        return text
    while discord_len(text) > limit - 1:
        text = text[:-1]
    return text.rstrip() + "…"


def escape_link_text(text: str) -> str:
    return re.sub(r"([\\*_~|`\[\]])", r"\\\1", text)


_MARKER = re.compile(r"(?<!\\)(\*\*|__|~~|\|\||\*|_)")
_PARTIAL_LINK = re.compile(r"\[[^\]\n]*(\]\([^)\n]*)?$")


def _close_open_markup(text: str) -> str:
    """Drop a cut-off link and close formatting left open by truncation."""
    text = _PARTIAL_LINK.sub("", text).rstrip()
    text = re.sub(r"(?<!\\)\\$", "", text)
    stack: list[str] = []
    for marker in _MARKER.findall(text):
        if stack and stack[-1] == marker:
            stack.pop()
        elif marker in stack:
            del stack[stack.index(marker) :]
        else:
            stack.append(marker)
    return text + "".join(reversed(stack))


def truncate_markdown(markdown: str, limit: int, suffix: str) -> str:
    """Shorten markdown to ``limit`` characters (including ``suffix``) at a clean boundary."""
    if discord_len(markdown) <= limit:
        return markdown
    budget = limit - discord_len(suffix) - 8  # room for closing markers
    cut = markdown[:budget]
    while discord_len(cut) > budget:
        cut = cut[:-1]
    newline = cut.rfind("\n")
    if newline >= budget // 2:
        cut = cut[:newline]
    else:
        space = max(cut.rfind(" "), cut.rfind("\xa0"))
        if space >= budget * 0.8:
            cut = cut[:space]
    return _close_open_markup(cut.rstrip()) + suffix


def _bullet_section(title: str, entries: list[str], limit: int, noun: str) -> str:
    lines = [f"**{title}**"]
    for index, entry in enumerate(entries):
        line = f"- {entry}"
        if discord_len("\n".join([*lines, line])) > limit - 40:
            lines.append(f"- …and {len(entries) - index} more {noun}")
            break
        lines.append(line)
    return "\n".join(lines)


ImageFetcher = Callable[[str], "tuple[str, bytes] | None"]


def _split_images(images: list[Image], fetch: ImageFetcher | None) -> tuple[list[Image], list[Image]]:
    """Choose up to MAX_GALLERY images for the embed; the rest are listed as links.

    Remote images are downloaded and uploaded when ``fetch`` is given, because
    many are hotlinks Discord cannot load (Gmail attachments, expiring signed
    URLs). Ones that cannot be downloaded are listed with their original link.
    """
    gallery: list[Image] = []
    overflow: list[Image] = []
    uploaded = 0
    for image in images:
        if len(gallery) < MAX_GALLERY and image.data is None and image.url is not None and fetch is not None:
            fetched = fetch(image.url)
            if fetched is None:
                # Usually needs a login (e.g. Gmail attachments); point readers
                # at the announcement instead of a dead link.
                overflow.append(replace(image, url=None))
                continue
            image = replace(image, mime=fetched[0], data=fetched[1])
        size = len(image.data) if image.data is not None else 0
        if len(gallery) < MAX_GALLERY and image.embeddable and uploaded + size <= MAX_UPLOAD_BYTES:
            gallery.append(image)
            uploaded += size
        else:
            overflow.append(image)
    return gallery, overflow


def build_message(
    announcement: Announcement,
    base_url: str,
    appearance: Appearance,
    fetch_image: ImageFetcher | None = None,
) -> Message:
    converted = html_to_markdown(announcement.html, base_url)
    gallery, overflow = _split_images(converted.images, fetch_image)

    sections: list[str] = []
    if overflow:
        entries = []
        for image in overflow:
            label = f"Image {image.number}" + (f": {image.alt}" if image.alt else "")
            entries.append(f"[{escape_link_text(label)}]({image.url or announcement.page_url})")
        sections.append(_bullet_section("Images:", entries, MAX_IMAGES_SECTION, "images"))
    if announcement.attachments:
        entries = [f"[{escape_link_text(a.filename)}]({a.url})" for a in announcement.attachments]
        sections.append(_bullet_section("Attachments:", entries, MAX_ATTACHMENTS_SECTION, "attachments"))
    footer = "\n\n".join(sections)

    read_more = f"\n\n**…** [Read the full announcement on the website]({announcement.page_url})"
    body_limit = MAX_DESCRIPTION - (discord_len(footer) + 2 if footer else 0)
    body = truncate_markdown(converted.markdown, body_limit, read_more)
    description = "\n\n".join(part for part in (body, footer) if part)

    embed: dict = {
        "title": _clip(announcement.topic or f"Announcement #{announcement.id}", MAX_TITLE),
        "url": announcement.page_url,
        "description": description,
        "color": appearance.color,
        "timestamp": announcement.time,
    }
    if announcement.owner:
        embed["author"] = {"name": _clip(announcement.owner, MAX_AUTHOR)}
        if appearance.icon_url:
            embed["author"]["icon_url"] = appearance.icon_url
    if announcement.category:
        embed["footer"] = {"text": _clip(announcement.category, MAX_FOOTER)}

    files: list[File] = []
    image_urls: list[str] = []
    for image in gallery:
        if image.uploadable:
            assert image.data is not None and image.mime is not None
            files.append(File(image.filename, image.data, image.mime))
            image_urls.append(f"attachment://{image.filename}")
        else:
            assert image.url is not None
            image_urls.append(image.url)  # hotlink (no fetcher, e.g. in tests)

    embeds = [embed]
    if image_urls:
        embed["image"] = {"url": image_urls[0]}
        embeds += [{"url": announcement.page_url, "image": {"url": url}} for url in image_urls[1:]]

    payload: dict = {"embeds": embeds, "allowed_mentions": {"parse": []}}
    if appearance.username:
        payload["username"] = appearance.username
    if appearance.avatar_url:
        payload["avatar_url"] = appearance.avatar_url
    return Message(payload=payload, files=files)
