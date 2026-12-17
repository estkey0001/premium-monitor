# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from src.market import lottery_watch as lw

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)


def iso(d):
    return d.isoformat()


def ev(**kw):
    return kw


def cls(e, **k):
    return lw.classify_event(e, NOW, **k)["class"]


def test_8区分():
    assert cls(ev(application_start=iso(NOW - timedelta(days=1)), application_end=iso(NOW + timedelta(days=3)))) == lw.C_OPEN
    assert cls(ev(application_start=iso(NOW + timedelta(days=1)), application_end=iso(NOW + timedelta(days=5)))) == lw.C_UPCOMING
    assert cls(ev(application_start=iso(NOW - timedelta(days=1)), application_end=iso(NOW + timedelta(hours=5)))) == lw.C_SOON
    assert cls(ev(application_start=iso(NOW - timedelta(days=5)), application_end=iso(NOW - timedelta(days=1)))) == lw.C_CLOSED
    assert cls(ev(application_start=iso(NOW - timedelta(days=9)), application_end=iso(NOW - timedelta(days=5)),
                  winner_announcement_at=iso(NOW - timedelta(days=3)), purchase_start=iso(NOW - timedelta(days=1)), purchase_end=iso(NOW + timedelta(days=3)))) == lw.C_WINNER
    assert cls(ev(application_start=iso(NOW - timedelta(days=90)), application_end=iso(NOW - timedelta(days=80)),
                  purchase_end=iso(NOW - timedelta(days=60)))) == lw.C_NEXT_WAIT
    assert cls(ev()) == lw.C_UNKNOWN
    assert cls(ev(application_start=iso(NOW - timedelta(days=1)), application_end=iso(NOW + timedelta(days=3))), fetch_ok=False) == lw.C_FAILED


def test_当選者購入期間は一般購入可能ではない():
    e = ev(application_start=iso(NOW - timedelta(days=9)), application_end=iso(NOW - timedelta(days=5)),
           winner_announcement_at=iso(NOW - timedelta(days=3)), purchase_start=iso(NOW - timedelta(days=1)), purchase_end=iso(NOW + timedelta(days=3)))
    r = lw.classify_event(e, NOW)
    assert r["winner_only_purchase"] and r["general_purchasable"] is False and r["can_apply"] is False
    for x in (ev(application_start=iso(NOW - timedelta(days=1)), application_end=iso(NOW + timedelta(days=3))), {}):
        assert lw.classify_event(x, NOW)["general_purchasable"] is False


def test_取得失敗は抽選なしや応募終了にしない():
    r = lw.classify_product([], NOW, fetch_ok=False)
    assert r["class"] == lw.C_FAILED and r["can_apply"] is False


def test_複数イベントは行動に近い区分を選ぶ():
    a = ev(application_start=iso(NOW - timedelta(days=1)), application_end=iso(NOW + timedelta(days=3)))
    b = ev(application_start=iso(NOW - timedelta(days=50)), application_end=iso(NOW - timedelta(days=40)), purchase_end=iso(NOW - timedelta(days=30)))
    r = lw.classify_product([b, a], NOW)
    assert r["class"] == lw.C_OPEN and r["can_apply"]


PROD = {"retail_price": 222000, "announced_price_revision": {"effective_on": "2027-01-06", "price": 252800},
        "purchase_channels": [{"channel": "lottery_winner", "price_rule": "price_at_lottery_time", "verified": True}]}


def test_抽選待ちの利益に将来の定価改定を反映する():
    r = lw.wait_profit(PROD, 240000, 1800, NOW)
    assert r["computable"] and r["net_at_current"] == 16200 and r["net_at_revised"] == -14600 and r["profit_vanishes_after_revision"] is True


def test_当選時点の価格が適用される場合は旧価格_適用条件が未確認なら価格を決めない():
    won = lw.wait_profit(PROD, 240000, 1800, NOW, won_on="2026-12-20")
    assert won["channel_price"]["price"] == 222000 and won["channel_price"]["basis"] == "old_price_applies_to_prior_winner"
    p2 = {**PROD, "purchase_channels": [{"channel": "lottery_winner", "verified": False}]}
    assert lw.wait_profit(p2, 240000, 1800, NOW, won_on="2026-12-20")["channel_price"]["price"] is None


def test_買取か経費が無ければ計算しない():
    assert lw.wait_profit(PROD, None, 1800, NOW)["computable"] is False
    assert lw.wait_profit(PROD, 240000, None, NOW)["computable"] is False
