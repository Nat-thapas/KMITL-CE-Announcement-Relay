from pathlib import Path

import pytest

from ce_announce.config import ConfigError, load_config

URL = "https://discord.com/api/webhooks/123/abc-DEF"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_and_overrides(tmp_path):
    path = write(
        tmp_path,
        f"""
[defaults]
backfill = 2
[[webhooks]]
name = "a"
url = "{URL}"
[[webhooks]]
name = "b"
url_env = "HOOK_B"
edit_window_days = 0
[[webhooks]]
name = "off"
url_env = "UNSET"
enabled = false
""",
    )
    config = load_config(path, env={"HOOK_B": "https://discord.com/api/webhooks/456/tok?thread_id=9"})
    a, b = config.webhooks
    assert (a.backfill, a.edit_window_days, a.id) == (2, 7, "123")
    assert (b.backfill, b.edit_window_days, b.id) == (2, 0, "456")
    assert config.state_path == (tmp_path / "state.db").resolve()
    assert config.appearance.color == 0xF6871F


def test_missing_env_var(tmp_path):
    path = write(tmp_path, '[[webhooks]]\nname = "a"\nurl_env = "NOPE"\n')
    with pytest.raises(ConfigError, match="NOPE"):
        load_config(path, env={})


def test_invalid_url_and_unknown_key(tmp_path):
    with pytest.raises(ConfigError, match="webhook URL"):
        load_config(write(tmp_path, '[[webhooks]]\nname = "a"\nurl = "https://example.com"\n'), env={})
    with pytest.raises(ConfigError, match="unknown keys"):
        load_config(write(tmp_path, f'[[webhooks]]\nname = "a"\nurl = "{URL}"\nbackfil = 1\n'), env={})


def test_duplicate_webhook(tmp_path):
    text = f'[[webhooks]]\nname = "a"\nurl = "{URL}"\n[[webhooks]]\nname = "b"\nurl = "{URL}"\n'
    with pytest.raises(ConfigError, match="more than once"):
        load_config(write(tmp_path, text), env={})


def test_state_path_env_override(tmp_path):
    config = load_config(write(tmp_path, ""), env={"CE_ANNOUNCE_STATE": str(tmp_path / "x" / "s.db")})
    assert config.state_path == (tmp_path / "x" / "s.db").resolve()
