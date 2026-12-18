# -*- coding: utf-8 -*-
"""複数店舗の在庫判定: 商品 ID だけの一致で、別の店の在庫が利益候補を維持できないこと（合成データ）。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import internal_monitor as im  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)


def rec(store="A", price=100000, **k):
    r = {"product_id": "p1", "name": "商品", "status": "実行可能A", "current_buyback": 130000, "actual_buy_price": price, "net_estimated": 28200, "limits": {},
         "best_source": "買取A", "independent_sources_fresh": 2, "buy_channel": store, "buy_url": f"https://{store}.example/p"}
    r.update(k)
    return r


def ent(store, state="IN_STOCK", price=100000, ago_h=1, **k):
    at = (NOW - timedelta(hours=ago_h)).isoformat()
    e = {"key": f"p1|{store}", "product_id": "p1", "store_id": store, "state": state, "price": price, "last_checked_at": at, "latest_attempt_ok": True,
         "expected_model_number": "M1", "observed_model_number": "M1", "expected_capacity": "256GB", "observed_capacity": "256GB",
         "expected_color": "black", "observed_color": "black", "expected_jan": "49", "observed_jan": "49", "membership_required": False}
    e.update(k)
    return e


def view(*es):
    return {"entries": {e["key"]: e for e in es}}


def run(recs, *es):
    return im._executable(recs, view(*es) if es else None, NOW)


def test_1_A店黒字だが売り切れ_B店在庫ありだが赤字(tmp_path=None):
    ex, dr = run([rec("A")], ent("A", "OUT_OF_STOCK"), ent("B", "IN_STOCK", price=125000))
    assert ex == [] and dr[0]["reason"] == "not_buyable_now"                                   # B 店の在庫で A 店の利益候補を維持しない


def test_2_A店取得失敗_B店在庫あり():
    ex, dr = run([rec("A")], ent("A", latest_attempt_ok=False), ent("B"))
    assert ex == [] and dr[0]["reason"] == "latest_attempt_failed"


def test_3_A店価格上昇_B店価格維持():
    ex, dr = run([rec("A", price=100000)], ent("A", price=110000), ent("B", price=100000))
    assert ex == [] and dr[0]["reason"] == "price_changed"


def test_4_A店会員限定_B店一般販売():
    ex, dr = run([rec("A")], ent("A", membership_required=True), ent("B"))
    assert ex == [] and dr[0]["reason"] == "membership_required"


def test_5_同一商品名で容量違い():
    ex, dr = run([rec("A")], ent("A", observed_capacity="512GB"))
    assert ex == [] and dr[0]["reason"] == "sku_mismatch:capacity"


def test_6_本体とセット商品_7_通常版と限定版_JANと型番の食い違い():
    assert run([rec("A")], ent("A", observed_jan="50"))[1][0]["reason"] == "sku_mismatch:jan"
    assert run([rec("A")], ent("A", observed_model_number="M1-LTD"))[1][0]["reason"] == "sku_mismatch:model_number"
    assert run([rec("A")], ent("A", observed_color="white"))[1][0]["reason"] == "sku_mismatch:color"


def test_8_旧観測は在庫あり_最新観測は不明():
    ex, dr = run([rec("A")], ent("A", "IN_STOCK", ago_h=30))                                    # 有効期間（3 時間）を過ぎた在庫ありは購入可能ではない
    assert ex == [] and dr[0]["reason"] == "not_buyable_now"
    ex, dr = run([rec("A")], ent("A", "UNKNOWN"))
    assert ex == [] and dr


def test_9_取得元の許可失効_経路を確認していない店は維持しない():
    ex, dr = run([rec("A")], ent("B"))                                                         # 商品は B 店だけ確認。A 店の経路は確認できていない
    assert ex == [] and dr[0]["reason"] == "route_not_verified_by_probe"


def test_10_購入経路の変更後_元の経路の記録は新しい経路の在庫で維持されない():
    ex, dr = run([rec("B", price=105000)], ent("A"), ent("B", price=105000))
    assert [e["product_id"] for e in ex] == ["p1"] and ex[0]["buy_channel"] == "B"
    ex, dr = run([rec("C")], ent("A"), ent("B"))
    assert ex == []


def test_確認した行が全く無ければ購入側の集計の鮮度だけで判定する_確認した店が合えば維持する():
    assert [e["product_id"] for e in run([rec("A")])[0]] == ["p1"]
    assert [e["product_id"] for e in run([rec("A")], ent("A"), ent("B", "OUT_OF_STOCK"))[0]] == ["p1"]     # 他店の売り切れは A 店の経路に影響しない


def test_通知候補の重複判定は_商品IDと利益額だけでなく_購入経路と価格も区別する():
    import inspect
    src = inspect.getsource(im.run)
    assert 'e["product_id"], e["net_estimated"]' not in src and "buy_url" in src and "actual_buy_price" in src
