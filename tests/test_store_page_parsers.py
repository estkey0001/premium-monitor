# -*- coding: utf-8 -*-
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from src.market import availability_classifier as ac
from src.market import store_page_parsers as sp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_retail_stock as crs  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "retail"
CANON = (FX / "canon_r5ii_2026-12-16.html").read_text(encoding="utf-8")
NIKON = (FX / "nikon_z8_2026-12-16.html").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone(timedelta(hours=9)))
URL_C = "https://store.canon.jp/online/g/g6536C001/"
URL_N = "https://nij.nikon.com/shop/g/g4960759909947/"


def _classify(p):
    return ac.classify_detail(schema_availability=p["schema_availability"], short_texts=p["short_texts"], buttons=p["buttons"])


def test_Canon_R5II_ボタンが2つあっても在庫は不明_価格と商品コードはページから読む():
    p = sp.parse_canon_store(CANON, URL_C)
    assert p["price_tax_included"] == 654500 and p["price_tax_basis"] == "explicit_tax_included_text" and p["problems"] == []
    assert p["observed"] == {"model_number": "6536C001"}                 # URL ではなくページの hidden input から
    assert {(b["hidden"], b["disabled"]) for b in p["buttons"]} == {(True, False), (False, True)}
    assert _classify(p)["reason"] == "no_evidence"                       # 非表示・disabled のボタンは根拠にならない


def test_Nikon_Z8_在庫欄が空なら不明_かごのボタンだけでは確定しない():
    p = sp.parse_nikon_direct(NIKON)
    assert p["price_tax_included"] == 575300 and p["price_tax_basis"] == "net_price_ratio_1.10" and p["observed"] == {"jan": "4960759909947"}
    assert p["short_texts"] == [] and _classify(p)["reason"] == "cart_button_only"


def test_Nikon_在庫欄に文言が入れば判定に使う():
    assert _classify(sp.parse_nikon_direct(NIKON.replace('"spec_stock_msg"></dd>', '"spec_stock_msg">在庫あり</dd>')))["state"] == ac.IN_STOCK
    assert _classify(sp.parse_nikon_direct(NIKON.replace('"spec_stock_msg"></dd>', '"spec_stock_msg">在庫なし</dd>')))["state"] == ac.OUT_OF_STOCK


# ---- 商品識別の検証（設定値と観測値を分ける） ----------------------------------------------------------------

def _collect_one(html, store, expected, parser):
    cat = {"stores": {store: {"parser": parser}}, "entries": [{"product_id": "p", "store_id": store, "url": "https://x.example/p", **expected}]}
    # 商品識別の検査が目的。取得・内部利用の許可がある取得元として扱う（許可の確認そのものは test_public_audit_e2e / test_purchase_pipeline）
    led = {"schema": "publication_ledger/1", "sources": [{
        "source_id": store, "official_domains": ["x.example"], "fetch_allowed": True, "internal_use_allowed": True, "storage_allowed": True,
        "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
        "evidence_urls": ["https://x.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
        "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}]}
    rows, status = crs.collect(cat, lambda u: (html, ""), NOW, led, cache_get=lambda u: (html, NOW.timestamp() - 60))
    return rows[0], status


def test_設定URLと表示商品の型番が違う_価格も在庫も採らない():
    other = CANON.replace('value="6536C001"', 'value="9999C999"')
    r, st = _collect_one(other, "c", {"expected_model_number": "6536C001"}, "parse_canon_store")
    assert r["observed_model_number"] == "9999C999" and r["identity_status"] == "mismatch:model_number"
    assert r["price_tax_included"] is None and r["stock_state"] == "unknown"


def test_Productが1件でも別商品のOfferなら価格を採らない():
    other = CANON.replace("/online/g/g6536C001/\",", "/online/g/g1111C001/\",")
    p = sp.parse_canon_store(other, URL_C)
    assert p["price_tax_included"] is None and "offer_url_other_product" in p["problems"]


def test_Productが複数なら価格を採らない():
    two = CANON + '<script type="application/ld+json">{"@type":"Product","name":"y","offers":{"@type":"Offer","price":"1000","priceCurrency":"JPY"}}</script>'
    p = sp.parse_canon_store(two, URL_C)
    assert p["price_tax_included"] is None and "product_count_not_one" in p["problems"]


def test_対象のOfferが無い_価格が別の商品だけにある():
    no_offer = CANON.replace('"offers":{"url":"https://store.canon.jp/online/g/g6536C001/","priceCurrency":"JPY","price":"654500"}', '"offers":[]')
    p = sp.parse_canon_store(no_offer, URL_C)
    assert p["price_tax_included"] is None and "no_target_offer" in p["problems"]


def test_JSONLDと画面の価格が食い違えば採らない():
    p = sp.parse_canon_store(CANON.replace("<b>654,500</b>", "<b>600,000</b>"), URL_C)
    assert p["price_tax_included"] is None and "price_conflict_jsonld_vs_visible" in p["problems"]


def test_税込である根拠がなければ参考扱いで採らない():
    assert sp.parse_canon_store(CANON.replace("円(税込)", "円"), URL_C)["price_tax_included"] is None
    p = sp.parse_nikon_direct(NIKON.replace("523,000円", "500,000円"))
    assert p["price_tax_included"] is None and "tax_basis_missing" in p["problems"]


def test_対象JANが異なれば採らない():
    r, _ = _collect_one(NIKON, "n", {"expected_jan": "4960759000000"}, "parse_nikon_direct")
    assert r["identity_status"] == "mismatch:jan" and r["price_tax_included"] is None


def test_設定のJANはページで確認済みのJANとして保存されない():
    r, _ = _collect_one(CANON, "c", {"expected_model_number": "6536C001", "expected_jan": "4549292229141"}, "parse_canon_store")
    assert r["expected_jan"] == "4549292229141" and r["observed_jan"] is None and r["identity_status"] == "match"   # 型番だけで一致


def test_観測が1つも無ければ未確認で採らない():
    r, _ = _collect_one("<html></html>", "c", {"expected_model_number": "6536C001"}, "parse_canon_store")
    assert r["identity_status"] == "unverified" and r["price_tax_included"] is None


def test_カタログの2店は実装済みのパーサーを指す():
    cat = yaml.safe_load(crs.CATALOG.read_text(encoding="utf-8"))
    for s in cat["stores"].values():
        assert hasattr(sp, s["parser"])
    assert all(e["url"].startswith("https://") and any(k.startswith("expected_") for k in e) for e in cat["entries"])
