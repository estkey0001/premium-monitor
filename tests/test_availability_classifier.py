# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

import pytest

from src.market import availability_classifier as ac

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=9)))


@pytest.mark.parametrize("kw,expected", [
    (dict(schema_availability="https://schema.org/InStock"), ac.IN_STOCK),
    (dict(schema_availability="http://schema.org/OutOfStock"), ac.OUT_OF_STOCK),
    (dict(schema_availability="PreOrder"), ac.PREORDER),
    (dict(schema_availability="https://schema.org/SomethingNew"), ac.UNKNOWN),         # 未知の値は不明
    (dict(short_texts=["在庫切れ"]), ac.OUT_OF_STOCK),
    (dict(short_texts=["予約する"]), ac.PREORDER),                                       # 予約は在庫ありにしない
    (dict(short_texts=["お取り寄せ"]), ac.BACKORDER),
    (dict(short_texts=["関連商品 売り切れ " + "x" * 100]), ac.UNKNOWN),                   # 長い文（ページ全文）は見ない
    (dict(short_texts=["×1"]), ac.UNKNOWN),                                              # 「×1」を在庫なしにしない
    (dict(schema_availability="InStock", short_texts=["売り切れ"]), ac.UNKNOWN),         # 食い違いは不明
    (dict(schema_availability="InStock", http_status=503), ac.UNKNOWN),
    (dict(schema_availability="OutOfStock", fetch_ok=False), ac.UNKNOWN),                # 取得失敗は在庫なしにしない
    (dict(), ac.UNKNOWN),
])
def test_三値判定(kw, expected):
    assert ac.classify_availability(**kw)[0] == expected


def test_有効期限を過ぎた在庫ありは不明に降格する():
    assert ac.effective_state(ac.IN_STOCK, NOW - timedelta(hours=1), NOW) == ac.IN_STOCK
    assert ac.effective_state(ac.IN_STOCK, NOW - timedelta(hours=4), NOW) == ac.UNKNOWN
    assert ac.effective_state(ac.IN_STOCK, None, NOW) == ac.UNKNOWN
    assert ac.effective_state(ac.IN_STOCK, NOW + timedelta(hours=1), NOW) == ac.UNKNOWN   # 未来の日時は信用しない


def test_デバウンス_連続で確定_不明は数えない():
    d = ac.Debouncer(2)
    assert d.observe(ac.IN_STOCK) == ac.UNKNOWN                 # 1回では確定しない
    assert d.observe(ac.UNKNOWN) == ac.UNKNOWN                  # 不明は据え置き
    assert d.observe(ac.IN_STOCK) == ac.IN_STOCK                # 連続2回で確定
    assert d.observe(ac.OUT_OF_STOCK) == ac.IN_STOCK            # 1回の売り切れでは変えない（フラッピング抑制）
    assert d.observe(ac.IN_STOCK) == ac.IN_STOCK                # 戻れば候補をリセット
    assert d.observe(ac.OUT_OF_STOCK) == ac.IN_STOCK and d.observe(ac.OUT_OF_STOCK) == ac.OUT_OF_STOCK
