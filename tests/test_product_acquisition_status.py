# -*- coding: utf-8 -*-
"""商品別の取得状況の集計（scripts/product_acquisition_status.py。読み取り専用）のテスト。"""
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("pas", ROOT / "scripts" / "product_acquisition_status.py")
pas = importlib.util.module_from_spec(spec)
sys.modules["pas"] = pas
spec.loader.exec_module(pas)

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=JST)


def _ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


def test_鮮度の区分の境界():
    f = lambda v: pas.freshness_bucket(v, NOW)  # noqa: E731
    assert f(_ago(hours=23)) == "24h"
    assert f(_ago(hours=24, minutes=1)) == "72h"
    assert f(_ago(days=3, minutes=1)) == "7d"
    assert f(_ago(days=7, minutes=1)) == "14d"
    assert f(_ago(days=14, minutes=1)) == "expired"


def test_日時が読めないものと未来の日時は日時なし():
    assert pas.freshness_bucket("", NOW) == "no_timestamp"
    assert pas.freshness_bucket("不明", NOW) == "no_timestamp"
    assert pas.freshness_bucket((NOW + timedelta(days=2)).isoformat(), NOW) == "no_timestamp"


def test_0円や負の値は取得できた価格に数えない():
    assert pas._money(0) is None and pas._money(-5) is None and pas._money(None) is None
    assert pas._money("12000") == 12000


def test_取得店舗数と独立した情報源数は別():
    assert pas._domain("https://www.net-chuko.com/ec/x") == "net-chuko.com"
    assert pas._domain("https://kaitori-rudeya.com/a") == "kaitori-rudeya.com"
    assert pas._domain("https://a.example.co.jp/x") == "example.co.jp"


def _row(**kw):
    base = {"category": "camera", "purchasable_price": None, "fresh_new_buyback": False, "profit_calculable": False,
            "net_profit": None, "independent_sources": 0, "confirmed_buyback_shops": 0, "buyback_shops": 0,
            "new_buyback_best": None, "used_buyback_best": None, "buyback_freshness": "no_timestamp",
            "purchasable_freshness": "no_timestamp", "official_price_state": "UNKNOWN"}
    base.update(kw)
    return base


def test_集計は純利益の閾値と複数の独立した買取先を数える():
    rows = [
        _row(net_profit=12000, profit_calculable=True, purchasable_price=100, fresh_new_buyback=True),
        _row(net_profit=35000, profit_calculable=True, independent_sources=2, confirmed_buyback_shops=2),
        _row(profit_calculable=True),              # 計算できたが利益が出ない
        _row(buyback_shops=3),                     # 確定前の複数店舗は独立した買取先に数えない
    ]
    s = pas.summarize(rows, NOW)["camera"]
    assert (s["monitored"], s["profit_calculable"]) == (4, 3)
    assert (s["net_profit_positive"], s["net_profit_ge_10000"], s["net_profit_ge_30000"]) == (2, 2, 1)
    assert s["multi_independent_buyback"] == 1 and s["multi_shop_buyback_unconfirmed"] == 1
    assert s["buy_and_sell_both"] == 1


def test_実データの集計は包含関係を守り_ファイルを書き換えない():
    before = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    d = pas.build()
    after = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    assert before == after
    for g, s in d["summary"].items():
        assert s["net_profit_ge_30000"] <= s["net_profit_ge_10000"] <= s["net_profit_positive"] <= s["profit_calculable"] <= s["monitored"], g
        assert s["buy_and_sell_both"] <= s["monitored"] and s["multi_independent_buyback"] <= s["buyback_obtained"], g
        assert sum(s["freshness"].values()) == s["monitored"], g
    assert d["tcg"]["purchasable_price_and_stock_products"] == 0  # 在庫の確認が無いものを購入可能と数えない
    json.dumps(d, ensure_ascii=False)
