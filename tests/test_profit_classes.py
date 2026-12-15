# -*- coding: utf-8 -*-
"""利益の区分（src/market/profit_classes.py）の回帰テスト。

C 現在購入可能 / B 条件付き / E 受付終了 / D 情報不足。理論上の利益は別の見方。
"""
from datetime import datetime, timedelta, timezone

import pytest

from src.market import profit_classes as pc

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=JST)
DEFAULTS = {"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0}  # 合計 1800


def ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


def stock(price=100000, state="IN_STOCK", store="公式", checked=None, observed=None, url="https://s.example/p"):
    return {"product_id": "p1", "price": price, "state": state, "store": store, "source_url": url,
            "last_checked_at": checked or ago(hours=1), "price_observed_at": observed or ago(hours=1)}


def sell(price=120000, store="買取A", observed=None, url="https://a.example/i"):
    return {"product_id": "p1", "price": price, "source_name": store, "observed_at": observed or ago(hours=2),
            "condition": "new_unopened", "item_url": url, "source_url": url}


def costs(ship=0):
    return pc.build_costs(buy_shipping=ship, buy_shipping_basis="official:test", defaults=DEFAULTS)


def run(buy_rows, sell_rows, availability="", ended=False, cst=None, hours=24):
    brow, now_ok = pc.pick_buy_row(buy_rows, NOW, hours)
    srow, s_fresh = pc.pick_sell_row(sell_rows, NOW, hours)
    return pc.classify(buy_row=brow, buy_now=now_ok, sell_row=srow, sell_fresh=s_fresh, availability=availability,
                       retail_ended=ended, costs=cst if cst is not None else costs(), now=NOW, hours=hours)


def test_現在購入可能で純利益がプラス():
    r = run([stock(100000)], [sell(120000)])
    assert r["class"] == "C" and r["net_profit"] == 120000 - 100000 - 1800 and r["net_state"] == pc.PROFIT


def test_抽選終了かつ利益ありは理論上に残り_現在購入可能にならない():
    r = run([stock(222000, state="LOTTERY")], [sell(240000)], availability="LOTTERY_CLOSED")
    assert r["class"] == "E" and r["net_profit"] == 16200      # 利益の額は残る（理論上）が区分は受付終了
    rows = [dict(r, buy_now=False, sell_fresh=True, fresh_any=True, independent_sources=1, theoretical=r["theoretical"])]
    s = pc.summarize_hierarchy(rows)
    assert s["buy_now"] == 0 and s["net_positive"] == 0 and s["class_counts"]["E"] == 1


def test_購入価格なしは情報不足():
    r = run([], [sell()])
    assert r["class"] == "D" and "no_buy_price" in r["reasons"] and r["net_state"] == pc.NOT_COMPUTABLE


def test_在庫不明は現在購入可能にならない():
    r = run([stock(state="UNKNOWN")], [sell()])
    assert r["class"] == "D" and "stock_unknown" in r["reasons"]


def test_送料不明は計算不可で0円にしない():
    c = pc.build_costs(buy_shipping=None, buy_shipping_basis="x", defaults=DEFAULTS)
    assert c["buy_shipping"]["value"] is None and pc.costs_total(c) is None
    r = run([stock()], [sell()], cst=c)
    assert r["class"] == "D" and r["net_profit"] is None and r["net_state"] == pc.NOT_COMPUTABLE
    assert "cost_unknown:buy_shipping" in r["reasons"]


def test_経費の説明文は金額にならない():
    c = pc.build_costs(buy_shipping="送料は購入時に確認", buy_shipping_basis="text", defaults=DEFAULTS)
    assert c["buy_shipping"]["value"] is None
    c2 = pc.build_costs(buy_shipping=True, buy_shipping_basis="bool", defaults=DEFAULTS)
    assert c2["buy_shipping"]["value"] is None


def test_経費が不明なら区分も計算不可():
    c = pc.build_costs(buy_shipping=0, buy_shipping_basis="o", defaults={})
    assert pc.unknown_costs(c) == ["other_required", "outbound_shipping", "payment_fee"]
    assert run([stock()], [sell()], cst=c)["class"] == "D"


def test_鮮度切れは現在購入可能にならない():
    assert run([stock(checked=ago(hours=30))], [sell()])["class"] == "D"
    assert run([stock()], [sell(observed=ago(hours=30))])["class"] == "D"
    assert run([stock(observed=ago(hours=30))], [sell()])["class"] == "D"          # 価格の観測日時も見る


def test_鮮度の基準は設定できる():
    assert run([stock(checked=ago(hours=30), observed=ago(hours=30))], [sell(observed=ago(hours=30))], hours=48)["class"] == "C"


def test_古い最安値と新しい高値を混ぜない():
    """安値の行が古い → その行の日時で判定する。別の行の新しい日時を付けない。"""
    old_cheap = stock(80000, store="古い店", checked=ago(hours=100), observed=ago(hours=100))
    new_dear = stock(105000, store="新しい店")
    row, now_ok = pc.pick_buy_row([old_cheap, new_dear], NOW, 24)
    assert now_ok and row["store"] == "新しい店" and row["price"] == 105000
    v = pc.buy_view(row)
    assert v["price_observed_at"] == new_dear["price_observed_at"] and v["stock_checked_at"] == new_dear["last_checked_at"]
    # 新しい行が無ければ、古い安値の行をそのまま（古い日時のまま）返す
    row2, ok2 = pc.pick_buy_row([old_cheap], NOW, 24)
    assert not ok2 and row2["last_checked_at"] == old_cheap["last_checked_at"]


def test_古い買取最高値と新しい安値を混ぜない():
    old_high = sell(150000, store="古い買取", observed=ago(hours=200))
    new_low = sell(110000, store="新しい買取", observed=ago(hours=1))
    row, fresh = pc.pick_sell_row([old_high, new_low], NOW, 24)
    assert fresh and row["source_name"] == "新しい買取" and row["price"] == 110000
    v = pc.sell_view(row)
    assert v["observed_at"] == new_low["observed_at"] and v["store"] == "新しい買取"
    r = run([stock(100000)], [old_high, new_low])
    assert r["sell"]["price"] == 110000 and r["net_profit"] == 110000 - 100000 - 1800


def test_参考価格しかない商品は買取価格なしとして扱う():
    r = run([stock()], [])
    assert r["class"] == "D" and "no_valid_sell_price" in r["reasons"]


@pytest.mark.parametrize("sell_price,expected_state", [(101800, pc.ZERO), (100000, pc.LOSS), (110000, pc.PROFIT)])
def test_利益0円と赤字と利益あり(sell_price, expected_state):
    r = run([stock(100000)], [sell(sell_price)])
    assert r["class"] == "C" and r["net_state"] == expected_state


def test_条件付き_予約受付中は購入できる前提の利益として別にする():
    r = run([stock(100000, state="PREORDER")], [sell(130000)], availability="PREORDER_OPEN")
    assert r["class"] == "B" and r["net_profit"] == 130000 - 100000 - 1800


def test_受付終了と販売終了は区分E():
    assert run([stock()], [sell()], ended=True)["class"] == "E"
    assert run([stock(state="SALE_ENDED")], [sell()])["class"] == "E"


def test_ポイントは現金利益に入らない():
    r = run([stock(100000)], [sell(120000)])
    assert r["points_reference"] is None and r["net_profit"] == 18200


def _item(**kw):
    base = {"class": "D", "buy_now": False, "sell_fresh": False, "sell": {}, "net_profit": None, "fresh_any": False,
            "independent_sources": 0, "theoretical": None}
    base.update(kw)
    return base


def test_集計の包含関係と理論上_条件付きの別集計():
    items = [
        _item(class_="C", **{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=35000),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=12000),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=-5),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=None),
        _item(buy_now=True),                                           # 買取なし
        _item(sell_fresh=True, sell={"price": 1}),                     # 購入できない
        _item(**{"class": "B"}, sell_fresh=True, sell={"price": 1}, net_profit=9000),
        _item(**{"class": "E"}, theoretical={"net_profit": 16200}),
    ]
    s = pc.summarize_hierarchy(items)
    assert s["net_ge_30000"] <= s["net_ge_10000"] <= s["net_positive"] <= s["net_computable"] <= s["buy_and_sell"]
    assert s["buy_and_sell"] <= min(s["buy_now"], s["valid_new_buyback"])
    assert (s["buy_now"], s["valid_new_buyback"], s["buy_and_sell"]) == (5, 6, 4)
    assert (s["net_computable"], s["net_positive"], s["net_ge_10000"], s["net_ge_30000"]) == (3, 2, 2, 1)
    assert s["theoretical_positive"] == 1 and s["conditional_positive"] == 1      # 理論・条件付きは別集計
    assert sum(s["class_counts"].values()) == s["monitored"]


def test_日付だけの観測は0時として扱う():
    assert pc.age_hours("2026-12-15", NOW) == 12.0
    assert pc.age_hours("2026-12-13", NOW) == 60.0
    assert pc.age_hours("", NOW) is None and pc.age_hours((NOW + timedelta(days=1)).isoformat(), NOW) is None
