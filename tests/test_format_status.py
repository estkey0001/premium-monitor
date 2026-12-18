# -*- coding: utf-8 -*-
"""10 形式の状態（パーサー実装 / 通常 CLI / 自動取得の入口 / 実データ検証 / 本番稼働）を、実装から計算して確認する。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from src.market import discovery_inputs as di  # noqa: E402
from src.market import format_status as fs  # noqa: E402


def test_10形式のパーサーは実在し_実データと本番は0():
    st = fs.status(ROOT)
    assert set(st["formats"]) == set(di.FORMATS) and len(st["formats"]) == 10
    assert st["counts"]["parser_implemented"] == 10
    assert st["counts"]["real_data_verified"] == 0 and st["counts"]["production_running"] == 0       # 取得元の承認が 0 件
    assert st["counts"]["cli_available"] == 9 and not st["formats"]["official_api_json"]["cli_available"]
    assert st["counts"]["auto_fetch_connected"] == 4 and st["enabled_sources"] == 0


def test_CLIの分岐とCLI_ROUTESが一致する():
    import discover_market as dm
    import inspect
    src = inspect.getsource(dm.load_signals)
    for suffix in set(fs.CLI_ROUTES.values()):
        assert f'"{suffix}"' in src, suffix


def test_固定の対応済み10の数値をスクリプトが出さない():
    assert "formats_supported" not in (ROOT / "scripts" / "discover_market.py").read_text(encoding="utf-8")
