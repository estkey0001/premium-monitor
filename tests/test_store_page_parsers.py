# -*- coding: utf-8 -*-
from pathlib import Path

from src.market import availability_classifier as ac
from src.market import store_page_parsers as sp

FX = Path(__file__).parent / "fixtures" / "retail"


def _classify(p, **extra):
    return ac.classify_detail(schema_availability=p["schema_availability"], short_texts=p["short_texts"], buttons=p["buttons"], **extra)


def test_Canon_R5II_ボタンが2つあっても在庫は不明のまま():
    p = sp.parse_canon_store((FX / "canon_r5ii_2026-12-16.html").read_text(encoding="utf-8"), "https://store.canon.jp/online/g/g6536C001/")
    assert p["price_tax_included"] == 654500 and p["identifiers"] == ["6536C001"]
    assert {(b["hidden"], b["disabled"]) for b in p["buttons"]} == {(True, False), (False, True)}
    d = _classify(p)
    assert d["state"] == ac.UNKNOWN and d["reason"] == "no_evidence"          # 非表示・disabled のボタンは根拠にならない


def test_Nikon_Z8_在庫欄が空なら不明_かごのボタンだけでは確定しない():
    p = sp.parse_nikon_direct((FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8"))
    assert p["price_tax_included"] == 575300 and p["identifiers"] == ["4960759909947"] and p["short_texts"] == []
    d = _classify(p, target={"jan": "4960759909947"}, observed=p["observed"])
    assert d["state"] == ac.UNKNOWN and d["reason"] == "cart_button_only"


def test_Nikon_在庫欄に文言が入れば判定に使う():
    html = (FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8").replace('"spec_stock_msg"></dd>', '"spec_stock_msg">在庫あり</dd>')
    assert _classify(sp.parse_nikon_direct(html))["state"] == ac.IN_STOCK
    soldout = (FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8").replace('"spec_stock_msg"></dd>', '"spec_stock_msg">在庫なし</dd>')
    assert _classify(sp.parse_nikon_direct(soldout))["state"] == ac.OUT_OF_STOCK


def test_JANが違えば商品不一致で不明():
    p = sp.parse_nikon_direct((FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8"))
    d = _classify(p, target={"jan": "4960759000000"}, observed=p["observed"])
    assert d["state"] == ac.UNKNOWN and d["reason"] == "product_mismatch:jan"


def test_収集の入口_観測が販売店別に保存され_履歴と利益判定の入力まで届く(tmp_path):
    """collect_retail_stock の入口 → retail_observations → 在庫履歴（update_stock_history と同じ変換）。"""
    import sys
    from datetime import datetime, timedelta, timezone
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import collect_retail_stock as crs
    from src.market import retail_observations as ro
    from src.market import stock_history as sh
    pages = {"https://store.canon.jp/online/g/g6536C001/": (FX / "canon_r5ii_2026-12-16.html").read_text(encoding="utf-8"),
             "https://nij.nikon.com/shop/g/g4960759909947/": (FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8")}
    fetch = lambda u: (pages.get(u), "" if u in pages else "site_blocked")      # noqa: E731
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone(timedelta(hours=9)))
    import yaml
    cat = yaml.safe_load(crs.CATALOG.read_text(encoding="utf-8"))
    rows, status = crs.collect(cat, fetch, now)
    assert {r["store_id"]: r["price_tax_included"] for r in rows} == {"src_canon_official": 654500, "src_nikon_direct": 575300}
    assert all(r["stock_state"] == "unknown" and r["stock_checked_at"] is None for r in rows)      # 在庫の根拠なし
    assert status["prod_z8@src_nikon_direct"] == "unknown:cart_button_only"
    h = sh.empty()
    sh.apply(h, [x for x in (ro.to_history_observation(r) for r in rows) if x], now=now)
    assert h["entries"] == {}                                    # 在庫が不明の観測は履歴に入れない（古い値を新しく見せない）
    # 在庫あり表示が出たら、販売店別のキーで履歴に入り、最安値の選択まで届く
    pages["https://nij.nikon.com/shop/g/g4960759909947/"] = pages["https://nij.nikon.com/shop/g/g4960759909947/"].replace(
        '"spec_stock_msg"></dd>', '"spec_stock_msg">在庫あり</dd>')
    rows, _ = crs.collect(cat, fetch, now)
    z8 = [r for r in rows if r["product_id"] == "prod_z8"][0]
    sh.apply(h, [ro.to_history_observation(z8)], now=now)
    assert h["entries"]["retail:prod_z8:src_nikon_direct"]["state"] == "IN_STOCK"
    z8["condition"] = "new"                                      # 状態は登録（根拠つき）で与えたときだけ
    best, _ = ro.pick_cheapest([z8], {"jan": "4960759909947"}, now)
    assert best["price_tax_included"] == 575300


def test_取得に失敗した行は作らない(tmp_path):
    import sys
    from datetime import datetime, timedelta, timezone
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import collect_retail_stock as crs
    import yaml
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone(timedelta(hours=9)))
    rows, status = crs.collect(yaml.safe_load(crs.CATALOG.read_text(encoding="utf-8")), lambda u: (None, "site_blocked"), now)
    assert rows == [] and set(status.values()) == {"site_blocked"}
