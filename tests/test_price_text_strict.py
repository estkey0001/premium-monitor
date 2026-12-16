# -*- coding: utf-8 -*-
"""価格文字列の厳格パーサー（src/market/price_text.py）のテスト。既存 parse_price の誤読例を回帰として固定する。"""
import pytest

from src.market.price_text import parse_price_strict as p


@pytest.mark.parametrize("text,price", [
    ("189,800円（税込） 送料無料 3日以内発送", 189800),     # 既存の parse_price は 1898003
    ("¥189,800 ポイント10%還元", 189800),                    # 既存は 18980010
    ("￥189,800", 189800), ("１８９，８００円", 189800), ("189800円", 189800),
    ("【 買取り最高値 】108,990円", 108990),
    ("17,273円(税抜) 19,000円(税込)", 19000),                # 税込と明示された1つだけは決める
])
def test_確定できる価格(text, price):
    assert p(text) == (price, "ok")


@pytest.mark.parametrize("text,reason", [
    ("通常 198,000円 → 189,800円", "price_ambiguous"),       # 既存は 198000189800
    ("189,800円 / 175,000円", "price_ambiguous"),
    ("189,800 送料無料", "no_currency_marker"),               # 通貨記号が無い数は価格にしない
    ("在庫 3 点", "no_currency_marker"),
    ("0円", "price_out_of_range"), ("50円", "price_out_of_range"), ("1,000,000,000円", "price_out_of_range"),
    ("", "empty"), (None, "empty"),
])
def test_決めない価格(text, reason):
    assert p(text) == (None, reason)


def test_カンマ位置が不正な数は拾わない():
    assert p("1,98,000円")[0] != 198000     # 3桁区切りでない数を連結して価格にしない
