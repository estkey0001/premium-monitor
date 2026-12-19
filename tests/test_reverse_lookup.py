# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

import pytest

from src.market import reverse_lookup as rl

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
DEF = {"shipping_jpy": 1000, "transfer_fee_jpy": 0, "transport_jpy": 0, "insurance_jpy": 0}
JAN_OK = "4549292229141"


def cand(**kw):
    c = {"name": "SONY α7R V ILCE-7RM5 ボディ", "buyback_price": 400000, "buyback_url": "https://kaitori.example/a7r5",
         "buyback_checked_at": (NOW - timedelta(hours=1)).isoformat(), "buyback_condition": "new_unopened",
         "list_price": 380000, "current_price": 380000}
    c.update(kw)
    return c


def purchase(price=380000, kind="IN_STOCK", age_min=30, **kw):
    p = {"price": price, "url": "https://shop.example/a7r5", "condition": "new_unopened", "identity_ok": True, "shipping": 0,
         "shipping_basis": "official:free", "entry": {"state": kind, "last_checked_at": (NOW - timedelta(minutes=age_min)).isoformat()}}
    p.update(kw)
    return p


def test_正規化_型番_容量_色_JAN():
    n = rl.normalize("iPhone 17 Pro 256GB シルバー MG854J/A")
    assert (n["model_number"], n["capacity"], n["color"]) == ("MG854J/A", "256GB", "シルバー")
    assert rl.normalize("RICOH GR IV " + "4549212311291")["jan"] == "4549212311291"       # 検証に通る13桁だけ
    assert rl.normalize("x", jan="4549212311290")["jan"] == "" and rl.normalize("x", jan="4549212311290")["jan_invalid"]


def test_名前の類似だけでは同一商品にしない():
    assert rl.identity_key(rl.normalize("ソニー ミラーレス一眼 フルサイズ 高画素")) == ""
    r = rl.evaluate(cand(name="ソニー ミラーレス一眼 高画素"), purchase(), NOW, DEF)
    assert r["level"] == rl.REFERENCE and "identity_unconfirmed" in r["missing"]


@pytest.mark.parametrize("buy,net,tier", [
    (369000, 30000, rl.TIER_S), (370000, 29000, rl.TIER_A), (389000, 10000, rl.TIER_A), (390000, 9000, rl.TIER_B),
    (394000, 5000, rl.TIER_B), (395000, 4000, rl.TIER_WATCH), (399000, 0, rl.TIER_WATCH), (400000, -1000, rl.TIER_WATCH)])
def test_利益の基準_経費込み(buy, net, tier):
    # 買取 400,000 − 購入 − 経費1,000（発送費）。S=3万以上 / A=1万以上 / B=5千以上 / 監視=それ未満（赤字は価格差があるときだけ）
    r = rl.evaluate(cand(buyback_price=400000), purchase(price=buy), NOW, DEF)
    assert r["net_profit"] == net - 0 and r["tier"] == tier, r


def test_定価を上回る買取価格だけでは実行可能にしない():
    r = rl.evaluate(cand(), None, NOW, DEF)
    assert r["level"] == rl.REFERENCE and r["tier"] == rl.TIER_WATCH and "purchase_price_and_stock" in r["missing"]
    assert r["over_list_price"] == 20000 and r["net_profit"] is None


@pytest.mark.parametrize("kw,reason", [
    (dict(kind="OUT_OF_STOCK"), "not_purchasable_now:out_of_stock"),
    (dict(age_min=60 * 5), "not_purchasable_now:seen_in_stock_24h"),          # 在庫の有効期間3時間を過ぎている
    (dict(condition="unknown"), "purchase_condition_not_new"),
    (dict(identity_ok=False), "purchase_identity_unconfirmed"),
    (dict(shipping=None, shipping_basis=""), "costs_unknown:buy_shipping"),    # 送料不明を0円にしない
])
def test_購入側の証拠が欠ければ参考候補(kw, reason):
    r = rl.evaluate(cand(), purchase(price=300000, **kw), NOW, DEF)
    assert r["level"] == rl.REFERENCE and reason in r["missing"], r["missing"]


def test_買取側が新品系でなければ参考候補():
    r = rl.evaluate(cand(buyback_condition="unknown"), purchase(price=300000), NOW, DEF)
    assert r["level"] == rl.REFERENCE and "buyback_condition_not_new" in r["missing"]


def test_全条件がそろえば実行可能_赤字は実行可能でも監視候補にならない():
    ok = rl.evaluate(cand(), purchase(price=300000), NOW, DEF)
    assert ok["level"] == rl.EXECUTABLE and ok["tier"] == rl.TIER_S and ok["net_profit"] == 99000
    loss = rl.evaluate(cand(list_price=None, current_price=None), purchase(price=410000), NOW, DEF)
    assert loss["net_profit"] == -11000 and loss["tier"] == rl.TIER_NONE


def test_発見は期限切れ_価格なし_識別不能_既知を捨て_買取先ごとの価格を保持する():
    items = [
        {"name": "SONY α1 II ILCE-1M2", "price": 900000, "url": "https://a.example/1", "fetched_at": (NOW - timedelta(hours=1)).isoformat(), "condition": "new_unopened"},
        {"name": "SONY α1 II ILCE-1M2", "price": 880000, "url": "https://b.example/1", "fetched_at": (NOW - timedelta(hours=2)).isoformat(), "condition": "new_unopened"},
        {"name": "SONY α7CR ILCE-7CR", "price": 500000, "url": "https://a.example/2", "fetched_at": (NOW - timedelta(hours=30)).isoformat()},   # 期限切れ
        {"name": "価格なし ILCE-9M3", "price": None, "url": "https://a.example/3", "fetched_at": NOW.isoformat()},
        {"name": "型番のない商品", "price": 1000, "url": "https://a.example/4", "fetched_at": NOW.isoformat()},
        {"name": "SONY ILCE-6700", "price": 200000, "url": "https://a.example/5", "fetched_at": NOW.isoformat()},
        {"name": "SONY α1 II ILCE-1M2", "price": 1, "url": "https://c.example/x", "fetched_at": (NOW + timedelta(hours=1)).isoformat()},        # 未来
    ]
    out = rl.discover(items, {"mn:ILCE-6700||"}, NOW)
    assert [c["key"] for c in out] == ["mn:ILCE-1M2||"]
    assert out[0]["max_price"] == 900000 and len(out[0]["buybacks"]) == 2 and out[0]["independent_sources"] == 2
    assert out[0]["status"] == "discovered_reference"                          # 監視対象には加えない


def test_順位付け_実行可能が先_参考は後():
    a = rl.evaluate(cand(), purchase(price=300000), NOW, DEF)
    b = rl.evaluate(cand(), None, NOW, DEF)
    c = rl.evaluate(cand(), purchase(price=360000, kind="OUT_OF_STOCK"), NOW, DEF)
    ranked = rl.rank([b, c, a])
    assert ranked[0] is a and ranked[-1] in (b, c)
