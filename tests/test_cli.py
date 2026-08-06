"""cli.py の引数パースのテスト。"""
from __future__ import annotations

from pathlib import Path

import pytest

from hplist import cli


def _parse(argv: list[str], monkeypatch) -> dict:
    """main() を走らせ、サブコマンド関数に渡された args を辞書で返す。"""
    captured: dict = {}
    for name in ("cmd_run", "cmd_export", "cmd_fetch", "cmd_extract", "cmd_discover_urls"):
        monkeypatch.setattr(cli, name, lambda a: captured.update(vars(a)))
    monkeypatch.setattr("sys.argv", ["hplist"] + argv)
    cli.main()
    return captured


def test_options_after_subcommand(monkeypatch):
    args = _parse(["run", "--input", "data/", "--limit", "5"], monkeypatch)
    assert args["input"] == Path("data")
    assert args["limit"] == 5


def test_options_before_subcommand(monkeypatch):
    """parents= で共有した action を set_defaults が壊す退行のガード。"""
    args = _parse(["--input", "data/", "--limit", "5", "run"], monkeypatch)
    assert args["input"] == Path("data")
    assert args["limit"] == 5


def test_options_mixed_positions(monkeypatch):
    args = _parse(["--limit", "3", "export", "--output", "x.xlsx"], monkeypatch)
    assert args["limit"] == 3
    assert args["output"] == Path("x.xlsx")


def test_defaults_when_omitted(monkeypatch):
    args = _parse(["run"], monkeypatch)
    assert args["input"] == Path("data")
    assert args["db"] == Path("hplist.db")
    assert args["output"] == Path("out/doctors_nagasaki.xlsx")
    assert args["limit"] is None


def test_subcommand_required(monkeypatch):
    monkeypatch.setattr("sys.argv", ["hplist"])
    with pytest.raises(SystemExit):
        cli.main()
