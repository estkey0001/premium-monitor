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
    d = dict(product_id="p1", store_id=store, model_number=model, jan="4900000000000", capacity="256GB", color="黒",
             condition=cond, price_tax_included=price, shipping_jpy=0, shipping_basis="store:free", stock_state=state,
             stock_evidence="schema", price_observed_at=ago(hours=1), stock_checked_at=ago(hours=1),
             url=f"https://{store}.example/p")
    d.update(kw)
    return ro.make_observation(**d)


TARGET = {"model_number": "MODEL1", "capacity": "256GB", "color": "黒"}


def test_販売店ごとの観測は別のキーで履歴に残り_上書きしない():
    h = sh.empty()
    a, b = obs("src_a", 100000), obs("src_b", 98000)
    sh.apply(h, [ro.to_history_observation(a), ro.to_history_observation(b)], now=NOW)
    assert set(h["entries"]) == {"retail:p1:src_a", "retail:p1:src_b"}
    assert h["entries"]["retail:p1:src_b"]["price"] == 98000 and h["entries"]["retail:p1:src_b"]["jan"] == "4900000000000"
    assert h["entries"]["retail:p1:src_a"]["shipping_basis"] == "store:free"


def test_最安値は同じ商品の期限内の在庫あり新品だけから選ぶ():
    rows = [obs("src_a", 100000), obs("src_b", 90000, state="out_of_stock"), obs("src_c", 80000, model="OTHER"),
            obs("src_d", 70000, cond="used"), obs("src_e", 85000, stock_checked_at=ago(hours=30)),
            obs("src_f", 95000, membership_required=True)]
    best, skipped = ro.pick_cheapest(rows, TARGET, NOW)
    assert best["store_id"] == "src_a"
    reasons = {s["store_id"]: s["reason"] for s in skipped}
    assert reasons == {"src_b": "not_in_stock_now", "src_c": "identity_mismatch:model_number", "src_d": "condition_not_new",
                       "src_e": "stale_or_untimed", "src_f": "membership_required"}


def test_型番が観測に無ければ採らない_類似では確定しない():
    best, skipped = ro.pick_cheapest([obs(model=None)], TARGET, NOW)
    assert best is None and skipped[0]["reason"] == "identity_unverified:model_number"


def test_他店の中央値から大きく外れた価格は異常として採らない():
    rows = [obs("src_a", 100000), obs("src_b", 102000), obs("src_c", 30000)]
    best, skipped = ro.pick_cheapest(rows, TARGET, NOW)
    assert best["store_id"] == "src_a" and skipped[0]["reason"] == "price_anomaly"


def test_在庫が不明な観測は履歴に入れない():
    assert ro.to_history_observation(obs(state="unknown")) is None
    assert ro.to_history_observation(obs(stock_checked_at=None)) is None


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
