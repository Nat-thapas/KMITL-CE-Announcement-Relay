"""Minimal Discord webhook client: execute and edit messages, with file uploads."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import requests

log = logging.getLogger(__name__)

_WEBHOOK_URL = re.compile(r"/api(?:/v\d+)?/webhooks/(?P<id>\d+)/(?P<token>[\w-]+)/?$")
MAX_ATTEMPTS = 5


class DiscordError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def permanent(self) -> bool:
        """A client error that will not go away by retrying later."""
        return self.status is not None and 400 <= self.status < 500 and self.status != 429


@dataclass(frozen=True)
class File:
    filename: str
    data: bytes
    content_type: str


@dataclass
class Message:
    payload: dict[str, Any]
    files: list[File] = field(default_factory=list)

    def payload_with_attachments(self) -> dict[str, Any]:
        payload = dict(self.payload)
        payload["attachments"] = [{"id": i, "filename": f.filename} for i, f in enumerate(self.files)]
        return payload


def webhook_id(url: str) -> str:
    match = _WEBHOOK_URL.search(urlsplit(url).path)
    if not match:
        raise ValueError("not a Discord webhook URL (expected .../api/webhooks/<id>/<token>)")
    return match["id"]


class Webhook:
    def __init__(self, url: str, session: requests.Session | None = None, timeout: float = 30) -> None:
        parts = urlsplit(url)
        self.id = webhook_id(url)
        self._base = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
        self._query = dict(parse_qsl(parts.query))  # e.g. thread_id for forum channels
        self.session = session or requests.Session()
        self.timeout = timeout

    def execute(self, message: Message) -> str:
        """Post a new message and return its ID."""
        data = self._request("POST", self._base, message, {**self._query, "wait": "true"})
        return str(data["id"])

    def edit(self, message_id: str, message: Message) -> None:
        """Replace a message's content, embeds and attachments."""
        self._request("PATCH", f"{self._base}/messages/{message_id}", message, self._query)

    def _request(self, method: str, url: str, message: Message, params: dict[str, str]) -> dict[str, Any]:
        payload = json.dumps(message.payload_with_attachments(), ensure_ascii=False)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if message.files:
                files = [(f"files[{i}]", (f.filename, f.data, f.content_type)) for i, f in enumerate(message.files)]
                kwargs: dict[str, Any] = {"data": {"payload_json": payload}, "files": files}
            else:
                kwargs = {"data": payload.encode(), "headers": {"Content-Type": "application/json"}}
            try:
                response = self.session.request(method, url, params=params, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                raise DiscordError(f"{method} webhook {self.id} failed: {exc}") from exc

            if response.status_code == 429:
                delay = _retry_after(response)
                log.warning("Rate limited by Discord, retrying in %.1fs (attempt %d)", delay, attempt)
                time.sleep(delay)
                continue
            if not response.ok:
                raise DiscordError(
                    f"{method} webhook {self.id} returned {response.status_code}: {response.text[:500]}",
                    status=response.status_code,
                )
            # Proactively respect the bucket so the next request is not a 429.
            if response.headers.get("X-RateLimit-Remaining") == "0":
                time.sleep(float(response.headers.get("X-RateLimit-Reset-After", "1")))
            return response.json() if response.content else {}
        raise DiscordError(f"{method} webhook {self.id}: still rate limited after {MAX_ATTEMPTS} attempts", status=429)


def _retry_after(response: requests.Response) -> float:
    try:
        return max(float(response.json()["retry_after"]), 0.5)
    except (ValueError, KeyError, TypeError):
        return max(float(response.headers.get("Retry-After", "1")), 0.5)
