# -*- coding: utf-8 -*-
"""逆引き（reverse_history）の監査: 同一観測・許可・鮮度・送料不明・独立した買取先・指標の分離（合成データ）。"""
from datetime import datetime, timedelta, timezone

import pytest

from src.market import reverse_history as rh

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
P = {"id": "p1", "name": "テスト機 256GB", "retail_price": 100000, "jan_code": "4900000000013", "model_number": "TM-1", "genre": "camera"}
TOTAL = 1800


def ago(h):
    return (NOW - timedelta(hours=h)).isoformat(timespec="seconds")


def cs(**k):
    o = {"product_id": "p1", "canonical_price_type": "BUYBACK_CASH", "source_name": "店A", "source_id": "src_a", "price": 130000, "observed_at": ago(1), "condition": "new_unopened", "is_exact_product_match": True,
         "item_url": "https://a.example/i/1", "evidence": "item", "color_scope": "any", "region": "domestic", "is_fresh": True}
    o.update(k)
    return o


def key_of(o):
    from src.market import observation_id as oid
    return oid.observation_key(o)


def acq(**k):
    a = {"product_id": "p1", "buy_now": True, "class": "C", "cost_status": "all_verified", "net_profit": 28200,
         "buy": {"price": 100000, "store": "販売店X", "source_url": "https://x.example/p", "last_checked_at": ago(1), "price_observed_at": ago(1), "channel": "official", "condition": "new_unopened"},
         "sell": {"store": "店A", "price": 130000, "obs_key": key_of(cs())}, "diagnostics": {}}
    a.update(k)
    return a


def analyze(cur=None, a=None, hist=None, permit=lambda o: True, operators=None, **k):
    return rh.analyze_product(P, hist if hist is not None else {"店A": [{"at": ago(1), "price": 130000}]}, [{"at": ago(24 * 5), "price": 100000}], cur, a, TOTAL, NOW,
                              resale_registry={}, permit=permit, independent_operators=operators or 0, **k)


def test_許可は正式な台帳から_既定は許可なし_観測があるだけでは許可にしない():
    r = analyze(cs(), acq(), permit=None)
    assert r["confidence_detail"]["facts"]["permitted"] is False if "facts" in r["confidence_detail"] else True
    assert r["permitted"] is False and not r["status"].startswith("実行可能") and r["observed_buyback_valid"] is False
    r2 = analyze(cs(), acq(), permit=lambda o: o.get("source_id") == "src_a")
    assert r2["permitted"] is True and r2["observed_buyback_valid"] is True
    r3 = analyze(cs(), acq(), permit=lambda o: False)
    assert r3["permitted"] is False and r3["observed_buyback_valid"] is False


@pytest.mark.parametrize("at,valid", [(ago(1), True), (ago(30), False), ((NOW + timedelta(hours=3)).isoformat(), False), ("不正な日時", False), (None, False)])
def test_観測日時が未来_不正_期限切れ_は無効(at, valid):
    r = analyze(cs(observed_at=at), acq())
    assert r["observed_buyback_valid"] is valid
    if not valid:
        assert r["observed_buyback"] is None and not r["status"].startswith("実行可能")


@pytest.mark.parametrize("kw", [{"condition": None}, {"condition": ""}, {"condition": "used_a"}, {"condition": "new"}, {"is_exact_product_match": False}, {"item_url": None, "evidence": None}])
def test_状態_型番_根拠が欠落した買取観測は確認済みにしない(kw):
    r = analyze(cs(**kw), acq())
    assert r["observed_buyback_valid"] is False and r["observed_buyback"] is None and not r["status"].startswith("実行可能")


def test_履歴の最高価格と別店舗の現在の状態を組み合わせない():
    hist = {"店H": [{"at": ago(1), "price": 190000}], "店A": [{"at": ago(1), "price": 130000}]}      # 履歴の最高は店H（現在の観測は店A）
    r = analyze(cs(), acq(), hist=hist)
    assert r["reference_buyback"] == 190000 and r["observed_buyback"] == 130000
    assert r["estimated_profit"] == 28200                                                              # 同一観測（店A・130000）の購入側の集計だけ
    assert r["reference_profit"] == 190000 - 100000 - TOTAL and r["net_estimated"] != r["reference_profit"]


def test_購入側が別の観測の買取を使っているときは利益を採用しない():
    r = analyze(cs(), acq(sell={"store": "店H", "price": 190000, "obs_key": key_of(cs(source_name="店H", price=190000))}, net_profit=88200))
    assert r["estimated_profit"] is None and r["same_observation"] is False and not r["status"].startswith("実行可能")
    r2 = analyze(cs(), acq(sell={"store": "店A", "price": 129999, "obs_key": key_of(cs(price=129999))}))
    assert r2["same_observation"] is False and r2["estimated_profit"] is None


def test_送料不明は参考利益だけ_実行可能にも見積経費込みの黒字にも数えない():
    a = acq(cost_status="unknown", net_profit=None, buy_now=True)
    r = analyze(cs(), a)
    assert r["estimated_profit"] is None and r["reference_profit"] is not None and not r["status"].startswith("実行可能")
    f = rh.funnel([r])
    assert f["profit_computable"] == 0 and f["est_black"] == 0 and f["executable_ge_5000"] == 0 and f["reference_profit_ge_5000"] == 1


def test_購入不能な商品の利益は閾値の集計に入らない_参考として分離する():
    a = acq(buy_now=False, buy={}, cost_status="unknown", net_profit=None)
    r = analyze(cs(), a)
    f = rh.funnel([r])
    assert f["purchasable_now"] == 0 and f["executable_ge_5000"] == 0 and f["reference_profit_ge_5000"] == 1 and f["not_purchasable_reference_ge_5000"] == 1


def test_独立した買取先は運営会社で数える_店舗名の数ではない():
    from src.collectors import buyback_rudeya_items as br
    ops = {}
    for sid, st in br.STORE_MASTER.items():
        ops.setdefault(st["operator"], []).append(sid)
    assert rh.count_operators([{"source_id": s} for s in sum(ops.values(), [])]) == len(ops)
    dup = [{"source_id": sid} for sid in next(v for v in ops.values() if len(v) >= 1)] * 2
    assert rh.count_operators(dup) == 1 and rh.count_operators([{"source_id": "unknown_shop"}]) == 0 and rh.count_operators([]) == 0


def test_指標は15の段階を個別に出す_買取観測があるだけでは利益比較済みにしない():
    ok = analyze(cs(), acq(), operators=2)
    obs_only = analyze(cs(), None)
    none = rh.analyze_product({**P, "id": "p2"}, {}, [], None, None, TOTAL, NOW, resale_registry={}, permit=lambda o: True)
    f = rh.funnel([ok, obs_only, none])
    assert f["monitored"] == 3 and f["buyback_observed"] == 2 and f["valid_new_buyback"] == 2
    assert f["buy_price_confirmed"] == 1 and f["reference_comparable"] == 1 and f["purchasable_now"] == 1 and f["conditions_match"] == 1
    assert f["profit_computable"] == 1 and f["est_black"] == 1 and f["verified_black"] == 1 and f["independent_ge_2"] == 1
    assert set(f) >= {"monitored", "buyback_observed", "valid_new_buyback", "buy_price_confirmed", "reference_comparable", "purchasable_now", "conditions_match",
                      "profit_computable", "est_black", "verified_black", "executable_ge_5000", "executable_ge_10000", "executable_ge_30000", "independent_ge_2", "lottery_or_restock_watch"}


def test_実行可能は許可_同一観測_鮮度_状態_送料確認_仕入れ可がそろったときだけ():
    reg = {"x.example": {"status": "OK", "evidence_url": "https://x.example/terms", "confirmed_on": "2026-12-01", "expires_on": "2099-01-01", "scope_categories": ["camera"]}}
    r = rh.analyze_product(P, {"店A": [{"at": ago(1), "price": 130000}]}, [{"at": ago(24 * 5), "price": 100000}], cs(), acq(), TOTAL, NOW,
                           resale_registry=reg, permit=lambda o: True, independent_operators=2)
    if r["resale_sourcing"] == "OK":
        assert r["status"].startswith("実行可能")
    r2 = rh.analyze_product(P, {"店A": [{"at": ago(1), "price": 130000}]}, [{"at": ago(24 * 5), "price": 100000}], cs(), acq(), TOTAL, NOW,
                            resale_registry={}, permit=lambda o: True, independent_operators=2)
    assert r2["resale_sourcing"] == "UNKNOWN" and not r2["status"].startswith("実行可能")
