# -*- coding: utf-8 -*-
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.market import publication_guard as pg

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)


def entry(sid="shop", **kw):
    e = {"source_id": sid, "official_domains": ["shop.example"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": ["https://shop.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2027-06-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


def led(*entries):
    return {"schema": "publication_ledger/1", "sources": list(entries)}


def test_台帳が無い_空_未登録は非公開():
    assert pg.classify_source(None, "shop", NOW) == pg.PRIVATE_RAW
    assert pg.classify_source(led(), "shop", NOW) == pg.PRIVATE_RAW
    assert pg.classify_source(led(entry("other")), "shop", NOW) == pg.PRIVATE_RAW
    assert pg.public_row({"price": 1}, None, "shop", NOW) is None


@pytest.mark.parametrize("kw,expect", [
    (dict(approval_status="pending"), pg.PRIVATE_RAW),
    (dict(expires_at="2026-12-01T00:00:00+09:00"), pg.PRIVATE_RAW),                       # 期限切れ
    (dict(fetch_allowed=False), pg.PRIVATE_RAW),
    (dict(storage_allowed=False), pg.INTERNAL),
    (dict(), pg.EVIDENCE_URL_ONLY),
    (dict(aggregate_publish_allowed=True, aggregate_kinds=["max"]), pg.AGGREGATE_ONLY),
    (dict(price_republish_allowed=True), pg.PRICE_PUBLIC),
])
def test_許可は独立に判定され_区分が決まる(kw, expect):
    assert pg.classify_source(led(entry(**kw)), "shop", NOW) == expect


def test_公開の許可だけがtrueでも取得_保存の禁止を打ち消さない():
    only_pub = led(entry(fetch_allowed=False, storage_allowed=False, price_republish_allowed=True))
    assert not pg.can_fetch(only_pub, "shop", NOW) and not pg.can_store(only_pub, "shop", NOW)
    assert not pg.can_publish_price(only_pub, "shop", NOW) and pg.public_row({"price": 1}, only_pub, "shop", NOW) is None
    no_storage = led(entry(storage_allowed=False, price_republish_allowed=True))
    assert not pg.can_publish_price(no_storage, "shop", NOW)


def test_公開用の行は_公開許可ごとに独立して項目を選ぶ():
    row = {"product_id": "p", "price": 100, "price_tax_included": 100, "price_observed_at": "x", "url": "https://shop.example/p",
           "stock_checked_at": "x", "shipping_jpy": 0, "state": "IN_STOCK"}
    assert pg.public_row(row, led(entry()), "shop", NOW) is None                        # 内部保存のみ: 行そのものを出さない
    assert pg.public_row(row, led(entry(evidence_url_publish_allowed=True)), "shop", NOW) is None    # URL の許可だけでは出さない
    assert pg.public_row(row, led(entry(aggregate_publish_allowed=True, aggregate_kinds=["max"])), "shop", NOW) is None
    stock = pg.public_row(row, led(entry(stock_publish_allowed=True)), "shop", NOW)     # 在庫・商品情報だけ
    assert stock == {"product_id": "p", "state": "IN_STOCK", "stock_checked_at": "x"}
    price = pg.public_row(row, led(entry(price_republish_allowed=True)), "shop", NOW)   # 価格だけ（URL の許可なし）
    assert price["price"] == 100 and "url" not in price and "shipping_jpy" in price
    assert not ({"state", "stock_state", "stock_checked_at", "purchase_limit", "condition"} & set(price))  # 価格だけなら在庫・条件は出ない
    full = pg.public_row(row, led(entry(price_republish_allowed=True, evidence_url_publish_allowed=True)), "shop", NOW)
    assert full["url"] == "https://shop.example/p"
    other = dict(row, url="https://evil.example/p")
    assert "url" not in pg.public_row(other, led(entry(price_republish_allowed=True, evidence_url_publish_allowed=True)), "shop", NOW)


def test_実際の台帳は承認済みの取得元が0件でこのPRは価格を公開しない():
    ledger = pg.load_ledger()
    assert ledger is not None
    assert not [s for s in ledger["sources"] if s["approval_status"] == "approved"]
    public = ROOT / "exports" / "retail_observations" / "latest.json"
    if public.exists():
        for r in json.loads(public.read_text(encoding="utf-8")).get("observations", []):
            assert not any(k in r and r[k] not in (None, "") for k in ("price_tax_included", "price_observed_at", "stock_checked_at"))


# ---- 新規公開を防ぐ: この変更で追加・更新する公開ファイルに、許可のない取得元の個別価格を書かない -------------------------
SHOPS = re.compile(r"買取商店|kaitorishouten|kaitori_shouten")
YEN = re.compile(r"\d{2,3},\d{3}\s*円|¥\s*\d{2,3},\d{3}|[^\d]\d{5,6}[^\d]")
SCANNED = ["internal/audits/2026-12-15_購入側の取得", "internal/audits/2026-12-16_公開範囲", "exports/retail_observations",
           "data/purchase_channel_conditions.json", "data/purchase_channel_conditions.proposed.json",
           "data/publication_ledger.json", "tests/fixtures/retail"]


def _files():
    for rel in SCANNED:
        p = ROOT / rel
        if p.is_file():
            yield p
        elif p.is_dir():
            yield from (f for f in p.rglob("*") if f.is_file())


def test_新規の公開ファイルに許可のない買取店の個別価格や商品ページURLを書かない():
    ledger = pg.load_ledger()
    allowed = pg.can_publish_price(ledger, "kaitori_shouten", NOW)
    bad = []
    for f in _files():
        for i, ln in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if SHOPS.search(ln) and (YEN.search(ln) or "kaitorishouten-co.jp/products/detail" in ln) and not allowed:
                bad.append(f"{f.relative_to(ROOT)}:{i}")
    assert not bad, bad


SENT = {"key": "K", "product_id": "P", "product_name": "N", "price": 111, "shipping_jpy": 222, "price_observed_at": "T1",
        "state": "IN_STOCK", "stock_state": "S", "stock_checked_at": "T2", "purchase_limit": "LIM", "condition": "COND",
        "membership_required": True, "stock_evidence": "EVID", "url": "https://shop.example/p", "source_url": "https://shop.example/p",
        "extra_note": "価格111円・在庫あり"}
PRICE_ONLY = {"price", "shipping_jpy", "price_observed_at"}
STOCK_ONLY = {"state", "stock_state", "stock_checked_at", "purchase_limit", "condition", "membership_required", "stock_evidence"}


@pytest.mark.parametrize("price,stock,url", [(p, s, u) for p in (0, 1) for s in (0, 1) for u in (0, 1)])
def test_許可の組み合わせごとに公開される項目の種類が決まる(price, stock, url):
    e = entry(price_republish_allowed=bool(price), stock_publish_allowed=bool(stock), evidence_url_publish_allowed=bool(url))
    out = pg.public_row(dict(SENT), led(e), "shop", NOW)
    if not (price or stock):
        assert out is None
        return
    keys = set(out)
    assert (PRICE_ONLY <= keys) == bool(price) and not (not price and PRICE_ONLY & keys)
    assert (STOCK_ONLY <= keys) == bool(stock) and not (not stock and STOCK_ONLY & keys)
    assert ("url" in keys) == bool(url) and ("source_url" in keys) == bool(url)
    assert "extra_note" not in keys                                                       # 未知の項目は出さない
    dumped = json.dumps(out, ensure_ascii=False)
    if not price:
        assert "111" not in dumped and "222" not in dumped and "T1" not in dumped          # 他の項目へ埋め込まれない
    if not stock:
        assert "EVID" not in dumped and "LIM" not in dumped and "COND" not in dumped and "T2" not in dumped
