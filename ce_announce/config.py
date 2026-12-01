"""Loading and validating ``config.toml``. See ``config.example.toml``."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .discord import webhook_id
from .render import Appearance


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class WebhookConfig:
    name: str
    url: str
    backfill: int = 0
    max_posts_per_run: int = 10
    edit_window_days: int = 7

    @property
    def id(self) -> str:
        return webhook_id(self.url)


@dataclass(frozen=True)
class Config:
    base_url: str
    request_timeout: float
    state_path: Path
    appearance: Appearance
    webhooks: tuple[WebhookConfig, ...]

    def webhook(self, name: str) -> WebhookConfig:
        for webhook in self.webhooks:
            if webhook.name == name:
                return webhook
        raise ConfigError(f"no webhook named {name!r} (known: {', '.join(w.name for w in self.webhooks)})")


_WEBHOOK_KEYS = {"backfill", "max_posts_per_run", "edit_window_days"}


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a table")
    return value


def _int(table: dict[str, Any], key: str, where: str, default: int, minimum: int = 0) -> int:
    value = table.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ConfigError(f"{where}.{key} must be an integer >= {minimum}")
    return value


def _optional_str(table: dict[str, Any], key: str, where: str) -> str | None:
    value = table.get(key)
    if value is not None and not isinstance(value, str):
        raise ConfigError(f"{where}.{key} must be a string")
    return value or None


def _parse_webhook(raw: Any, index: int, defaults: dict[str, Any], env: dict[str, str]) -> WebhookConfig | None:
    if not isinstance(raw, dict):
        raise ConfigError(f"webhooks[{index}] must be a table")
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"webhooks[{index}].name is required")
    where = f"webhook {name!r}"
    unknown = set(raw) - _WEBHOOK_KEYS - {"name", "url", "url_env", "enabled"}
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    if raw.get("enabled", True) is False:
        return None

    if "url_env" in raw:
        url = env.get(str(raw["url_env"]), "")
        if not url:
            raise ConfigError(f"{where}: environment variable {raw['url_env']} is not set")
    else:
        url = raw.get("url", "")
    if not isinstance(url, str) or not url:
        raise ConfigError(f"{where}: set either url or url_env")
    try:
        webhook_id(url)
    except ValueError as exc:
        raise ConfigError(f"{where}: {exc}") from None

    merged = {**defaults, **raw}
    return WebhookConfig(
        name=name,
        url=url,
        backfill=_int(merged, "backfill", where, 0),
        max_posts_per_run=_int(merged, "max_posts_per_run", where, 10, minimum=1),
        edit_window_days=_int(merged, "edit_window_days", where, 7),
    )


def load_config(path: Path, env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None

    source = _section(data, "source")
    discord = _section(data, "discord")
    state = _section(data, "state")
    defaults = _section(data, "defaults")
    unknown_defaults = set(defaults) - _WEBHOOK_KEYS
    if unknown_defaults:
        raise ConfigError(f"[defaults]: unknown keys {sorted(unknown_defaults)}")

    base_url = str(source.get("base_url", "https://www.ce.kmitl.ac.th")).rstrip("/")
    timeout = source.get("request_timeout", 30)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ConfigError("source.request_timeout must be a positive number")

    # Relative paths are resolved against the config file, so cron's working
    # directory does not matter.
    state_path = Path(env.get("CE_ANNOUNCE_STATE") or state.get("path", "state.db"))
    if not state_path.is_absolute():
        state_path = path.parent / state_path

    appearance = Appearance(
        color=_int(discord, "color", "discord", 0xF6871F),
        icon_url=_optional_str(discord, "icon_url", "discord"),
        username=_optional_str(discord, "username", "discord"),
        avatar_url=_optional_str(discord, "avatar_url", "discord"),
    )

    raw_webhooks = data.get("webhooks", [])
    if not isinstance(raw_webhooks, list):
        raise ConfigError("webhooks must be an array of tables ([[webhooks]])")
    webhooks = [w for i, raw in enumerate(raw_webhooks) if (w := _parse_webhook(raw, i, defaults, env))]
    names = [w.name for w in webhooks]
    if len(set(names)) != len(names):
        raise ConfigError("webhook names must be unique")
    ids = [w.id for w in webhooks]
    if len(set(ids)) != len(ids):
        raise ConfigError("the same webhook URL is configured more than once")

    return Config(
        base_url=base_url,
        request_timeout=float(timeout),
        state_path=state_path.resolve(),
        appearance=appearance,
        webhooks=tuple(webhooks),
    )
