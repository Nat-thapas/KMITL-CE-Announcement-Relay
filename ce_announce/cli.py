"""Command line interface.

    ce-announce [-c config.toml] run [--dry-run] [--out DIR]
    ce-announce [-c config.toml] send ID --webhook NAME [--dry-run] [--out DIR]
    ce-announce [-c config.toml] render ID [--out DIR]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .app import DryRunSender, Relay, real_sender_factory
from .ce_api import CEApiError, CEClient
from .config import Config, ConfigError, load_config
from .discord import DiscordError, Webhook
from .markdown import html_to_markdown
from .render import build_message
from .state import State

log = logging.getLogger("ce_announce")


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_instance(lock_path: Path) -> Iterator[None]:
    """Hold an exclusive lock so overlapping cron runs cannot double-post."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise AlreadyRunning(f"another instance holds {lock_path}") from None
        yield


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ce-announce", description="Relay CE KMITL announcements to Discord webhooks.")
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path(os.environ.get("CE_ANNOUNCE_CONFIG", "config.toml")),
        help="path to config.toml (default: $CE_ANNOUNCE_CONFIG or ./config.toml)",
    )
    verbosity = parser.add_mutually_exclusive_group()
    verbosity.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    verbosity.add_argument("-q", "--quiet", action="store_true", help="only log warnings and errors")
    commands = parser.add_subparsers(dest="command")

    run = commands.add_parser("run", help="post new announcements and sync edits (default)")
    run.add_argument("--dry-run", action="store_true", help="print messages instead of sending; state is not modified")
    run.add_argument("--out", type=Path, help="with --dry-run: save payloads and images to this directory")

    send = commands.add_parser("send", help="(re)send one announcement to one webhook, ignoring and not touching state")
    send.add_argument("id", type=int)
    send.add_argument("--webhook", required=True, help="webhook name from the config")
    send.add_argument("--dry-run", action="store_true")
    send.add_argument("--out", type=Path)

    render = commands.add_parser("render", help="print the markdown for one announcement")
    render.add_argument("id", type=int)
    render.add_argument("--out", type=Path, help="also save the Discord payload and images here")
    return parser


def _cmd_run(config: Config, args: argparse.Namespace) -> int:
    if not config.webhooks:
        log.warning("No enabled webhooks configured")
        return 0
    ce = CEClient(config.base_url, timeout=config.request_timeout)
    if args.dry_run:
        factory = lambda webhook: DryRunSender(webhook.name, args.out)  # noqa: E731
    else:
        factory = real_sender_factory(config)
    with single_instance(config.state_path.with_name(config.state_path.name + ".lock")):
        with State(config.state_path) as state:
            errors = Relay(config, state, ce, factory, dry_run=args.dry_run).run()
    return 1 if errors else 0


def _cmd_send(config: Config, args: argparse.Namespace) -> int:
    webhook = config.webhook(args.webhook)
    ce = CEClient(config.base_url, timeout=config.request_timeout)
    message = build_message(ce.get_announcement(args.id), config.base_url, config.appearance, ce.fetch_image)
    sender = DryRunSender(webhook.name, args.out) if args.dry_run else Webhook(webhook.url, timeout=config.request_timeout)
    message_id = sender.execute(message)
    log.info("Sent announcement %d to %s (message %s)", args.id, webhook.name, message_id)
    return 0


def _cmd_render(config: Config, args: argparse.Namespace) -> int:
    ce = CEClient(config.base_url, timeout=config.request_timeout)
    announcement = ce.get_announcement(args.id)
    converted = html_to_markdown(announcement.html, config.base_url)
    sys.stdout.write(converted.markdown + "\n")
    for image in converted.images:
        where = image.url or f"{image.mime}, {len(image.data or b'')} bytes"
        sys.stderr.write(f"Image {image.number}: {where}\n")
    if args.out:
        DryRunSender("render", args.out).execute(build_message(announcement, config.base_url, config.appearance, ce.fetch_image))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    level = logging.DEBUG if args.verbose else logging.WARNING if args.quiet else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.verbose:
        logging.getLogger("urllib3").setLevel(logging.INFO)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Thai text on Windows consoles

    if args.command is None:
        args = _parser().parse_args([*(argv if argv is not None else sys.argv[1:]), "run"])

    try:
        config = load_config(args.config.resolve())
        handler = {"run": _cmd_run, "send": _cmd_send, "render": _cmd_render}[args.command]
        return handler(config, args)
    except ConfigError as exc:
        log.error("Configuration error: %s", exc)
        return 2
    except AlreadyRunning as exc:
        log.warning("Not running: %s", exc)
        return 0
    except (CEApiError, DiscordError) as exc:
        log.error("%s", exc)
        return 1
