# -*- coding: utf-8 -*-
"""価格の種類・将来の改定・購入経路・過去の比較根拠（A〜E）の回帰テスト。"""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from src.market import price_timeline as pt
from src.market import reverse_history as rh

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
GR4HDF = next(p for p in yaml.safe_load((ROOT / "config" / "products.yaml").read_text(encoding="utf-8"))["products"] if p["id"] == "prod_gr4_hdf")
TODAY = date(2026, 12, 17)


def test_GR_IV_HDF_改定前は黒字_改定後は赤字_買取240000円_経費1800円を固定():
    assert GR4HDF["retail_price"] == 222000 and GR4HDF["announced_price_revision"] == {"effective_on": "2027-01-06", "price": 252800}
    r = pt.scenarios(240000, GR4HDF, 1800, on=date(2026, 12, 17))
    base = r["scenarios"][0]
    assert base["net_at_current"] == 16200 and base["net_at_revised"] == -14600
    assert r["profit_vanishes_after_revision"] is True and r["effective_on"] == "2027-01-06"


def test_将来の買取価格はシナリオ_推測で確定しない():
    r = pt.scenarios(240000, GR4HDF, 1800)
    assert [(x["label"], x["buyback"]) for x in r["scenarios"]] == [("据え置き", 240000), ("5%下落", 228000), ("10%下落", 216000), ("5%上昇", 252000), ("10%上昇", 264000)]
    down10 = r["scenarios"][2]
    assert down10["net_at_current"] == 216000 - 222000 - 1800 and down10["net_at_revised"] < down10["net_at_current"]
    assert pt.scenarios(None, GR4HDF, 1800) == {"computable": False} and pt.scenarios(240000, GR4HDF, None) == {"computable": False}


def test_価格の種類を混ぜない_発売時定価は不明のまま():
    k = pt.price_kinds(GR4HDF, date(2026, 12, 17))
    assert k["launch_list"] is None and k["current"] == 222000 and k["scheduled"]["price"] == 252800 and k["purchasable"] is None
    assert k["in_effect"]["price"] == 222000 and k["in_effect"]["verified"] is True
    after = pt.price_kinds(GR4HDF, date(2027, 1, 6))["in_effect"]
    assert after["price"] == 252800 and after["verified"] is False                      # 改定後の価格は再確認が済むまで確認済みにしない
    assert pt.price_kinds(GR4HDF, date(2027, 1, 5))["in_effect"]["price"] == 222000     # 適用日の前日までは現在価格


def test_購入経路ごとの価格_当選者の旧価格は規則が確認できたときだけ():
    p = {**GR4HDF, "purchase_channels": [{"channel": "lottery_winner", "price_rule": "price_at_lottery_time", "verified": True},
                                          {"channel": "member", "price": 200000, "verified": True, "valid_until": "2027-03-31"},
                                          {"channel": "campaign", "price": 210000, "verified": False}]}
    assert pt.channel_price(p, "general", "2027-01-10")["price"] == 252800
    w = pt.channel_price(p, "lottery_winner", "2027-01-10", won_on="2026-12-20")
    assert w["price"] == 222000 and w["basis"] == "old_price_applies_to_prior_winner"           # 改定前に当選 → 旧価格
    assert pt.channel_price(p, "lottery_winner", "2027-01-10", won_on="2027-01-08")["price"] == 252800    # 改定後に当選 → 新価格
    unk = pt.channel_price(GR4HDF, "lottery_winner", "2027-01-10", won_on="2026-12-20")
    assert unk["price"] is None and unk["basis"] == "channel_price_unknown"                       # 経路の規則が無ければ推測しない
    p2 = {**p, "purchase_channels": [{"channel": "lottery_winner"}]}
    assert pt.channel_price(p2, "lottery_winner", "2027-01-10", won_on="2026-12-20")["price"] is None   # 規則が未確認
    assert pt.channel_price(p, "member", "2027-01-10") | {} == {"channel": "member", "price": 200000, "basis": "member_price", "verified": True, "valid_until": "2027-03-31"}
    assert pt.channel_price(p, "campaign", "2027-01-10")["verified"] is False


def _bb(days_prices):
    return {TODAY - timedelta(days=o): v for o, v in days_prices.items()}


def test_比較根拠_AはB_C_Dと別に数え_状態不明はE():
    prod = {"retail_price": 100000}
    official = {TODAY - timedelta(days=10): 100000}
    bb = _bb({10: 120000, 9: 120000, 5: 120000, 1: 99000})
    a = pt.classify_over_list(prod, bb, official, TODAY, 30, comparable=lambda d: True)
    assert [r["price_basis"] for r in a["detail"]["A"]] == ["A", "A"] and a["detail"]["D"][0]["date"] == (TODAY - timedelta(days=5)).isoformat()
    assert a["achievement"] == 2 and a["reference_only"] == 1                              # 当日・直近の観測と比べた2日だけが実績。5日前は現行価格だけの参考
    e = pt.classify_over_list(prod, bb, official, TODAY, 30)                               # 状態・型番が確認できない → すべて E
    assert e["achievement"] == 0 and e["reference_only"] == 0 and e["not_comparable"] == 3
    assert all(r["price_basis_if_comparable"] in "ABCD" for r in e["detail"]["E"])


def test_改定履歴B_発売時定価C_現行価格D_公式価格なしはE相当で数えない():
    d = TODAY - timedelta(days=20)
    rev = [{"from": (d - timedelta(days=5)).isoformat(), "to": (d + timedelta(days=5)).isoformat(), "price": 90000}]
    assert pt.basis_for_day({"retail_price": 100000}, d, {}, rev)[1:] == ("B", f"revision:{rev[0]['from']}")
    assert pt.basis_for_day({"retail_price": 100000, "launch_list_price": 80000}, d, {}, None)[:2] == (80000, "C")
    assert pt.basis_for_day({"retail_price": 100000}, d, {}, None)[:2] == (100000, "D")
    assert pt.basis_for_day({}, d, {}, None)[:2] == (None, "E")
    assert pt.classify_over_list({}, _bb({1: 5}), {}, TODAY, 30, comparable=lambda d: True)["not_comparable"] == 0   # 比べる公式価格が無ければ数えない


def test_実データの形_履歴の買取に状態の記録が無ければ実績に数えない_現在の状態を遡って補完しない():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
    pts = [{"at": (TODAY - timedelta(days=k)).isoformat(), "price": 240000} for k in range(0, 40)]
    off = [{"at": (TODAY - timedelta(days=k)).isoformat(), "price": 222000} for k in range(0, 40)]
    r = rh.analyze_product(GR4HDF, {"買取商店": pts}, off, {"condition": "new_unopened", "confidence": "high"}, None, 1800, now)
    s = r["sources"]["買取商店"]
    assert s["over_list_30d"]["achievement"] == 0 and s["over_list_30d"]["not_comparable"] == 30      # 現在は新品と確認できても、過去の日の状態は不明
    assert r["any_over_list_30d"] is False and r["ref_over_list_30d"] is True
    assert r["future"]["profit_vanishes_after_revision"] is True and r["net_estimated"] == 16200
    ok = rh.analyze_product(GR4HDF, {"買取商店": pts}, off, None, None, 1800, now, history_comparable=lambda d: True)
    assert ok["sources"]["買取商店"]["over_list_30d"]["achievement"] == 30
