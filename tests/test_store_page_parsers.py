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
