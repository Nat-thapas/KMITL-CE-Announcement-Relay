# CE Announcement → Discord webhook relay

Posts new announcements from <https://www.ce.kmitl.ac.th/> to one or more
Discord webhooks, and edits the Discord message when an announcement is
updated. Designed to be run by cron every 15 minutes: no daemon, no Docker,
just Python 3.11+ and a SQLite file.

## Install

```sh
git clone <this repo> /opt/ce-announce && cd /opt/ce-announce
python3 -m venv .venv
.venv/bin/pip install .
cp config.example.toml config.toml   # then edit it
```

## Configure

See [`config.example.toml`](config.example.toml). The important part is one
`[[webhooks]]` table per Discord channel:

```toml
[[webhooks]]
name = "main"
url_env = "CE_WEBHOOK_MAIN"   # or: url = "https://discord.com/api/webhooks/<id>/<token>"
backfill = 0                  # on first run, post the N latest announcements (0 = none)
edit_window_days = 7          # edit messages when announcements from the last N days change
max_posts_per_run = 10
```

Webhook URLs are secrets. Either keep them in the environment (`url_env`) or
keep `config.toml` out of version control (it is in `.gitignore`). The state
database only stores the webhook's numeric ID, never its token.

When a webhook is added it is *initialised*: every existing announcement is
marked as already seen except the `backfill` most recent ones, which are
posted. So adding a channel never floods it, and losing `state.db` is safe.

## Run

```sh
.venv/bin/ce-announce -c /opt/ce-announce/config.toml            # same as "run"
```

Crontab (every 15 minutes; output goes to a log file, errors exit non-zero):

```cron
*/15 * * * * CE_WEBHOOK_MAIN='https://discord.com/api/webhooks/...' /opt/ce-announce/.venv/bin/ce-announce -c /opt/ce-announce/config.toml >> /var/log/ce-announce.log 2>&1
```

Nothing is logged at the default level when there is nothing to do, so
dropping the redirect and letting cron mail you the output also works. Use
`-q` for warnings/errors only or `-v` for debugging. Overlapping runs are
prevented by a lock file next to the database.

### Testing and debugging

```sh
ce-announce run --dry-run                    # show what would be sent; state is untouched
ce-announce run --dry-run --out preview/     # ...and save payload.json + images per message
ce-announce render 4003                      # print the markdown for one announcement
ce-announce render 4003 --out preview/       # ...plus the full Discord payload and images
ce-announce send 4003 --webhook test         # (re)send one announcement, ignoring state
```

`python -m pytest` runs the tests (`pip install -e .[dev]` first).

## How announcements are converted

The site stores announcements as Quill editor HTML, so it is converted back to
Discord markdown (`ce_announce/markdown.py`), mirroring how the site renders it:

* Each `<p>` is one line (Quill paragraphs have no margin); empty paragraphs
  are blank lines.
* **Lists:** Quill writes nesting as a flat run of separate `<ol>`/`<ul>`
  blocks with `ql-indent-N` classes, and allows levels to be skipped. Discord
  only nests a list that starts unindented and goes one level deeper at a
  time, and it renumbers a bullet that follows a numbered item. So adjacent
  lists are merged, each item's level is its number of actual ancestors (a
  0 → 2 jump becomes 0 → 1), and a blank line starts a new list only where a
  top-level item switches between numbered and bulleted. Top-level numbering
  carries on across those breaks (Quill restarts every `<ol>` at 1).
* **1×1 spacer images** (pasted from Word/Outlook, invisible on the site) are
  removed. An `<img>` that is only a paragraph's content still leaves the blank
  line it occupies on the site.
* **Emoji/icon images** (≤32 px, or whose alt text is an emoji, e.g. from
  Facebook or Gmail) are replaced by their alt text.
* **Real images** are replaced by an inline `[Image N]` marker. Images are
  either inline base64 data or links; both are uploaded to Discord as files
  (links are downloaded first, since many need a login or expire). The first
  four form a gallery in the embed (Discord merges embeds sharing a URL); any
  others, and any that cannot be downloaded, are listed under **Images:** above
  **Attachments:**, linking to the announcement.
* Descriptions over Discord's 4096 character limit are cut at a line boundary
  (closing any open formatting) and end with a link to the full announcement.
  The image and attachment lists are always kept.
* **Formatting:** runs that touch (`<strong>a</strong><strong>b</strong>`)
  are merged or kept apart, since Discord misreads `**a****b**`. Formatting
  around a whole link goes outside it (`**[text](url)**`).
* **Links:** tracking redirects (`l.facebook.com/l.php`, `google.com/url`) are
  unwrapped. Discord does not render masked links whose label is a URL, so
  those show the real destination as a plain URL. Discord auto-links a URL up
  to the next whitespace, so a space is inserted after one when it would
  otherwise swallow the following text or `**`.

## Layout

| File | Purpose |
| --- | --- |
| `ce_announce/cli.py` | command line, logging, lock |
| `ce_announce/app.py` | relay logic: new posts, backfill, edits, retries |
| `ce_announce/ce_api.py` | CE website API client |
| `ce_announce/markdown.py` | HTML → Discord markdown |
| `ce_announce/images.py` | spacer/emoji/real image detection |
| `ce_announce/render.py` | announcement → embed(s), limits, truncation |
| `ce_announce/discord.py` | webhook execute/edit with uploads and rate limits |
| `ce_announce/state.py` | SQLite state |
| `ce_announce/config.py` | `config.toml` loading and validation |

Failure handling: if the CE site or Discord is unavailable (network error,
5xx, 429 after retries), the announcement is retried on the next run, and
later ones wait so the order is kept. If Discord rejects a message (4xx), it is
logged and recorded as `failed` instead of being retried every 15 minutes.
