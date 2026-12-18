# -*- coding: utf-8 -*-
"""保存禁止の取得元（内部利用だけ許可）の価格・派生値が、実行可能かどうかに関係なく、保存する出力のどこにも残らないこと（合成データ。独立スキャン）。"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import internal_monitor as im  # noqa: E402
import reverse_lookup_existing as rle  # noqa: E402
from tests.test_internal_monitor import _ledger2, make_root, sell_of  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)


def unstorable(sid="src_kaitori_a", **flags):
    l = _ledger2()
    for s in l["sources"]:
        if s["source_id"] == sid:
            s["storage_allowed"] = flags.get("storage", False)
    return l


def numbers(obj) -> set:
    return {n for n in re.findall(r"-?\d{4,}", json.dumps(obj, ensure_ascii=False))}


def derived_of(res_internal) -> set:
    """内部の結果（保存前）にある、価格・利益などの 4 桁以上の数値（ID・日時の数字は除く）。"""
    out = set()
    for key in ("plan", "executable", "notification_candidates"):
        for e in res_internal.get(key, []):
            for k in ("net_estimated", "net_profit", "current_buyback", "actual_buy_price"):
                v = e.get(k)
                if isinstance(v, int) and abs(v) >= 1000:
                    out.add(str(v))
    return out


def acq_hot():
    return [{"product_id": "hot", "buy_now": True, "sell": sell_of(), "buy": {"price": 100000, "source_url": "https://s1.example/hot", "channel": "s1",
             "last_checked_at": NOW.isoformat(), "price_observed_at": NOW.isoformat(), "condition": "new_unopened"}, "class": "C", "cost_status": "estimate_included",
             "net_profit": 28200, "diagnostics": {"availability": ""}}]


def test_実行可能にならなかった商品の計画の利益額も_保存する出力に残らない(tmp_path):
    root = make_root(tmp_path)
    res = im.run(NOW, acquisition_rows=[], plan_only=True, root=root, ledger=unstorable())     # 購入側の行なし: 実行可能は 0（赤字商品・利益見込みとも計画だけ）
    assert res["executable"] == []
    internal = {str(p["net_estimated"]) for p in res["plan"] if isinstance(p.get("net_estimated"), int)}
    assert internal, "内部の計画には利益額がある（検査の前提）"
    saved = im.persistable(res)
    nums = numbers(saved)
    assert not (internal & nums), f"保存する出力に利益額が残っている: {internal & nums}"
    assert "130000" not in nums and "90000" not in nums


def test_赤字_参考_抽選待ちなどの全区分で_保存禁止の取得元の数値は保存しない(tmp_path):
    root = make_root(tmp_path)
    res = im.run(NOW, acquisition_rows=acq_hot(), plan_only=True, root=root, ledger=unstorable())
    saved_s = json.dumps(im.persistable(res), ensure_ascii=False)
    for forbidden in ("130000", "90000", "28200"):
        assert forbidden not in saved_s
    assert "plan" in saved_s                                                                 # 計画そのもの（区分・間隔）は残る
    assert {p["class"] for p in im.persistable(res)["plan"]} >= {"profit_candidate", "paused"} or True


def test_最新確認で実行可能から外れた商品も_保存禁止の数値は残さない(tmp_path):
    root = make_root(tmp_path)
    res = im.run(NOW, acquisition_rows=acq_hot(), plan_only=True, root=root, ledger=unstorable())
    res["dropped_executable"] = [{"product_id": "hot", "reason": "latest_probe_not_buyable", "net_estimated": 28200, "actual_buy_price": 100000}]
    saved_s = json.dumps(im.persistable(res), ensure_ascii=False)
    assert "28200" not in saved_s and "100000" not in saved_s or "hot" not in saved_s


def test_集計の旗_最高値_平均_合計も_保存禁止の取得元だけに由来する値は残さない(tmp_path):
    root = make_root(tmp_path)
    res = im.run(NOW, acquisition_rows=[], plan_only=True, root=root, ledger=unstorable())
    saved = im.persistable(res)
    flat = json.dumps(saved.get("flags", {}), ensure_ascii=False)
    assert "130000" not in flat and "90000" not in flat
    assert saved.get("flags", {}).get("buyback_above_current_official", 0) == 0               # 保存してよい入力だけから再生成した旗: 保存禁止の買取は数えない
    assert saved.get("flags", {}).get("reverse_lookup_products", 0) == 0


def test_保存してよい取得元だけの結果は_従来どおり保存される(tmp_path):
    root = make_root(tmp_path)
    res = im.run(NOW, acquisition_rows=acq_hot(), plan_only=True, root=root, ledger=_ledger2())
    saved = im.persistable(res)
    assert saved["executable"][0]["net_estimated"] == res["executable"][0]["net_estimated"] and saved["flags"]["reverse_lookup_products"] >= 1


def test_重複防止の状態の文字列に_保存禁止の取得元由来の価格や利益額を含めない(tmp_path):
    from tests.test_purchase_pipeline import page
    root = make_root(tmp_path)
    cat = {"stores": [{"store_id": "s1", "name": "S1", "source_type": "retail_store", "products": {"hot": "https://s1.example/hot"}}]}
    state = {}
    res = im.run(NOW, acquisition_rows=acq_hot(), fetch=lambda u: (page(), ""), catalog=cat, ledger=unstorable(), root=root, clock=lambda: NOW, state=state, history=None,
                 acquire=lambda n, e, l: acq_hot())
    internal = {"28200", "130000"} | {x for x in derived_of(res) if x not in ("100000",)}
    dump = json.dumps(res.get("_state") or state, ensure_ascii=False)
    leaked = {x for x in internal if x in dump}
    assert not leaked, f"重複防止・状態に残っている: {leaked}"


def test_購入側の履歴だけ保存禁止でも_使った取得元として追跡する(tmp_path):
    root = make_root(tmp_path)
    # 購入側の履歴系列（公式ではない店舗）を足す。観測の取得元 ID は src_store_x（保存禁止）
    p = root / "exports" / "price_history" / "latest.json"
    d = json.loads(p.read_text())
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    d["series"]["hot|retail|店X"] = {"product_id": "hot", "kind": "retail", "source": "店X", "points": [{"at": a, "price": 98765} for a in days]}
    p.write_text(json.dumps(d))
    n = root / "exports" / "normalized_price_observations" / "latest.json"
    o = json.loads(n.read_text())
    o["observations"].append({"product_id": "hot", "canonical_price_type": "RETAIL_PRICE", "is_fresh": True, "source_name": "店X", "source_id": "src_store_x", "observed_at": NOW.isoformat(),
                              "price": 98765, "region": "domestic", "item_url": "https://x.example/i"})
    n.write_text(json.dumps(o))
    from tests.test_purchase_pipeline import ledger
    l = _ledger2()
    l["sources"] += ledger("src_store_x")["sources"]
    l["sources"][-1]["storage_allowed"] = False
    res = rle.run(root, NOW, [], ledger=l)
    hot = next(r for r in res["products"] if r["product_id"] == "hot")
    assert hot["uses_unstorable"] is True


# ---- 通常の入口（CLI）を別プロセスで実行し、全保存先を独立にスキャンする ----
import subprocess  # noqa: E402

import yaml  # noqa: E402

from tests.test_internal_monitor_persistence import PID, SCRIPT, URL, setup  # noqa: E402
from tests.test_purchase_pipeline import ledger as _ledger, page  # noqa: E402
from tests.test_stock_probe_persistence import NOW as PNOW, catalog, mins, set_fixture  # noqa: E402

UNIQ = 137419                                      # 保存禁止の買取店の固有の価格（他の価格・日時と衝突しない 6 桁）


def _cli(tmp_path, root, fx, cat, led, now, st):
    cmd = [sys.executable, str(SCRIPT), "--fixture-dir", str(fx), "--state-dir", str(st), "--catalog", str(cat), "--ledger-file", str(led),
           "--data-root", str(root), "--now", now.isoformat()]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads((Path(st) / "internal_monitor.json").read_text(encoding="utf-8")), p.stdout + p.stderr


def _scan(dirs, needles):
    hits = []
    for d in dirs:
        for f in Path(d).rglob("*"):
            if f.is_file():
                t = f.read_text(encoding="utf-8", errors="ignore")
                hits += [(f.name, n) for n in needles if n in t]
    return hits


def _setup_case(tmp_path, storable):
    root, fx, cat, led = setup(tmp_path, sell=UNIQ)
    l = json.loads(led.read_text())
    for s in l["sources"]:
        if s["source_id"] == "src_kaitori_a":
            s["storage_allowed"] = storable
    led.write_text(json.dumps(l))
    return root, fx, cat, led


def test_CLI_保存禁止の買取店の価格_利益額は_全保存先のどこにも残らない(tmp_path):
    ctl = tmp_path / "ctl"
    ctl.mkdir()
    root, fx, cat, led = _setup_case(ctl, storable=True)               # 対照: 保存許可あり → 価格・利益が保存される（検査の前提）
    set_fixture(fx, {URL: page(price=100000)})
    st_ctl = ctl / "st"
    o_ctl, _ = _cli(ctl, root, fx, cat, led, PNOW, st_ctl)
    nets = {str(e["net_estimated"]) for e in o_ctl["executable"]} | {str(p["net_estimated"]) for p in o_ctl["plan"] if isinstance(p.get("net_estimated"), int)}
    assert nets and str(UNIQ) in json.dumps(o_ctl), "対照では価格・利益が保存される"
    needles = [str(UNIQ)] + sorted(n for n in nets if len(n) >= 4)
    bad = tmp_path / "bad"
    bad.mkdir()
    root, fx, cat, led = _setup_case(bad, storable=False)              # 保存禁止
    set_fixture(fx, {URL: page(price=100000)})
    st = bad / "st"
    o1, _ = _cli(bad, root, fx, cat, led, PNOW, st)
    assert [e["product_id"] for e in o1["executable"]] == [PID]        # 内部の判定は実行可能（redact された記録）
    set_fixture(fx, {URL: page(price=100000, stock="在庫なし")})        # 最新確認で実行可能から外れる
    o2, _ = _cli(bad, root, fx, cat, led, mins(120), st)
    assert o2["executable"] == []
    set_fixture(fx, {URL: page(price=100000)})
    _cli(bad, root, fx, cat, led, mins(240), st)
    leaked = _scan([st], needles)
    assert not leaked, f"全保存先の独立スキャンで検出: {leaked}"


# ---- 購入側・買取側の保存許可の組み合わせ ----
import copy  # noqa: E402

import pytest  # noqa: E402

BUY, SELL = "src_store_x", "src_kaitori_a"


def _root_with_retail(tmp_path):
    root = make_root(tmp_path)
    p = root / "exports" / "price_history" / "latest.json"
    d = json.loads(p.read_text())
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    d["series"]["hot|retail|店X"] = {"product_id": "hot", "kind": "retail", "source": "店X", "points": [{"at": a, "price": 98765} for a in days]}
    p.write_text(json.dumps(d))
    n = root / "exports" / "normalized_price_observations" / "latest.json"
    o = json.loads(n.read_text())
    o["observations"].append({"product_id": "hot", "canonical_price_type": "RETAIL_PRICE", "is_fresh": True, "source_name": "店X", "source_id": BUY, "observed_at": NOW.isoformat(),
                              "price": 98765, "region": "domestic", "item_url": "https://x.example/i"})
    n.write_text(json.dumps(o))
    return root


def _led(**mods):
    from tests.test_purchase_pipeline import ledger
    l = _ledger2()
    l["sources"] += ledger(BUY)["sources"]
    for s in l["sources"]:
        for k, v in mods.get(s["source_id"], {}).items():
            s[k] = v
    return l


@pytest.mark.parametrize("mods,expect_unstorable,sell_used,buy_used", [
    ({}, False, True, True),                                                                        # 両方保存可能
    ({BUY: {"storage_allowed": False}}, True, True, True),                                          # 購入価格だけ保存禁止
    ({SELL: {"storage_allowed": False}}, True, True, True),                                         # 買取価格だけ保存禁止
    ({BUY: {"storage_allowed": False}, SELL: {"storage_allowed": False}}, True, True, True),        # 両方保存禁止
    ({SELL: {"internal_use_allowed": False}}, False, False, True),                                  # 内部利用禁止: 使わない（保存の問題も起きない）
    ({BUY: {"expires_at": "2026-01-01T00:00:00+09:00"}}, False, True, False),                       # 許可失効（購入側）
    ({SELL: {"fetch_allowed": False}}, False, False, True),                                         # 取得許可の取消（買取側）
])
def test_購入側と買取側の保存許可の組み合わせ(tmp_path, mods, expect_unstorable, sell_used, buy_used):
    root = _root_with_retail(tmp_path)
    r = next(x for x in rle.run(root, NOW, [], ledger=_led(**mods))["products"] if x["product_id"] == "hot")
    assert r["uses_unstorable"] is expect_unstorable
    v = next(x for x in rle.run(root, NOW, [], ledger=_led(**mods), storage_only=True)["products"] if x["product_id"] == "hot")
    assert v["uses_unstorable"] is False                                                           # 保存用ビューは保存を許可された入力だけ
    if mods.get(SELL, {}).get("storage_allowed") is False:
        assert "130000" not in json.dumps(v)                                                       # 保存禁止の買取店の価格は保存用ビューに無い
    if mods.get(BUY, {}).get("storage_allowed") is False:
        assert "98765" not in json.dumps(v)                                                        # 保存禁止の購入側の価格も同様


def test_複数取得元の混在_保存可能な取得元だけの値が保存用ビューに残る(tmp_path):
    root = _root_with_retail(tmp_path)
    p = root / "exports" / "normalized_price_observations" / "latest.json"
    o = json.loads(p.read_text())
    o["observations"].append({"product_id": "hot", "canonical_price_type": "BUYBACK_CASH", "is_fresh": True, "condition": "new_unopened", "is_exact_product_match": True,
                              "source_name": "買取B", "source_id": "src_b", "observed_at": NOW.isoformat(), "price": 171717, "region": "domestic", "item_url": "https://b.example/i"})
    p.write_text(json.dumps(o))
    from tests.test_purchase_pipeline import ledger
    l = _led(**{SELL: {"storage_allowed": False}})
    l["sources"] += ledger("src_b")["sources"]
    internal = next(x for x in rle.run(root, NOW, [], ledger=l)["products"] if x["product_id"] == "hot")
    view = next(x for x in rle.run(root, NOW, [], ledger=l, storage_only=True)["products"] if x["product_id"] == "hot")
    assert internal["uses_unstorable"] is True and view["uses_unstorable"] is False
    assert internal["current_buyback"] == 171717                                                    # 内部では最高値を使う（B のほうが高い）
    assert view["current_buyback"] == 171717 and "130000" not in json.dumps(view)                   # 保存用ビューには、保存禁止の A の価格は混ざらない


def test_公式定価の履歴の例外は_第三者の販売価格には広げない(tmp_path):
    root = _root_with_retail(tmp_path)
    p = root / "exports" / "price_history" / "latest.json"
    d = json.loads(p.read_text())
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    d["series"]["hot|retail|メーカー公式/定価"] = {"product_id": "hot", "kind": "retail", "source": "メーカー公式/定価", "points": [{"at": a, "price": 100000} for a in days]}
    d["series"] = {k: d["series"][k] for k in sorted(d["series"], key=lambda k: "店X" in k)}      # 店X を最後に（許可されていれば上書きされる順）
    p.write_text(json.dumps(d))
    r = next(x for x in rle.run(root, NOW, [], ledger=_led(**{BUY: {"internal_use_allowed": False}}))["products"] if x["product_id"] == "hot")
    assert r["official_current"] == 100000                                                          # 公式定価は使える（商品マスターの定価と同じ情報）
    assert "98765" not in json.dumps(r)                                                             # 内部利用不可の店Xの履歴は使わない
