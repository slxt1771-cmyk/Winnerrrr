from bot.envfile import load_env, parse_env


def test_parse_env_matches_systemd_simple_syntax():
    text = """# comment
ALPACA_API_KEY="PKABC123"
ALPACA_SECRET_KEY='s3cr=et'
export ALERT_NTFY_TOPIC=my-topic
ALPACA_PAPER = true

BROKEN LINE
EMPTY=
"""
    assert parse_env(text) == {"ALPACA_API_KEY": "PKABC123", "ALPACA_SECRET_KEY": "s3cr=et",
                               "ALERT_NTFY_TOPIC": "my-topic", "ALPACA_PAPER": "true", "EMPTY": ""}


def test_load_env_never_overrides_existing(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("A=from_file\nB=from_file\n")
    monkeypatch.setenv("A", "from_env")
    monkeypatch.delenv("B", raising=False)
    load_env(tmp_path / ".env")
    import os
    assert os.environ["A"] == "from_env" and os.environ["B"] == "from_file"
    assert load_env(tmp_path / "missing") == {}
    os.environ.pop("B")   # set by load_env, not by monkeypatch: clean up so it can't leak
