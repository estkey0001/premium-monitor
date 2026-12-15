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


def test_実データの集計は包含関係を守り_ファイルを書き換えない():
    before = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    d = pas.build()
    after = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    assert before == after
    for g, s in d["summary"].items():
        assert (s["net_ge_30000"] <= s["net_ge_10000"] <= s["net_positive"] <= s["net_computable"]
                <= s["buy_and_sell"] <= min(s["buy_now"], s["valid_new_buyback"])), g
        assert s["buy_now"] <= s["monitored"] and s["multi_independent_buyback"] <= s["monitored"], g
        assert sum(s["sell_freshness"].values()) == s["monitored"], g
        assert sum(s["class_counts"].values()) == s["monitored"], g
    assert d["tcg"]["purchasable_price_and_stock_products"] == 0  # 在庫の確認が無いものを購入可能と数えない
    json.dumps(d, ensure_ascii=False)


def test_抽選終了の商品は理論上の利益に残り_現在購入可能の集計に入らない():
    """本番の診断（GR IV HDF: net_profit 16200・LOTTERY_CLOSED・actionable false）を現在購入可能に混ぜない。"""
    d = pas.build()
    hdf = next(r for r in d["rows"] if r["product_id"] == "prod_gr4_hdf")
    if hdf["diagnostics"]["availability"] == "LOTTERY_CLOSED":
        assert hdf["class"] == "E"
        assert hdf["theoretical"] and hdf["theoretical"]["net_profit"] is not None
        assert hdf["buy_now"] is False
    cam = d["summary"]["camera"]
    assert cam["net_positive"] == 0 or all(
        r["class"] == "C" for r in d["rows"] if r["category"] == "camera" and r["buy_now"] and (r["net_profit"] or 0) > 0)
