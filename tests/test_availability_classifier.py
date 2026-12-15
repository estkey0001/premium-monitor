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
    (dict(schema_availability="OnlineOnly"), ac.UNKNOWN),                                # 販売経路だけでは在庫確定しない
    (dict(schema_availability="InStoreOnly"), ac.UNKNOWN),
    (dict(schema_availability="LimitedAvailability"), ac.UNKNOWN),                       # 条件の確認が要る
    (dict(schema_availability="LimitedAvailability", short_texts=["在庫あり"]), ac.IN_STOCK),
    (dict(buttons=[{"text": "カートに入れる"}]), ac.UNKNOWN),                              # カートのボタンだけでは確定しない
    (dict(schema_availability="InStock", buttons=[{"text": "カートに入れる"}]), ac.IN_STOCK),
    (dict(buttons=[{"text": "購入できません"}]), ac.OUT_OF_STOCK),
    (dict(schema_availability="InStock", buttons=[{"text": "購入できません"}]), ac.UNKNOWN),
    (dict(schema_availability="InStock", short_texts=["在庫あり", "売り切れ"]), ac.UNKNOWN),   # 画面内の矛盾は構造化データで戻さない
    (dict(schema_availability="InStock", target={"model": "A1"}, observed={"model": "A2"}), ac.UNKNOWN),
    (dict(schema_availability="InStock", target={"model": "A1", "capacity": "256GB"}, observed={"model": "A1"}), ac.UNKNOWN),
    (dict(schema_availability="InStock", target={"model": "A1", "capacity": "256GB"}, observed={"model": "a1", "capacity": "256GB"}), ac.IN_STOCK),
])
def test_三値判定(kw, expected):
    assert ac.classify_availability(**kw)[0] == expected


def test_有効期限を過ぎた在庫ありは不明に降格する():
    assert ac.effective_state(ac.IN_STOCK, NOW - timedelta(hours=1), NOW) == ac.IN_STOCK
    assert ac.effective_state(ac.IN_STOCK, NOW - timedelta(hours=4), NOW) == ac.UNKNOWN
    assert ac.effective_state(ac.IN_STOCK, None, NOW) == ac.UNKNOWN
    assert ac.effective_state(ac.IN_STOCK, NOW + timedelta(hours=1), NOW) == ac.UNKNOWN   # 未来の日時は信用しない


def test_販売経路は在庫と別項目で返る():
    d = ac.classify_detail(schema_availability="https://schema.org/OnlineOnly")
    assert d["state"] == ac.UNKNOWN and d["channel"] == "online_only"
    assert ac.classify_detail(schema_availability="InStoreOnly")["channel"] == "in_store_only"
    assert ac.classify_detail(schema_availability="InStock")["channel"] == ""


def test_disabledと非表示のカートボタンは根拠にしない():
    assert ac.classify_detail(schema_availability="InStock", buttons=[{"text": "カートに入れる", "disabled": True}])["state"] == ac.IN_STOCK
    assert ac.classify_detail(buttons=[{"text": "カートに入れる", "hidden": True}])["reason"] == "no_evidence"
    assert ac.classify_detail(buttons=[{"text": "カートに入れる"}])["reason"] == "cart_button_only"


def test_履歴から現在の状態を出す_最新が不明なら過去の在庫ありに戻さない():
    h = [{"state": ac.IN_STOCK, "observed_at": NOW - timedelta(minutes=30)},
         {"state": ac.UNKNOWN, "observed_at": NOW - timedelta(minutes=5)}]
    assert ac.current_availability(h, NOW) == ac.UNKNOWN
    assert ac.current_availability(h[:1], NOW) == ac.IN_STOCK
    assert ac.current_availability([{"state": ac.IN_STOCK, "observed_at": NOW - timedelta(hours=5)}], NOW) == ac.UNKNOWN
    assert ac.current_availability([], NOW) == ac.UNKNOWN


def test_デバウンス_連続で確定_不明は候補の連続を切る():
    d = ac.Debouncer(2)
    assert d.observe(ac.IN_STOCK, NOW) == ac.UNKNOWN                                   # 1回では確定しない
    assert d.observe(ac.UNKNOWN, NOW + timedelta(minutes=5)) == ac.UNKNOWN              # 不明は候補の連続を切る
    assert d.observe(ac.IN_STOCK, NOW + timedelta(minutes=10)) == ac.UNKNOWN            # 連続とは数えない
    assert d.observe(ac.IN_STOCK, NOW + timedelta(minutes=15)) == ac.IN_STOCK           # 連続2回で確定
    assert d.observe(ac.OUT_OF_STOCK, NOW + timedelta(minutes=20)) == ac.IN_STOCK       # 1回の売り切れでは変えない
    assert d.observe(ac.IN_STOCK, NOW + timedelta(minutes=25)) == ac.IN_STOCK


def test_デバウンス_長期間あいた候補は連続にしない():
    d = ac.Debouncer(2, max_gap=timedelta(hours=1))
    d.observe(ac.IN_STOCK, NOW)
    assert d.observe(ac.IN_STOCK, NOW + timedelta(hours=10)) == ac.UNKNOWN              # 10時間あいたので1回目から数え直す
    assert d.observe(ac.IN_STOCK, NOW + timedelta(hours=10, minutes=10)) == ac.IN_STOCK


def test_確定状態も期限を過ぎれば現在の状態にならない():
    d = ac.Debouncer(1)
    d.observe(ac.IN_STOCK, NOW)
    assert d.current(NOW + timedelta(hours=1)) == ac.IN_STOCK
    assert d.current(NOW + timedelta(hours=4)) == ac.UNKNOWN
