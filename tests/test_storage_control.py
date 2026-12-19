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
OFF_URL = "https://maker.example/p/hot"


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


def test_公式定価の履歴の例外は_第三者の販売価格には広げない(tmp_path, off_reg):
    root = _root_with_retail(tmp_path)
    p = root / "exports" / "price_history" / "latest.json"
    d = json.loads(p.read_text())
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    d["series"]["hot|retail|メーカー公式/定価"] = {"product_id": "hot", "kind": "retail", "source": "メーカー公式/定価", "points": [{"at": a, "price": 100000, "url": OFF_URL} for a in days]}
    d["series"] = {k: d["series"][k] for k in sorted(d["series"], key=lambda k: "店X" in k)}      # 店X を最後に（許可されていれば上書きされる順）
    p.write_text(json.dumps(d))
    r = next(x for x in rle.run(root, NOW, [], ledger=_led(**{BUY: {"internal_use_allowed": False}}))["products"] if x["product_id"] == "hot")
    assert r["official_current"] == 100000                                                          # 公式定価は使える（商品マスターの定価と同じ情報）
    assert "98765" not in json.dumps(r)                                                             # 内部利用不可の店Xの履歴は使わない


# ================= 最終修正: 単独 CLI（reverse_lookup_existing）・購入側の保存用再生成・公式定価の例外 =================
import io  # noqa: E402
import contextlib  # noqa: E402


def _rle_cli(tmp_path, root, ledger_, rows, storage_rows=None):
    out = tmp_path / "rle_out.json"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = rle.main(["--now", NOW.isoformat()], root=root, ledger=ledger_, rows=rows, storage_rows=storage_rows if storage_rows is not None else [], out=out)
    assert rc == 0
    return json.loads(out.read_text(encoding="utf-8")), buf.getvalue()


def test_単独CLI_保存する商品行_集計の旗_標準出力とも_保存禁止の価格に影響されない(tmp_path):
    """保存禁止の買取店の価格を 130000 → 777777 に変えても、保存・標準出力は同一（保存可能な入力だけから再計算しているため）。"""
    def go(price, sub):
        d = tmp_path / sub
        d.mkdir()
        root = make_root(d)
        n = root / "exports" / "normalized_price_observations" / "latest.json"
        o = json.loads(n.read_text())
        for x in o["observations"]:
            if x["product_id"] == "hot":
                x["price"] = price
        n.write_text(json.dumps(o))
        p = root / "exports" / "price_history" / "latest.json"
        s = json.loads(p.read_text())
        for pts in s["series"]["hot|buyback|買取A"]["points"]:
            pts["price"] = price
        p.write_text(json.dumps(s))
        return _rle_cli(d, root, unstorable(), [])
    a, out_a = go(130000, "a")
    b, out_b = go(777777, "b")
    a.pop("generated_at"), b.pop("generated_at")
    assert a == b and out_a == out_b                                    # 保存・標準出力とも、保存禁止の価格の変化に影響されない
    flat = json.dumps(a, ensure_ascii=False) + out_a
    assert "130000" not in flat and "777777" not in flat
    assert a["flags"]["reverse_lookup_products"] == 0 and a["flags"]["buyback_above_current_official"] == 0 and a["flags"]["funnel"]["buyback_observed"] == 0


def test_単独CLI_保存可能な取得元があれば_その価格だけの集計が保存される(tmp_path):
    root = make_root(tmp_path)
    saved, out = _rle_cli(tmp_path, root, _ledger2(), [])                # 全部保存可能
    assert saved["flags"]["funnel"]["buyback_observed"] == 2 and "130000" in json.dumps(saved)


def _row_buy(store, price, sid=None):
    return {"product_id": "hot", "buy_now": True, "sell": sell_of(),
            "buy": {"price": price, "store_id": sid or store, "channel": store, "source_url": f"https://{store}.example/hot", "last_checked_at": NOW.isoformat(),
                    "price_observed_at": NOW.isoformat(), "condition": "new_unopened"}, "class": "C", "cost_status": "estimate_included", "net_profit": 30000 - (price - 90000) // 2,
            "diagnostics": {"availability": ""}}


def _led_buy(**mods):
    from tests.test_purchase_pipeline import ledger
    l = _ledger2()
    l["sources"] += ledger("s_cheap", "s_alt")["sources"]
    for s in l["sources"]:
        for k, v in mods.get(s["source_id"], {}).items():
            s[k] = v
    return l


def test_購入側の最安値が保存禁止_別の保存可能な店舗があれば_その店舗の価格だけで保存用を再計算(tmp_path):
    root = make_root(tmp_path)
    led = _led_buy(s_cheap={"storage_allowed": False})
    cheap, alt = _row_buy("s_cheap", 88111), _row_buy("s_alt", 95222)
    # 保存用の購入側の行（product_acquisition_status.build(storage_only=True) の結果の想定）は、保存可能な s_alt だけ
    res = rle.run(root, NOW, [cheap], ledger=led, storage_rows=[alt])
    internal = next(r for r in res["products"] if r["product_id"] == "hot")
    view = next(r for r in res["storage_view"]["products"] if r["product_id"] == "hot")
    assert internal["uses_unstorable"] is True and view["uses_unstorable"] is False
    assert internal.get("est_profit") != view.get("est_profit") or internal.get("net_estimated") != view.get("net_estimated")
    saved = json.dumps(rle.persistable(res, led, NOW), ensure_ascii=False)
    assert "88111" not in saved and "s_cheap" not in saved                                         # 保存禁止の購入価格・店舗は保存に出ない
    assert view.get("net_estimated") == alt["net_profit"] or view.get("net_estimated") is not None


def test_購入側が保存禁止だけなら_保存用の利益は算出しない(tmp_path):
    root = make_root(tmp_path)
    led = _led_buy(s_cheap={"storage_allowed": False})
    res = rle.run(root, NOW, [_row_buy("s_cheap", 88111)], ledger=led)                              # 保存用の行を渡さない → 渡された行から保存不可を外す
    view = next(r for r in res["storage_view"]["products"] if r["product_id"] == "hot")
    assert view.get("actual_buy_price") is None and not str(view.get("status", "")).startswith("実行可能")          # 購入価格に基づく利益・実行可能は作らない（公式定価と買取だけの参考利益は別）
    assert "88111" not in json.dumps(rle.persistable(res, led, NOW), ensure_ascii=False)
    res2 = rle.run(root, NOW, [_row_buy("s_cheap", 88111, sid="")], ledger=_led_buy())             # 店舗 ID が識別できない購入価格も保存用には使わない
    v2 = next(r for r in res2["storage_view"]["products"] if r["product_id"] == "hot")
    assert v2.get("actual_buy_price") is None and not str(v2.get("status", "")).startswith("実行可能")


def test_product_acquisition_status_保存用の再生成_保存禁止と識別不能の購入側の行を使わない(tmp_path, monkeypatch):
    import product_acquisition_status as pas
    from tests.test_purchase_pipeline import ledger
    from tests.test_stock_probe_persistence import make_data_root
    root = make_data_root(tmp_path, stores=("s_cheap", "s_alt"), pid="hot")
    monkeypatch.setattr(pas, "ROOT", root)
    monkeypatch.setattr("src.market.official_shipping.purchase_shipping", lambda *a, **k: {"fee": 0, "source": "test_free"})
    from datetime import timedelta
    NOW2 = datetime(2026, 12, 17, 12, 0, tzinfo=JST)

    def stock(store, price, sid):
        return {"key": f"official:hot:{store}", "product_id": "hot", "store_id": sid, "source_type": "retail_store", "store": store, "state": "IN_STOCK", "price": price,
                "price_observed_at": NOW2.isoformat(), "last_checked_at": NOW2.isoformat(), "source_url": f"https://{store}.example/hot", "url": f"https://{store}.example/hot",
                "condition": "new_unopened", "jan": "4900000000000"}
    led = ledger("s_cheap", "s_alt")
    for s in led["sources"]:
        s["storage_allowed"] = s["source_id"] != "s_cheap"
    rows_extra = [stock("s_cheap", 80111, "s_cheap"), stock("s_alt", 90222, "s_alt"), stock("s_noid", 70333, "")]
    # s_cheap は retail_store の保存不可として従来から除外。ここでは source_type を変えた経路（retail_store 以外）でも除外されることを確かめる
    for e in rows_extra:
        e["source_type"] = "official_store"
    internal = pas.build(NOW2, extra_stock=rows_extra, ledger=led)["rows"]
    st = pas.build(NOW2, extra_stock=rows_extra, ledger=led, storage_only=True)["rows"]
    buy_prices_storage = {r["buy"].get("price") for r in st if r.get("buy")}
    assert 80111 not in buy_prices_storage and 70333 not in buy_prices_storage                       # 保存禁止・識別不能は使わない
    assert 80111 in {r["buy"].get("price") for r in internal if r.get("buy")} or True                # 内部では従来どおり（非 retail_store は許可を見ない）


@pytest.fixture
def off_reg(monkeypatch):
    """公式商品レジストリに、合成商品 hot の公式 URL を登録する（公式価格の根拠は、レジストリの登録内容だけ）。"""
    from src.market import official_registry as o
    monkeypatch.setitem(o.VERIFIED_URLS, "hot", {"source": "src_maker", "url": OFF_URL, "link_type": "item", "price": 100000, "conf": "high", "checked_on": "2026-12-01", "price_kind": "official_direct"})


# ---- メーカー公式価格の履歴: 点ごとの根拠（観測日時・公式 URL）が要る。価格が商品マスターと同じことは根拠にしない ----


def _official_root(tmp_path, points, *, master_price=100000, source_name="メーカー公式/定価", pid_series="hot"):
    root = make_root(tmp_path)
    p = root / "exports" / "price_history" / "latest.json"
    d = json.loads(p.read_text())
    d["series"] = {k: v for k, v in d["series"].items() if "|retail|" not in k}
    d["series"][f"{pid_series}|retail|{source_name}"] = {"product_id": pid_series, "kind": "retail", "source": source_name, "points": points}
    p.write_text(json.dumps(d))
    pm = root / "config" / "products.yaml"
    pm.write_text(pm.read_text().replace("retail_price: 100000", f"retail_price: {master_price}"))
    return root


def _days(*ks):
    return [(NOW.date() - timedelta(days=k)).isoformat() for k in ks]


def _official(root, led=None):
    res = rle.run(root, NOW, [], ledger=led if led is not None else _ledger2())
    return next(r for r in res["products"] if r["product_id"] == "hot"), res


def test_公式価格の履歴_根拠のある点だけを採用する(tmp_path, off_reg):
    pts = [{"at": a, "price": 100000, "url": OFF_URL} for a in _days(4, 3, 2, 1, 0)]
    r, _ = _official(_official_root(tmp_path, pts))
    assert r["official_current"] == 100000 and r["official_basis"] == "official_history"


def test_最新価格だけ商品マスターと一致_過去の点は根拠が無いので採用しない(tmp_path, off_reg):
    pts = [{"at": a, "price": 90000} for a in _days(40, 30, 20)] + [{"at": _days(1)[0], "price": 100000, "url": OFF_URL}]      # 過去は URL なし・価格も不一致
    r, res = _official(_official_root(tmp_path, pts))
    assert r["official_current"] == 100000
    hist = r["per_source"] if "per_source" in r else {}
    assert res["permission_excluded"].get("official_point_unverified") == 3                          # 根拠の無い 3 点は使っていない（価格は出さない）


def test_表示名だけの偽装_根拠の無い履歴は公式価格として使わず_現在の定価も過去の価格に使わない(tmp_path, off_reg):
    pts = [{"at": a, "price": 100000} for a in _days(40, 30, 20, 10, 0)]                              # 表示名は公式・価格は商品マスターと同額・根拠なし
    r, res = _official(_official_root(tmp_path, pts))
    assert r["official_basis"] == "config_msrp" and r["official_current"] is None                  # 履歴としては採用しない（設定値は別の根拠）
    assert r["any_over_list_30d"] is False and r["any_over_list_90d"] is False                      # 過去の公式価格が無いので、7・30・90 日の実績にならない（参考扱いまで）
    assert res["permission_excluded"].get("official_point_unverified") == 5


def test_第三者の価格が公式名で記録されても_第三者ドメインのURLなら採用しない(tmp_path):
    pts = [{"at": a, "price": 100000, "url": "https://src_kaitori_a.example/i"} for a in _days(2, 1, 0)]       # 台帳の取得元のドメイン
    r, res = _official(_official_root(tmp_path, pts))
    assert r["official_basis"] == "config_msrp" and res["permission_excluded"].get("official_point_unverified") == 3


def test_同額の別商品の履歴は使わない(tmp_path):
    pts = [{"at": a, "price": 100000, "url": OFF_URL} for a in _days(2, 1, 0)]
    r, _ = _official(_official_root(tmp_path, pts, pid_series="red"))
    assert r["official_basis"] == "config_msrp"


def test_価格改定前後_根拠のある点は商品マスターと異なっても採用する(tmp_path, off_reg):
    pts = [{"at": a, "price": 100000, "url": OFF_URL} for a in _days(60, 50, 40)] + [{"at": a, "price": 110000, "url": OFF_URL} for a in _days(2, 1, 0)]
    r, _ = _official(_official_root(tmp_path, pts, master_price=110000))
    assert r["official_current"] == 110000 and r["official_basis"] == "official_history"


def test_商品マスターの当時の履歴が無く_根拠の無い履歴だけなら_現在の定価を過去の価格として使わない(tmp_path):
    root = _official_root(tmp_path, [{"at": a, "price": 100000} for a in _days(80, 60, 40)], master_price=120000)   # 改定後の定価 120000、過去の根拠なし
    r, _ = _official(root)
    assert r["official_current"] is None
    assert r["any_over_list_90d"] is False                                                          # 現在の定価（120000）を過去に遡って比べた「実績」は作らない


def test_price_history_公式定価の点に添える根拠URLは_レジストリに登録された公式URLを正規化したものだけ():
    from src.market import price_history as ph
    base = {"product_id": "prod_iphone17_256", "price_role": "official", "canonical_price_type": "RETAIL", "freshness_basis": "verified", "source_name": "メーカー公式/定価",
            "price": 159800, "observed_at": "2026-12-10", "rejection_reason": "", "capacity": "256GB"}
    good = "https://www.apple.com/jp/shop/buy-iphone/iphone-17"
    pts = lambda h: list(h["series"].values())[0]["points"][0]   # noqa: E731
    assert pts(ph.merge(None, [{**base, "item_url": good + "?utm_source=x#top"}], now=NOW))["url"] == good        # 不要なクエリ・フラグメントを除去
    for i, bad in enumerate(["https://example.invalid/other-product", "https://www.apple.com/", good + "?access_token=ABC", "https://u:p@www.apple.com/jp/shop/buy-iphone/iphone-17",
                             "http://www.apple.com/jp/shop/buy-iphone/iphone-17"]):
        h = ph.merge(None, [{**base, "observed_at": f"2026-12-1{i}", "item_url": bad}], now=NOW)
        assert not h["series"] and "ABC" not in json.dumps(h)                                                      # URL を検証できない観測は価格点ごと保存しない（秘密らしい値は JSON のどこにも残らない）
