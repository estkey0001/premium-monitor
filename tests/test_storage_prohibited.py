# -*- coding: utf-8 -*-
"""保存してはいけない取得元の価格と、そこから逆算できる派生値（最高買取価格・見積利益・区分・上限・利益率・通知候補・順位・前回の価格）が、
保存する結果に残らないことの確認（合成データ。固有の識別用価格を使い、保存した全ファイルを走査する）。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import discover_market as dm  # noqa: E402
import discover_products as dp  # noqa: E402
from src.market import product_discovery as pd  # noqa: E402
from src.market import publication_guard as pg  # noqa: E402
from src.market import synthetic_permissions as sp  # noqa: E402
from test_product_discovery import CAND, JST, NOW, PRODUCTS, make_root  # noqa: E402

REFS = pd.official_refs(CAND)
IDX = pd.master_index(PRODUCTS)
OK_SRC, NG_SRC = "src_kaitori_rudeya", "kaitori_shouten"            # 運営会社が既知の 2 社
HI, LO = 187654, 143210                                               # 識別用の価格（他の数値と混ざらない）
NAME = "iPhone 17e 256GB"


def item(sid, price, **k):
    return {"kind": "buyback_list", "source_id": sid, "name": NAME, "model_number": "MHRN4J/A", "price": price, "url": f"https://{sid}.example/x/{price}",
            "observed_at": NOW.isoformat(), "condition": "new_unopened", "evidence": "item", **k}


def disc(items, storable, allowed=lambda s: True):
    return pd.discover(items, IDX, REFS, NOW, costs_total=1800, storable=storable, allowed=allowed)


def dumped(x):
    return json.dumps(x, ensure_ascii=False, default=str)


def prices_absent(x, *prices):
    t = dumped(x)
    return all(str(p) not in t for p in prices)


def test_1_保存可能な店舗だけ_通常どおり計算する():
    out = disc([item(OK_SRC, LO)], lambda s: True)
    c = out["candidates"][0]
    assert c["best_buyback"] == LO and c["net_estimated"] == LO - 124800 - 1800 and OK_SRC in c["buybacks"] and out["suppressed_rows"] == 0


def test_2_保存禁止の店舗だけ_候補にも価格にも名前にも残さない():
    out = disc([item(NG_SRC, HI)], lambda s: False)
    assert out["candidates"] == [] and out["suppressed_rows"] == 1 and prices_absent(out, HI) and NAME not in dumped(out)


def test_3_最高価格が保存禁止_保存できる店舗の価格だけで最高買取価格と利益を計算する():
    out = disc([item(NG_SRC, HI), item(OK_SRC, LO)], lambda s: s == OK_SRC)
    c = out["candidates"][0]
    assert c["best_buyback"] == LO and c["net_estimated"] == LO - 124800 - 1800 and c["tier_if_purchasable"] == pd.rl_tier(c["net_estimated"])
    assert prices_absent(out, HI, HI - 124800 - 1800) and out["suppressed_rows"] == 1 and c["independent_sources"] == 1


def test_4_最高価格が保存可能_保存禁止の安い価格は派生値に影響しない():
    out = disc([item(OK_SRC, HI), item(NG_SRC, LO)], lambda s: s == OK_SRC)
    c = out["candidates"][0]
    assert c["best_buyback"] == HI and prices_absent(out, LO)


def test_5_保存許可が途中で失効_前回の価格と派生値を引き継がない():
    first = disc([item(OK_SRC, HI), item(NG_SRC, LO)], lambda s: True)
    prev = pd.merge_state({}, first, NOW, refs=REFS, costs_total=1800, storable=lambda s: True, allowed=lambda s: True)
    assert str(HI) in dumped(prev)
    now2 = NOW + timedelta(hours=1)
    found2 = pd.discover([item(NG_SRC, LO)], IDX, REFS, now2, costs_total=1800, storable=lambda s: s == NG_SRC, allowed=lambda s: True)   # OK_SRC が失効
    merged = pd.merge_state(prev, found2, now2, refs=REFS, costs_total=1800, storable=lambda s: s == NG_SRC, allowed=lambda s: True)
    assert prices_absent(merged, HI, HI - 124800 - 1800) and merged["candidates"][0]["best_buyback"] == LO


def test_6_保存済み候補に旧価格が残っている_再保存時に作り直して外す():
    first = disc([item(OK_SRC, HI)], lambda s: True)
    prev = pd.merge_state({}, first, NOW, refs=REFS, costs_total=1800, storable=lambda s: True, allowed=lambda s: True)
    clean, info = pd.sanitize_saved(prev, REFS, 1800, storable=lambda s: False, allowed=lambda s: True)
    c = clean["candidates"][0]
    assert info["candidates_rewritten"] == 1 and info["removed_rows"] == 1 and c["buybacks"] == {} and c["best_buyback"] is None and c["net_estimated"] is None
    assert c["independent_sources"] == 0 and c["tier_if_purchasable"] in ("none", pd.rl_tier(None)) and prices_absent(clean, HI, HI - 124800 - 1800)


def test_7_過去の候補が今回の取得に存在しなくても_許可の無い価格は残さない():
    first = disc([item(OK_SRC, HI)], lambda s: True)
    prev = pd.merge_state({}, first, NOW, refs=REFS, costs_total=1800, storable=lambda s: True, allowed=lambda s: True)
    merged = pd.merge_state(prev, {"candidates": [], "announcements": []}, NOW + timedelta(hours=1), refs=REFS, costs_total=1800,
                            storable=lambda s: False, allowed=lambda s: False)
    assert len(merged["candidates"]) == 1 and prices_absent(merged, HI)                      # 候補は消えないが、価格・派生値・（保存できない取得元由来の）名前は残さない
    assert NAME not in dumped(merged) or "iPhone 17e" in REFS.get(merged["candidates"][0]["line_key"], {}).get("name", "")


def test_8_許可台帳が削除された_すべての取得元が許可なし():
    for ledger in (None, {}, {"schema": "publication_ledger/1", "sources": []}):
        store = lambda s, led=ledger: bool(pg.can_store(led, s, NOW))      # noqa: E731
        allow = lambda s, led=ledger: bool(pg.can_use_internally(led, s, NOW))      # noqa: E731
        out = pd.discover([item(OK_SRC, HI)], IDX, REFS, NOW, costs_total=1800, storable=store, allowed=allow)
        assert out["candidates"] == [] and prices_absent(out, HI)


def test_9_取得元が未登録なら許可なし():
    ledger = {"schema": "publication_ledger/1", "sources": []}
    out = pd.discover([item("unregistered_source", HI)], IDX, REFS, NOW, costs_total=1800,
                      storable=lambda s: bool(pg.can_store(ledger, s, NOW)), allowed=lambda s: bool(pg.can_use_internally(ledger, s, NOW)))
    assert out["candidates"] == [] and out["suppressed_rows"] == 1


def test_10_取得禁止と保存禁止が混在_どちらも使わない():
    items = [item(OK_SRC, HI), item(NG_SRC, LO), item("third_source", 150001)]
    out = pd.discover(items, IDX, REFS, NOW, costs_total=1800, storable=lambda s: s != NG_SRC, allowed=lambda s: s != OK_SRC)
    assert prices_absent(out, HI, LO) and out["suppressed_rows"] == 2 and out["candidates"][0]["best_buyback"] == 150001


def test_保存した全ファイルに禁止価格と派生値が残らない_scripts経由(tmp_path):
    """discover_products の保存内容と、discover_market の保存内容（実際に書き出す JSON）を走査する。"""
    root = make_root(tmp_path)
    html_prices = ("138000", "140000", "200000", "190000")
    from tests.test_buyback_rudeya_items import _ledger
    from test_product_discovery import HTML
    res = dp.run(NOW, root=root, ledger=_ledger(storage_allowed=False), fetch=lambda u: (HTML, ""))
    out = tmp_path / "pc.json"
    out.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    t = out.read_text(encoding="utf-8")
    assert not any(p in t for p in html_prices) and not any(str(n) in t for n in (138000 - 124800 - 1800, 200000 - 219800 - 1800))
    # 前回の保存内容（許可があったとき）から、許可が失効した今回へ
    r1 = dp.run(NOW, root=root, ledger=_ledger(), fetch=lambda u: (HTML, ""))
    assert "138000" in json.dumps(r1)
    r2 = dp.run(NOW + timedelta(hours=1), root=root, ledger=_ledger(storage_allowed=False), fetch=lambda u: (HTML, ""), state={"candidates": r1})
    t2 = json.dumps(r2, ensure_ascii=False)
    assert not any(p in t2 for p in html_prices) and "138000" not in t2


def test_市場パイプラインの保存結果にも_保存禁止の取得元の価格と派生値が残らない(tmp_path):
    from test_market_pipeline import PERM, bb, jan, run, shop, sig
    j, name = jan(5151), "テストカメラ 保存禁止 256GB"
    B = [bb(name, j, 180321), bb(name, j, 150123, src="kaitori_shouten")]
    out = run([sig(name, j, 100000)], B, [shop(name, j, 100000)], perm=PERM(storable=lambda s: s != "src_kaitori_rudeya"))
    t = dumped(out)
    c = next(x for x in out["candidates"] if x.get("name") == name)
    assert prices_absent(out, 180321, 180321 - 100000, 180321 - 100000 - 1800) and c["best_buyback"] == 150123
    assert out["stats"]["buyback_rows_not_storable"] == 1 and "180321" not in t
    out2 = run([sig(name, j, 100000)], B, [shop(name, j, 100000)], perm=PERM(storable=lambda s: False))
    assert all(x.get("best_buyback") is None for x in out2["candidates"]) and prices_absent(out2, 180321, 150123)
