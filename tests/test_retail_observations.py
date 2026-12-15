# -*- coding: utf-8 -*-
import json
from datetime import datetime, timedelta, timezone

from src.market import jsonld_offers as jo
from src.market import retail_observations as ro
from src.market import stock_history as sh

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)


def ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


def obs(store="src_a", price=100000, state="in_stock", model="MODEL1", cond="new", **kw):
    d = dict(product_id="p1", store_id=store, expected_model_number="MODEL1", observed_model_number=model, expected_jan="49",
             observed_jan="49", identity_status="match", condition=cond, price_tax_included=price, price_tax_basis="explicit",
             shipping_jpy=0, shipping_basis="store:free", membership_required=False, stock_state=state, stock_evidence="schema",
             price_observed_at=ago(hours=1), stock_checked_at=ago(hours=1), attempted_at=ago(hours=1), attempt_ok=True,
             url=f"https://{store}.example/p")
    d.update(kw)
    return ro.make_observation(**d)


TARGET = {"model_number": "MODEL1", "jan": "49"}


def test_販売店ごとの観測は別のキーで履歴に残り_上書きしない():
    h = sh.empty()
    a, b = obs("src_a", 100000), obs("src_b", 98000)
    sh.apply(h, [ro.to_history_observation(a), ro.to_history_observation(b)], now=NOW)
    assert set(h["entries"]) == {"retail:p1:src_a", "retail:p1:src_b"}
    e = h["entries"]["retail:p1:src_b"]
    assert e["price"] == 98000 and e["expected_jan"] == "49" and e["observed_jan"] == "49" and e["shipping_basis"] == "store:free"


def test_最安値は同じ商品の期限内の在庫あり新品だけから選ぶ():
    rows = [obs("src_a", 100000), obs("src_b", 90000, state="out_of_stock"), obs("src_c", 80000, model="OTHER"),
            obs("src_d", 70000, cond="used"), obs("src_e", 85000, stock_checked_at=ago(hours=30)),
            obs("src_f", 95000, membership_required=True)]
    best, skipped = ro.pick_cheapest(rows, TARGET, NOW)
    assert best["store_id"] == "src_a"
    reasons = {s["store_id"]: s["reason"] for s in skipped}
    assert reasons["src_b"] == "not_in_stock" and reasons["src_c"] == "identity_mismatch:model_number"
    assert reasons["src_d"] == "buy_condition_not_new:used" and reasons["src_f"] == "membership_required"
    assert reasons["src_e"] in ("price_expired", "stock_expired")


def test_観測した型番が無ければ採らない_設定値だけでは確定しない():
    best, skipped = ro.pick_cheapest([obs(model=None)], TARGET, NOW)
    assert best is None and skipped[0]["reason"] == "identity_unverified:model_number"


def test_他店の中央値から大きく外れた価格は異常として採らない():
    rows = [obs("src_a", 100000), obs("src_b", 102000), obs("src_c", 30000)]
    best, skipped = ro.pick_cheapest(rows, TARGET, NOW)
    assert best["store_id"] == "src_a" and skipped[0]["reason"] == "price_anomaly"


def test_取得に失敗した観測は履歴に入れない_不明なページはunknownで残す():
    assert ro.to_history_observation(obs(attempt_ok=False)) is None
    h = ro.to_history_observation(obs(state="unknown", stock_checked_at=None))
    assert h["state"] == "UNKNOWN"


HTML = '''<html><script type="application/ld+json">%s</script></html>'''


def ld(*prods):
    return HTML % json.dumps({"@graph": list(prods)}, ensure_ascii=False)


def prod(mpn, price, avail="https://schema.org/InStock", cur="JPY", **o):
    return {"@type": "Product", "name": "x", "mpn": mpn, "offers": {"@type": "Offer", "price": price, "priceCurrency": cur,
                                                                      "availability": avail, **o}}


def test_JSONLDのOfferを対象の型番の商品だけから読む():
    html = ld(prod("MODEL1", "159800"), prod("RELATED", "9800", "OutOfStock"))
    p = jo.pick_product(jo.extract_products(html), ["model1"])
    o = jo.single_offer(p)
    assert o["price"] == 159800 and o["availability"].endswith("InStock")
    assert jo.pick_product(jo.extract_products(html), ["NOPE"]) is None


def test_JSONLD_価格帯_外貨_価格なしは採らない():
    agg = {"@type": "Product", "mpn": "A", "offers": {"@type": "AggregateOffer", "lowPrice": 1, "highPrice": 9, "priceCurrency": "JPY"}}
    assert jo.single_offer(jo.pick_product(jo.extract_products(ld(agg)), ["A"])) is None
    assert jo.single_offer(jo.pick_product(jo.extract_products(ld(prod("A", "100", cur="USD"))), ["A"])) is None
    assert jo.single_offer(jo.pick_product(jo.extract_products(ld(prod("A", "0"))), ["A"])) is None
    assert jo.extract_products("<html>no ld</html>") == []
