# -*- coding: utf-8 -*-
"""新商品の発見 → 逆引き（買取との照合）→ 監視計画 → 利益判定 → 通知候補（配信しない）が、通常の入口の出力でつながっていることを確かめる（合成データ）。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import discover_market as dm  # noqa: E402
import internal_monitor as im  # noqa: E402
from src.market import synthetic_permissions as sp  # noqa: E402
from tests.test_discover_market import CSV, JSONLD, MANUAL, RSS  # noqa: E402
from tests.test_internal_monitor import make_root  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)


def test_発見した商品が_逆引き_監視計画_通知候補まで届き_マスターに入らず_配信しない(tmp_path):
    root = make_root(tmp_path)
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "a.rss.xml").write_text(RSS, encoding="utf-8")
    (samples / "b.jsonld.html").write_text(JSONLD, encoding="utf-8")
    (samples / "c.csv").write_text(CSV, encoding="utf-8")
    (tmp_path / "m.csv").write_text(MANUAL, encoding="utf-8")
    res = dm.run(NOW, samples=samples, manual_csv=tmp_path / "m.csv", permissions=sp.synthetic(), root=root)
    assert res["candidates"] and res["input"]["signals"] >= 1 and "format_status" in res["input"]
    assert all(c["registered_in_master"] is False for c in res["candidates"])
    out = im.run(NOW, acquisition_rows=[], plan_only=True, root=root, ledger=None, market_candidates=res)
    assert out["market_plan"] and all(m["stage"] == "plan_only_until_registered" and m["registered_in_master"] is False for m in out["market_plan"])
    assert out["executable"] == []                                        # 購入できる在庫の確認が無い候補は、実行可能にしない
    assert out["notify"] is False and out["delivered"] is False
    assert all(n["notify"] is False and n["delivered"] is False for n in out["notification_candidates"])
