"""Client for the CE website's (undocumented) JSON API."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import requests

log = logging.getLogger(__name__)

USER_AGENT = "ce-announce/2.0 (+announcement relay)"


class CEApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class AnnouncementSummary:
    id: int
    topic: str
    time: str  # ISO 8601, e.g. 2026-12-01T03:33:24.000Z
    pinned: bool


@dataclass(frozen=True)
class Attachment:
    filename: str
    url: str


@dataclass(frozen=True)
class Announcement:
    id: int
    topic: str
    html: str
    category: str
    owner: str
    time: str
    last_update: str | None
    attachments: tuple[Attachment, ...]
    page_url: str


class CEClient:
    def __init__(self, base_url: str, session: requests.Session | None = None, timeout: float = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)
        self._details: dict[int, Announcement] = {}
        self._images: dict[str, tuple[str, bytes] | None] = {}

    def page_url(self, announcement_id: int) -> str:
        return f"{self.base_url}/Announcement/Detail?AnnounceId={announcement_id}"

    def _get_json(self, path: str) -> Any:
        url = self.base_url + path
        try:
            response = self.session.get(url, headers={"Accept": "application/json"}, timeout=self.timeout)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise CEApiError(f"GET {url} failed: {exc}") from exc

    def list_announcements(self) -> list[AnnouncementSummary]:
        """All announcements, oldest first."""
        data = self._get_json("/api/announcement")
        try:
            items = [
                AnnouncementSummary(
                    id=int(item["ANNOUNCE_ID"]),
                    topic=str(item.get("ANNOUNCE_TOPIC") or ""),
                    time=str(item["ANNOUNCE_TIME"]),
                    pinned=bool(item.get("NOTICE")),
                )
                for item in data["ANNOUNCE"]
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise CEApiError(f"Unexpected announcement list format: {exc!r}") from exc
        return sorted(items, key=lambda a: (a.time, a.id))

    def get_announcement(self, announcement_id: int) -> Announcement:
        """Full details of one announcement (cached for the lifetime of the client)."""
        if announcement_id not in self._details:
            data = self._get_json(f"/api/announcement/detail/{announcement_id}")
            try:
                self._details[announcement_id] = self._parse_detail(announcement_id, data)
            except (KeyError, TypeError, ValueError) as exc:
                raise CEApiError(f"Unexpected format for announcement {announcement_id}: {exc!r}") from exc
        return self._details[announcement_id]

    def fetch_image(self, url: str, max_bytes: int = 8 * 1024 * 1024) -> tuple[str, bytes] | None:
        """Download an image referenced by an announcement; None if unavailable."""
        if url not in self._images:
            self._images[url] = self._download_image(url, max_bytes)
        return self._images[url]

    def _download_image(self, url: str, max_bytes: int) -> tuple[str, bytes] | None:
        try:
            with self.session.get(url, timeout=self.timeout, stream=True) as response:
                mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if not response.ok or not mime.startswith("image/"):
                    log.info("Image %s unavailable (%s, %s)", url[:120], response.status_code, mime or "no type")
                    return None
                data = b""
                for chunk in response.iter_content(64 * 1024):
                    data += chunk
                    if len(data) > max_bytes:
                        log.info("Image %s is larger than %d bytes, not uploading", url[:120], max_bytes)
                        return None
                return mime, data
        except requests.RequestException as exc:
            log.info("Image %s could not be downloaded: %s", url[:120], exc)
            return None

    def _parse_detail(self, announcement_id: int, data: dict[str, Any]) -> Announcement:
        attachments = tuple(
            Attachment(
                # Uploaded files are stored as "<timestamp>_<original name>".
                filename=re.sub(r"^\d*_?", "", str(item["DOWNLOAD_FILENAME"]).strip()) or "file",
                url=f"{self.base_url}/api{item['LINK']}",
            )
            for item in data.get("DOWNLOAD") or []
        )
        return Announcement(
            id=announcement_id,
            topic=str(data.get("ANNOUNCE_TOPIC") or "").strip(),
            html=str(data.get("ANNOUNCE_DATA") or ""),
            category=str(data.get("ANNOUNCE_TYPE") or "").strip(),
            owner=str(data.get("ANNOUNCE_OWNER") or "").strip(),
            time=str(data["ANNOUNCE_TIME"]),
            last_update=str(data["LAST_UPDATE"]) if data.get("LAST_UPDATE") else None,
            attachments=attachments,
            page_url=self.page_url(announcement_id),
        )
