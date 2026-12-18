# -*- coding: utf-8 -*-
"""商品状態の補完禁止・手動入力と許可台帳の分離・購入先と買取先の組み合わせの最適化（合成データ）。"""
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from src.market import condition as cnd
from src.market import manual_entry as me

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_market_pipeline import NOW, PERM, bb, jan, run, shop, sig  # noqa: E402
from test_market_pipeline_safety import J, NAME, base_B, csv_row, manual_obs, one  # noqa: E402


# ---- P1: 商品状態 ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expect", [("new_unopened", cnd.NEW_UNOPENED), ("new_unopened_simfree", cnd.NEW_UNOPENED), ("新品未開封", cnd.NEW_UNOPENED),
                                        ("new", cnd.NEW_OPEN_UNKNOWN), ("新品", cnd.NEW_OPEN_UNKNOWN), ("未使用品", cnd.UNUSED), ("used_a", cnd.USED), ("中古", cnd.USED),
                                        ("展示品", cnd.DISPLAY), ("整備済み品", cnd.REFURBISHED), ("", cnd.UNKNOWN), (None, cnd.UNKNOWN), (5, cnd.UNKNOWN),
                                        ("謎の状態", cnd.UNKNOWN), ("新品・中古", cnd.UNKNOWN), ("newish", cnd.UNKNOWN), ("renewed", cnd.UNKNOWN)])
def test_状態の正規化は補完せず_未知は状態不明(raw, expect):
    assert cnd.normalize(raw) == expect


@pytest.mark.parametrize("cond", ["", None, "謎の状態", "new", "新品", "中古", "used_a", "展示品", "整備済み品", "未使用品", "新品・中古", "newish", "__missing__"])
def test_購入側の状態が新品未開封と確認できなければ実行可能にしない(cond):
    kw = {} if cond == "__missing__" else {"item_condition": cond}
    R = shop(NAME, J, 100000)
    if cond == "__missing__":
        R.pop("item_condition")
    else:
        R.update(kw)
    c, _ = one(base_B(), [R], S=[sig(NAME, J, 100000)])
    assert not c["executable"], cond
    ok, _ = one(base_B(), [shop(NAME, J, 100000, item_condition="新品未開封")], S=[sig(NAME, J, 100000)])
    assert ok["executable"]


@pytest.mark.parametrize("cond", ["", None, "new", "新品", "used_a", "謎", "展示品"])
def test_買取側の状態が新品未開封と確認できなければ買取価格に使わない(cond):
    B = [bb(NAME, J, 140000, condition=cond), bb(NAME, J, 138000, src="kaitori_shouten", condition=cond)]
    c, _ = one(B, [shop(NAME, J, 100000)], S=[sig(NAME, J, 100000)])
    assert not c["executable"] and c["best_buyback"] is None


def test_新品と中古が混在する出品は_新品として採用しない():
    c, _ = one(base_B(), [shop(NAME, J, 100000, item_condition="新品・中古")], S=[sig(NAME, J, 100000)])
    assert not c["executable"]


# ---- P2: 手動入力と許可台帳の分離 -----------------------------------------------------------------------------------------------------
def test_手動入力でも取得元の許可は台帳で判定する_手動であることは根拠にならない():
    full = dict(confirmed_by="担当者1", conditions_confirmed="yes", item_condition_confirmed="yes", item_condition="新品未開封")
    o = manual_obs(**full)
    assert all(o["buyback"][0]["manual_confirmations"].values())
    out = run([sig(NAME, J, 100000)], o["buyback"], o["retail"], perm=PERM(allowed=lambda s: False))
    assert not any(c["executable"] for c in out["candidates"]) and out["stats"]["buyback_rows_not_allowed"] == 1 and out["stats"]["retail_rows_not_allowed"] == 1
    out2 = run([sig(NAME, J, 100000)], o["buyback"], o["retail"], perm=PERM(storable=lambda s: False))
    assert not any(c["executable"] for c in out2["candidates"]) and out2["stats"]["buyback_rows_not_storable"] == 1
    out3 = run([sig(NAME, J, 100000)], o["buyback"], o["retail"], perm=PERM(ok=()))                  # 仕入れ可否の台帳が無い（CSV に何を書いても OK にならない）
    assert not any(c["executable"] for c in out3["candidates"])


def test_手動CSVに仕入れ許可や取得元の許可の列は無く_書いても無視される():
    assert not any(k in me.COLUMNS for k in ("resale_ok", "resale_evidence_url", "resale_confirmed", "source_use_confirmed"))
    d = {c: "" for c in me.COLUMNS}
    d.update(product_name=NAME, jan=J, purchase_price="100000", retail_store="shop1", purchase_url="https://shop1.example/p", stock_state="在庫あり",
             item_condition="新品未開封", checked_at=(NOW - timedelta(hours=1)).isoformat(), confirmed_by="x", conditions_confirmed="yes", item_condition_confirmed="yes")
    row = ",".join(me.COLUMNS) + "\n" + ",".join('"' + d[c] + '"' for c in me.COLUMNS) + ',"resale_ok_extra"\n'
    got = me.parse(row, NOW)
    assert got["rows"] or got["rejected"]                                                             # 余分な列は検証で扱われ、許可にはならない


# ---- P4: 組み合わせの最適化 -----------------------------------------------------------------------------------------------------------
def test_最安値の販売店が仕入れ可否UNKNOWNなら_2番目に安い仕入れ可能な店で実行可能になる():
    R = [shop(NAME, J, 90000, src="unknownshop"), shop(NAME, J, 100000, src="shop1")]
    c, _ = one(base_B(), R, S=[sig(NAME, J, 100000)])
    assert c["executable"] and c["purchase_price"] == 100000 and c["resale_status"] == "OK" and c["pairs_evaluated"] == 2


def test_最高買取価格の店が条件不一致なら_条件一致の2番目の買取店と組み合わせる():
    B = [bb(NAME, J, 150000, color="black"), bb(NAME, J, 138000, src="kaitori_shouten", color="silver")]
    c, _ = one(B, [shop(NAME, J, 100000, color="silver")], S=[sig(NAME, J, 100000)])
    assert c["best_buyback"] == 138000 and c["independent_buyback_operators"] == 1
    assert c["profit"]["estimated_profit"] == 138000 - 100000 - 1800 and c["status"].startswith("実行可能")


def test_最安値の販売店の送料が高ければ_経費込みで最大の組み合わせを選ぶ():
    R = [shop(NAME, J, 99000, src="shop1", shipping_yen=8000), shop(NAME, J, 100000, src="shopB", shipping_yen=0)]
    c, _ = one(base_B(), R, S=[sig(NAME, J, 100000)])
    assert c["purchase_price"] == 100000                                                           # 99,000 円 + 送料 8,000 円より、100,000 円 + 送料 0 円
    assert c["executable"]


def test_最安値が売り切れや状態不明なら_購入できる別の店を選ぶ():
    R = [shop(NAME, J, 80000, src="shop1", item_condition="new"), shop(NAME, J, 100000, src="shopB")]
    c, _ = one(base_B(), R, S=[sig(NAME, J, 100000)])
    assert c["purchase_price"] == 100000 and c["executable"]


def test_色ごとに買取価格が違う場合_購入する色の買取価格で計算する():
    B = [bb(NAME, J, 150000, color="black"), bb(NAME, J, 150000, src="kaitori_shouten", color="black"),
         bb(NAME, J, 120000, color="silver"), bb(NAME, J, 119000, src="kaitori_shouten", color="silver")]
    c, _ = one(B, [shop(NAME, J, 100000, color="silver")], S=[sig(NAME, J, 100000)])
    assert c["best_buyback"] == 120000 and c["profit"]["estimated_profit"] == 120000 - 100000 - 1800


def test_実行可能_調査待ち_参考を分離する():
    ex, _ = one(base_B(), [shop(NAME, J, 100000)], S=[sig(NAME, J, 100000)])
    rs, _ = one(base_B(), [shop(NAME, J, 100000, src="unknownshop")], S=[sig(NAME, J, 100000)])
    rf, _ = one(base_B(), [shop(NAME, J, 100000, shipping_yen=None, shipping_basis="unknown")], S=[sig(NAME, J, 100000)])
    assert ex["status"].startswith("実行可能") and rs["status"] == "調査候補" and rf["status"] == "監視候補" and not rf["executable"]
