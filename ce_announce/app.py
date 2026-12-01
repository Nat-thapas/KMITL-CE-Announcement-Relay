"""The relay itself: find new/updated announcements and push them to webhooks."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from .ce_api import AnnouncementSummary, CEApiError, CEClient
from .config import Config, WebhookConfig
from .discord import DiscordError, Message, Webhook
from .render import build_message
from .state import State

log = logging.getLogger(__name__)


class Sender(Protocol):
    def execute(self, message: Message) -> str: ...
    def edit(self, message_id: str, message: Message) -> None: ...


class DryRunSender:
    """Prints (and optionally saves) messages instead of sending them."""

    def __init__(self, name: str, out_dir: Path | None) -> None:
        self.name = name
        self.out_dir = out_dir
        self.count = 0

    def _emit(self, action: str, message: Message) -> None:
        self.count += 1
        payload = message.payload_with_attachments()
        title = payload["embeds"][0].get("title", "")
        log.info("[dry-run] would %s on %s: %s (%d file(s))", action, self.name, title, len(message.files))
        if self.out_dir is None:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        target = self.out_dir / self.name / f"{self.count:03d}-{action}"
        target.mkdir(parents=True, exist_ok=True)
        (target / "payload.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (target / "description.md").write_text(payload["embeds"][0].get("description", ""), encoding="utf-8")
        for file in message.files:
            (target / file.filename).write_bytes(file.data)

    def execute(self, message: Message) -> str:
        self._emit("post", message)
        return f"dry-run-{self.count}"

    def edit(self, message_id: str, message: Message) -> None:
        self._emit(f"edit-{message_id}", message)


def _iso_z(moment: datetime) -> str:
    """Same shape as the CE API's timestamps, so they compare as strings."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Relay:
    def __init__(
        self,
        config: Config,
        state: State,
        ce: CEClient,
        sender_factory: Callable[[WebhookConfig], Sender],
        *,
        dry_run: bool = False,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.config = config
        self.state = state
        self.ce = ce
        self.sender_factory = sender_factory
        self.dry_run = dry_run
        self.now = now
        self.errors = 0

    def run(self) -> int:
        """Process every configured webhook. Returns the number of errors."""
        try:
            announcements = [a for a in self.ce.list_announcements() if not a.pinned]
        except CEApiError as exc:
            log.error("%s", exc)
            return 1
        for webhook in self.config.webhooks:
            try:
                self._run_webhook(webhook, announcements)
            except Exception:
                log.exception("Unexpected error while processing webhook %r", webhook.name)
                self.errors += 1
        return self.errors

    def _run_webhook(self, webhook: WebhookConfig, announcements: list[AnnouncementSummary]) -> None:
        sender = self.sender_factory(webhook)
        known = self._known_ids(webhook, announcements)
        pending = [a for a in announcements if a.id not in known]
        if len(pending) > webhook.max_posts_per_run:
            log.info("%s: %d new announcements, sending %d this run", webhook.name, len(pending), webhook.max_posts_per_run)
            pending = pending[: webhook.max_posts_per_run]

        for summary in pending:
            if not self._post(webhook, sender, summary):
                break  # transient failure; keep order and retry next run

        if webhook.edit_window_days > 0:
            self._sync_edits(webhook, sender)

    def _known_ids(self, webhook: WebhookConfig, announcements: list[AnnouncementSummary]) -> set[int]:
        if self.state.is_initialized(webhook.id):
            return self.state.known_ids(webhook.id)
        backlog = announcements[: max(len(announcements) - webhook.backfill, 0)]
        log.info(
            "%s: new webhook, marking %d existing announcements as seen and backfilling %d",
            webhook.name,
            len(backlog),
            len(announcements) - len(backlog),
        )
        if not self.dry_run:
            self.state.initialize(webhook.id, webhook.name, ((a.id, a.time) for a in backlog))
        return {a.id for a in backlog}

    def _post(self, webhook: WebhookConfig, sender: Sender, summary: AnnouncementSummary) -> bool:
        try:
            announcement = self.ce.get_announcement(summary.id)
            message = build_message(announcement, self.config.base_url, self.config.appearance, self.ce.fetch_image)
        except CEApiError as exc:
            log.warning("%s: could not fetch announcement %d, will retry: %s", webhook.name, summary.id, exc)
            self.errors += 1
            return False

        try:
            message_id = sender.execute(message)
        except DiscordError as exc:
            self.errors += 1
            if not exc.permanent:
                log.warning("%s: failed to post announcement %d, will retry: %s", webhook.name, summary.id, exc)
                return False
            log.error("%s: Discord rejected announcement %d, not retrying: %s", webhook.name, summary.id, exc)
            if not self.dry_run:
                self.state.record(webhook.id, summary.id, "failed", announce_time=announcement.time, error=str(exc))
            return True

        if self.dry_run:
            return True
        log.info("%s: posted announcement %d: %s", webhook.name, summary.id, announcement.topic)
        self.state.record(
            webhook.id,
            summary.id,
            "sent",
            announce_time=announcement.time,
            message_id=message_id,
            last_update=announcement.last_update,
        )
        return True

    def _sync_edits(self, webhook: WebhookConfig, sender: Sender) -> None:
        since = _iso_z(self.now() - timedelta(days=webhook.edit_window_days))
        for delivery in self.state.editable(webhook.id, since):
            try:
                announcement = self.ce.get_announcement(delivery.announce_id)
            except CEApiError as exc:
                log.debug("%s: skipping update check for %d: %s", webhook.name, delivery.announce_id, exc)
                continue
            if announcement.last_update is None or announcement.last_update == delivery.last_update:
                continue

            message = build_message(announcement, self.config.base_url, self.config.appearance, self.ce.fetch_image)
            try:
                sender.edit(delivery.message_id, message)
            except DiscordError as exc:
                if exc.status == 404:
                    log.info("%s: message for announcement %d was deleted, no longer tracking", webhook.name, delivery.announce_id)
                    if not self.dry_run:
                        self.state.forget_message(webhook.id, delivery.announce_id, str(exc))
                    continue
                self.errors += 1
                if exc.permanent:
                    log.error("%s: could not edit announcement %d, not retrying: %s", webhook.name, delivery.announce_id, exc)
                    if not self.dry_run:
                        self.state.set_last_update(webhook.id, delivery.announce_id, announcement.last_update, str(exc))
                else:
                    log.warning("%s: could not edit announcement %d, will retry: %s", webhook.name, delivery.announce_id, exc)
                continue

            log.info("%s: updated announcement %d: %s", webhook.name, delivery.announce_id, announcement.topic)
            if not self.dry_run:
                self.state.set_last_update(webhook.id, delivery.announce_id, announcement.last_update)


def real_sender_factory(config: Config) -> Callable[[WebhookConfig], Sender]:
    import requests

    session = requests.Session()
    return lambda webhook: Webhook(webhook.url, session=session, timeout=config.request_timeout)
