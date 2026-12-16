# -*- coding: utf-8 -*-
"""ネットオフの掲載価格の種類（合成フィクスチャ。実サイトには出ない）。"""
from src.market import netoff_price_kinds as nk


def test_未開封品の掲載価格は条件付き参考価格で_利益計算に使わない():
    rows = nk.parse_listing("iPhone 17 Pro Max 512GB 未開封品 204,750 円買取 256GB 未開封品 173,250 円買取")
    assert [r["price"] for r in rows] == [204750, 173250]
    assert all(r["kind"] == nk.UNOPENED and r["conditional_reference"] and not r["usable_for_profit"] for r in rows)
    assert "campaign_included_unknown" in rows[0]["conditions_unconfirmed"]


def test_上限表記と条件不明を区別する():
    r = nk.parse_listing("256GB 上限 159,600 円買取 128GB 99,000 円買取")
    assert r[0]["kind"] == nk.UPPER and r[1]["kind"] == nk.UNKNOWN
    assert not any(x["usable_for_profit"] for x in r)


def test_キャンペーンとクーポン込みは別の種類():
    assert nk.classify_label("未開封品", campaign_note=True) == nk.CAMPAIGN
    assert nk.classify_label("未開封品", coupon_note=True) == nk.COUPON
    assert nk.CAMPAIGN not in nk.CONDITIONAL_REFERENCE_KINDS and nk.COUPON not in nk.PROFIT_USABLE_KINDS


def test_該当なしは空():
    assert nk.parse_listing("") == [] and nk.parse_listing("在庫なし") == []
