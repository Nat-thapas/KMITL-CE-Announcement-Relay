from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ce_announce.app import Relay
from ce_announce.ce_api import Announcement, AnnouncementSummary, CEApiError
from ce_announce.config import Config, WebhookConfig
from ce_announce.discord import DiscordError, Message
from ce_announce.render import Appearance
from ce_announce.state import State

BASE = "https://www.ce.kmitl.ac.th"
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def summary(n: int, pinned: bool = False) -> AnnouncementSummary:
    return AnnouncementSummary(id=n, topic=f"A{n}", time=f"2026-12-{n:02d}T00:00:00.000Z", pinned=pinned)


class FakeCE:
    def __init__(self, summaries):
        self.summaries = summaries
        self.updates: dict[int, str] = {}
        self.broken: set[int] = set()

    def list_announcements(self):
        return list(self.summaries)

    def get_announcement(self, n):
        if n in self.broken:
            raise CEApiError("down")
        s = next(s for s in self.summaries if s.id == n)
        return Announcement(
            id=n, topic=s.topic, html=f"<p>body {n}</p>", category="", owner="", time=s.time,
            last_update=self.updates.get(n, s.time), attachments=(), page_url=f"{BASE}/{n}",
        )

    def fetch_image(self, url):
        return None


class FakeSender:
    def __init__(self):
        self.posted: list[str] = []
        self.edited: list[tuple[str, str]] = []
        self.fail_with: DiscordError | None = None
        self.edit_fail_with: DiscordError | None = None

    def execute(self, message: Message) -> str:
        if self.fail_with:
            raise self.fail_with
        self.posted.append(message.payload["embeds"][0]["title"])
        return str(len(self.posted))

    def edit(self, message_id, message):
        if self.edit_fail_with:
            raise self.edit_fail_with
        self.edited.append((message_id, message.payload["embeds"][0]["title"]))


WEBHOOK = WebhookConfig(name="test", url="https://discord.com/api/webhooks/1/token", backfill=0, max_posts_per_run=10, edit_window_days=30)


@pytest.fixture
def env(tmp_path: Path):
    state = State(tmp_path / "state.db")
    ce = FakeCE([summary(n) for n in range(1, 6)] + [summary(6, pinned=True)])
    sender = FakeSender()

    def relay(webhook=WEBHOOK, dry_run=False):
        config = Config(BASE, 30, tmp_path / "state.db", Appearance(), (webhook,))
        return Relay(config, state, ce, lambda _: sender, dry_run=dry_run, now=lambda: NOW)

    yield state, ce, sender, relay
    state.close()


def test_new_webhook_without_backfill_posts_nothing(env):
    state, ce, sender, relay = env
    assert relay().run() == 0
    assert sender.posted == []
    assert state.known_ids(WEBHOOK.id) == {1, 2, 3, 4, 5}


def test_backfill_then_only_new_announcements(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=2)).run()
    assert sender.posted == ["A4", "A5"]
    ce.summaries.append(summary(7))
    relay().run()
    assert sender.posted == ["A4", "A5", "A7"]
    relay().run()
    assert len(sender.posted) == 3


def test_pinned_announcements_are_skipped(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=10)).run()
    assert "A6" not in sender.posted


def test_max_posts_per_run(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=5, max_posts_per_run=2)).run()
    assert sender.posted == ["A1", "A2"]
    relay(replace(WEBHOOK, max_posts_per_run=2)).run()
    assert sender.posted == ["A1", "A2", "A3", "A4"]


def test_transient_failure_retries_next_run_in_order(env):
    state, ce, sender, relay = env
    relay().run()
    ce.summaries += [summary(7), summary(8)]
    sender.fail_with = DiscordError("boom", status=502)
    assert relay().run() == 1
    sender.fail_with = None
    relay().run()
    assert sender.posted == ["A7", "A8"]


def test_ce_failure_is_retried(env):
    state, ce, sender, relay = env
    relay().run()
    ce.summaries.append(summary(7))
    ce.broken.add(7)
    assert relay().run() == 1
    ce.broken.clear()
    relay().run()
    assert sender.posted == ["A7"]


def test_permanent_failure_is_not_retried(env):
    state, ce, sender, relay = env
    relay().run()
    ce.summaries.append(summary(7))
    sender.fail_with = DiscordError("bad request", status=400)
    relay().run()
    sender.fail_with = None
    relay().run()
    assert sender.posted == []
    status = state.conn.execute("SELECT status FROM deliveries WHERE announce_id = 7").fetchone()[0]
    assert status == "failed"


def test_updated_announcement_is_edited_once(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=1)).run()
    relay().run()
    assert sender.edited == []
    ce.updates[5] = "2026-12-09T00:00:00.000Z"
    relay().run()
    relay().run()
    assert sender.edited == [("1", "A5")]


def test_edits_outside_window_are_ignored(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=1)).run()
    ce.updates[5] = "2026-12-09T00:00:00.000Z"
    relay(replace(WEBHOOK, edit_window_days=2)).run()  # A5 is from Dec 5, now is Dec 10
    assert sender.edited == []


def test_deleted_message_stops_edit_tracking(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=1)).run()
    ce.updates[5] = "2026-12-09T00:00:00.000Z"
    sender.edit_fail_with = DiscordError("Unknown Message", status=404)
    assert relay().run() == 0
    assert state.editable(WEBHOOK.id, "2000") == []


def test_dry_run_does_not_touch_state(env):
    state, ce, sender, relay = env
    relay(replace(WEBHOOK, backfill=2), dry_run=True).run()
    assert sender.posted == ["A4", "A5"]
    assert not state.is_initialized(WEBHOOK.id)
