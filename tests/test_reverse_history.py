# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from src.market import reverse_history as rh

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
TODAY = NOW.date()


def pts(prices_by_offset):
    return [{"at": (TODAY - timedelta(days=o)).isoformat(), "price": p} for o, p in prices_by_offset.items()]


def test_日ごとの最後の価格で_正でない値と日付不正を捨てる():
    d = rh.daily([{"at": "2026-12-01T09:00:00+09:00", "price": 100}, {"at": "2026-12-01T18:00:00+09:00", "price": 120},
                  {"at": "2026-12-02", "price": 0}, {"at": "x", "price": 5}, {"at": "2026-12-03", "price": True}])
    assert d == {rh._day("2026-12-01"): 120}


def test_観測日数が足りない窓は中央値を出さない():
    dm = rh.daily(pts({0: 100, 1: 110}))
    w = rh.window(dm, TODAY, 7)
    assert w["observed_days"] == 2 and w["sufficient"] is False and w["median"] is None and (w["min"], w["max"]) == (100, 110)
    assert rh.window(rh.daily(pts({0: 100, 1: 110, 2: 120})), TODAY, 7)["median"] == 110
    assert rh.window({}, TODAY, 30)["min"] is None


def test_過去の高い買取と現在の低い公式を混ぜない_その日時点の公式と比べる():
    retail = rh.daily([{"at": (TODAY - timedelta(days=40)).isoformat(), "price": 100000},
                       {"at": (TODAY - timedelta(days=10)).isoformat(), "price": 150000}])      # 10日前に公式が値上げ
    bb = rh.daily(pts({30: 120000, 20: 120000, 5: 120000}))
    over = rh.over_list_days(bb, retail, 90000, TODAY, 90)
    assert [o["date"] for o in over] == [(TODAY - timedelta(days=30)).isoformat(), (TODAY - timedelta(days=20)).isoformat()]
    assert all(o["official"] == 100000 for o in over)                 # 30・20日前は当時の公式（100,000円）。現在の150,000円とは比べない
    assert not any(o["date"] == (TODAY - timedelta(days=5)).isoformat() for o in over)   # 5日前は公式150,000円に対して下回る


def test_公式の履歴が無い日は現行価格だけで比べ_根拠を分ける():
    o = rh.over_list_days(rh.daily(pts({3: 130000})), {}, 120000, TODAY, 30)
    assert o and o[0]["basis"] == "current_only" and o[0]["gap"] == 10000
    assert rh.official_asof({}, None, TODAY) == (None, "none")


def test_急上昇と価格差の縮小():
    bb = rh.daily(pts({29: 100000, 25: 100000, 20: 100000, 15: 100000, 10: 100000, 1: 115000}))
    assert rh.surge(bb, TODAY)["ratio"] >= 1.1
    assert rh.surge(rh.daily(pts({1: 115000, 20: 100000})), TODAY) is None            # 以前の観測が足りなければ判定しない
    retail = rh.daily(pts({30: 100000}))
    bb2 = rh.daily(pts({28: 120000, 24: 120000, 20: 120000, 15: 120000, 0: 105000}))
    t = rh.gap_trend(bb2, retail, None, TODAY)
    assert t["narrowed"] is True and t["current_gap"] == 5000


def test_仕入れ上限は経費を引き_経費不明ならNone():
    assert rh.limits(240000, 1800) == {"max_buy_for_0": 238200, "max_buy_for_5000": 233200, "max_buy_for_10000": 228200, "max_buy_for_30000": 208200}
    assert rh.limits(240000, None)["max_buy_for_0"] is None and rh.limits(None, 1800)["max_buy_for_0"] is None


def test_評価の基準_信頼度():
    assert rh.tier(30000, 0.85) == "S" and rh.tier(30000, 0.75) == "A" and rh.tier(10000, 0.70) == "A"
    assert rh.tier(10000, 0.69) == "B" and rh.tier(5000, 0.0) == "B" and rh.tier(4999, 1) == "below" and rh.tier(None, 1) == "none"


def _analyze(sell_pts, retail_pts, current=None, acq=None, msrp=100000):
    p = {"id": "p", "name": "商品", "genre": "camera", "retail_price": msrp}
    return rh.analyze_product(p, {"買取A": sell_pts}, retail_pts, current, acq, 1800, NOW)


NEWOBS = {"condition": "new_unopened", "confidence": "high"}


def test_購入可能でない商品は実行可能にならず_転売不可の経路は除外():
    sell = pts({0: 140000, 1: 140000, 2: 140000})
    retail = pts({0: 100000})
    r = _analyze(sell, retail, NEWOBS, {"buy_now": False, "diagnostics": {"availability": "LOTTERY_OPEN"}})
    assert r["net_estimated"] == 38200 and r["tier_by_net"] == "S" and r["status"] == "監視"      # 抽選待ち。実行可能のSには入れない
    r2 = _analyze(sell, retail, NEWOBS, {"buy_now": True, "buy": {"price": 100000, "source_url": "https://store.canon.jp/x"}})
    assert r2["status"] == "除外" and "転売" in r2["status_reason"]
    r3 = _analyze(sell, retail, NEWOBS, {"buy_now": True, "buy": {"price": 100000, "source_url": "https://shop.example/x"}})
    assert r3["status"] == "実行可能S" and r3["actual_buy_price"] == 100000
    r4 = _analyze(sell, retail, {"condition": "unknown", "confidence": "high"}, {"buy_now": True, "buy": {"price": 100000, "source_url": "https://shop.example/x"}})
    assert r4["status"] == "参考"                                                                  # 買取の状態が未確認


def test_赤字_古い買取_不明は除外か参考():
    assert _analyze(pts({0: 90000}), pts({0: 100000}), NEWOBS)["status"] == "除外"
    stale = _analyze([{"at": (TODAY - timedelta(days=10)).isoformat(), "price": 140000}], pts({0: 100000}), NEWOBS)
    assert stale["current_buyback"] is None and stale["status"] == "除外"
    assert _analyze(pts({0: 140000}), [], NEWOBS, msrp=None)["status"] == "参考"                   # 公式価格が無い


def test_取得元ごとに別に扱い_混ぜない():
    p = {"id": "p", "name": "x", "genre": "camera", "retail_price": 100000}
    r = rh.analyze_product(p, {"A": pts({0: 150000}), "B": pts({0: 120000})}, pts({0: 100000}), NEWOBS, None, 1800, NOW)
    assert r["best_source"] == "A" and r["independent_sources_fresh"] == 2 and set(r["sources"]) == {"A", "B"}
    assert r["sources"]["B"]["last_price"] == 120000


def test_信頼度の段階を数値に対応づける():
    r = _analyze(pts({0: 140000}), pts({0: 100000}), {"condition": "new", "confidence": "medium"})
    assert r["confidence"] == 0.70 and r["tier_by_net"] == "A"
