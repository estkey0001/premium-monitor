# -*- coding: utf-8 -*-
"""購入側の利益判定（purchase_pipeline・product_acquisition_status）が、定時実行（daily_lp.yml）から実際に呼ばれることと、
その出力が非公開の場所だけで、通知の配信に渡らないことを確かめる。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
WF = (ROOT / ".github" / "workflows" / "daily_lp.yml").read_text(encoding="utf-8")


def _step(name_part: str) -> str:
    parts = WF.split("      - name: ")
    return next(p for p in parts[1:] if p.startswith(name_part))


def test_定時実行は_販売店取得_在庫履歴_利益判定の順に呼ぶ():
    i_collect = WF.index("scripts/collect_retail_stock.py")
    i_hist = WF.index("scripts/update_stock_history.py")
    i_status = WF.index("scripts/product_acquisition_status.py")
    assert i_collect < i_hist < i_status


def test_利益判定の出力は非公開の場所だけで_通知や公開の手順に渡らない():
    step = _step("Purchase-side profit status")
    assert ".private/product_acquisition_status.json" in step and "secrets." not in step
    for ln in step.splitlines():
        if "--json" in ln or "--md" in ln:
            assert "exports/" not in ln and "docs/" not in ln
    assert not any(".private" in ln for ln in WF.splitlines() if "git add" in ln)
    # 通知の手順（generate_notifications / dispatch）は、利益判定の出力を読まない
    for f in ("scripts/generate_notifications.py",):
        txt = (ROOT / f).read_text(encoding="utf-8")
        assert "product_acquisition_status" not in txt and "purchase_candidates" not in txt


def test_利益判定の集計は通知候補を作るが_配信しない():
    import product_acquisition_status as pas
    d = pas.build()
    assert d["candidates_delivered"] is False
    assert all(c["notify"] is False for c in d["purchase_candidates"])
