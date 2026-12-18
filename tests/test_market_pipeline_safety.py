# -*- coding: utf-8 -*-
"""利益商品の誤判定の防止（独立監査の P0）。1 項目ずつ、実行可能に昇格してはいけないケースを確認する（合成データ）。"""
import ast
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.market import confidence as cf
from src.market import manual_entry as me
from src.market import market_pipeline as mp
from src.market import permissions as perm
from src.market import product_discovery as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_market_pipeline import COSTS_DEF, IDX, NOW, PERM, bb, jan, run, shop, sig  # noqa: E402

J, NAME = jan(4242), "テストカメラ セーフティ 256GB"
JST = timezone(timedelta(hours=9))


def one(B, R, perm_=None, S=None):
    out = run(S or [sig(NAME, J, 100000)], B, R, perm=perm_)
    return next(c for c in out["candidates"] if c.get("name") == NAME), out


def base_B(**k):
    return [bb(NAME, J, 140000, **k), bb(NAME, J, 138000, src="kaitori_shouten", **k)]


def test_基準のケースは実行可能になる():
    c, out = one(base_B(), [shop(NAME, J, 100000)])
    assert c["status"] == "実行可能S" and c["executable"] and c["confidence"]["confidence"] >= 0.80 and not c["confidence"]["gate_failures"]
    assert c["profit"]["estimated_profit"] == 38200 and c["profit"]["price_gap"] == 40000 and c["profit"]["fully_verified_profit"] is None


# 1. 転売仕入れ許可 ---------------------------------------------------------------------------------------------------------------
def test_転売仕入れがUNKNOWNなら調査候補で_実行可能にも通知にも入らない():
    c, out = one(base_B(), [shop(NAME, J, 100000, src="unknownshop")])
    assert c["status"] == "調査候補" and not c["executable"] and c["resale_status"] == perm.UNKNOWN
    assert all(n["candidate_id"] != c["candidate_id"] for n in out["notification_candidates"])


def test_転売仕入れ_観測やCSVがOKと言っても根拠にならない_NGの経路は上書きできない():
    for kw in (dict(resale_ok=True), dict(resale_ok=True, resale_evidence_url="https://x.example/t", human_confirmed=True)):
        c, _ = one(base_B(), [shop(NAME, J, 100000, src="unknownshop", **kw)])
        assert c["status"] == "調査候補" and c["resale_status"] == perm.UNKNOWN and not c["executable"]
    c3, _ = one(base_B(), [shop(NAME, J, 100000, src="ngshop", resale_ok=True, resale_evidence_url="https://x.example/t", human_confirmed=True)],
                perm_=PERM(registry={"ngshop.example": "NG"}))
    assert not c3["executable"] and c3["resale_status"] == perm.NG


def test_台帳のOKは_根拠URL_確認日_有効期限_対象範囲_親ドメインを検証する():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    ok = {"status": "OK", "evidence_url": "https://b.example/terms", "checked_on": "2026-12-01"}
    reg = {"a.example": {"status": "OK"},                                                              # 根拠なし
           "b.example": ok,
           "c.example": {**ok, "evidence_url": "https://other.example/terms"},                          # 別ドメインの根拠
           "d.example": {**ok, "evidence_url": "https://d.example/t", "checked_on": "2027-01-01"},      # 未来の確認日
           "e.example": {**ok, "evidence_url": "https://e.example/t", "checked_on": "not-a-date"},     # 不正な確認日
           "f.example": {**ok, "evidence_url": "https://f.example/t", "expires_on": "2026-12-01"},     # 期限切れ
           "g.example": {**ok, "evidence_url": "https://g.example/t", "scope_categories": ["camera"]},  # 対象範囲
           "h.example": {"status": "UNKNOWN"}, "store.canon.jp": {"status": "OK", "evidence_url": "https://store.canon.jp/t", "checked_on": "2026-12-01"},
           "parent.example": {"status": "NG"}, "child.parent.example": {**ok, "evidence_url": "https://child.parent.example/t"}}
    r = lambda u, cat=None: perm.resale_for_url(u, reg, now, cat)  # noqa: E731
    assert r("https://a.example/x") == perm.UNKNOWN and r("https://b.example/x") == perm.OK and r("https://www.b.example/x") == perm.OK
    assert r("https://c.example/x") == perm.UNKNOWN and r("https://d.example/x") == perm.UNKNOWN and r("https://e.example/x") == perm.UNKNOWN
    assert r("https://f.example/x") == perm.UNKNOWN and r("https://g.example/x", "camera") == perm.OK and r("https://g.example/x", "game") == perm.UNKNOWN
    assert r("https://g.example/x") == perm.UNKNOWN and r("https://h.example/x") == perm.UNKNOWN and r("https://unregistered.example/x") == perm.UNKNOWN
    assert r("https://store.canon.jp/x") == perm.NG                                                    # 組み込みの NG は台帳で解除できない
    assert r("https://child.parent.example/x") == perm.NG                                              # 親が NG なら、子の登録だけでは解除できない
    # Permissions.resale も同じ判定（共通化）。reverse_history.resale_status も同じ
    from src.market import reverse_history as rh
    P = perm.Permissions(allowed=lambda s: True, storable=lambda s: True, registry=reg, now=now)
    for u in ("https://a.example/x", "https://b.example/x", "https://c.example/x", "https://child.parent.example/x", "https://store.canon.jp/x"):
        assert P.resale({"url": u}) == r(u) == rh.resale_status(u, reg, now)


def test_台帳のOKは根拠と確認日が無ければUNKNOWNに落ち_NGは設定で外せない(tmp_path):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "resale_sourcing.yaml").write_text(
        "routes:\n  - {domain: a.example, status: OK}\n  - {domain: b.example, status: OK, evidence_url: https://b.example/t, checked_on: '2026-12-01'}\n"
        "  - {domain: store.canon.jp, status: OK, evidence_url: https://store.canon.jp/t, checked_on: '2026-12-01'}\n", encoding="utf-8")
    reg = perm.load_registry(tmp_path)
    assert perm.resale_for_url("https://a.example/", reg, now) == perm.UNKNOWN and perm.resale_for_url("https://b.example/", reg, now) == perm.OK
    assert perm.resale_for_url("https://store.canon.jp/", reg, now) == perm.NG


# 2. 許可の既定値 -----------------------------------------------------------------------------------------------------------------
def test_許可を明示しないと動かない_既定値で許可しない():
    with pytest.raises(TypeError):
        mp.run([sig(NAME, J, 100000)], idx=IDX, buyback_obs=[], retail_obs=[], cost_defaults=COSTS_DEF, now=NOW)
    with pytest.raises(TypeError):
        mp.run([], idx=IDX, buyback_obs=[], retail_obs=[], cost_defaults=COSTS_DEF, now=NOW, permissions=lambda s: True)
    with pytest.raises(TypeError):
        pd.discover([], IDX, {}, NOW)
    out = run([sig(NAME, J, 100000)], base_B(), [shop(NAME, J, 100000)], perm=perm.Permissions.deny_all())
    assert out["candidates"] == [] and out["dropped"]["not_allowed"] >= 1


def test_合成の許可設定はテストの外では作れない(monkeypatch):
    from src.market import synthetic_permissions as sp
    monkeypatch.delitem(sys.modules, "pytest")
    with pytest.raises(RuntimeError):
        sp.synthetic()


def test_本番の入口はテスト用の許可設定を使わない():
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for p in list((root / "scripts").glob("*.py")) + list((root / "src").rglob("*.py")):
        if p.name == "synthetic_permissions.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if (isinstance(n, ast.ImportFrom) and (n.module or "").endswith("synthetic_permissions")) or \
               (isinstance(n, ast.ImportFrom) and n.module == "src.market" and any(a.name == "synthetic_permissions" for a in n.names)) or \
               (isinstance(n, ast.Import) and any(a.name.endswith("synthetic_permissions") for a in n.names)):
                offenders.append(str(p.relative_to(root)))
    assert not offenders, offenders


def test_許可判定の既定の_lambda_Trueが本番コードに残っていない():
    root = Path(__file__).resolve().parent.parent
    for rel in ("src/market/market_pipeline.py", "src/market/product_candidates.py", "src/market/product_discovery.py", "scripts/discover_market.py"):
        src = (root / rel).read_text(encoding="utf-8")
        assert "lambda s: True" not in src and "lambda sid: True" not in src and "lambda url: False" not in src, rel


# 3. 根拠の補完禁止 ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ev", [None, "UNKNOWN", "reference", "garbage", ""])
def test_根拠が欠落_不正_UNKNOWNなら実行可能な買取価格に使わない(ev):
    B = [{**bb(NAME, J, 140000), "evidence": ev}, {**bb(NAME, J, 138000, src="kaitori_shouten"), "evidence": ev}]
    if ev is None:
        for b in B:
            b.pop("evidence")
    c, _ = one(B, [shop(NAME, J, 100000)])
    assert not c["executable"] and c["best_buyback_evidence"] == "weak"


def test_商品詳細URLの形が合わない根拠は使わない():
    B = [{**bb(NAME, J, 140000), "url": "https://kaitori-rudeya.com/other/page"}]
    c, _ = one(B, [shop(NAME, J, 100000)])
    assert not c["executable"]


# 4. 信頼度 ------------------------------------------------------------------------------------------------------------------------
def test_信頼度は証拠から計算し_内訳と根拠を出す():
    c, _ = one(base_B(), [shop(NAME, J, 100000)])
    bd = c["confidence"]["breakdown"]
    assert set(bd) == set(cf.WEIGHTS) and all("basis" in v and "weight" in v for v in bd.values())
    assert abs(sum(v["earned"] for v in bd.values()) - c["confidence"]["score"]) < 1e-3
    c1, _ = one([bb(NAME, J, 140000)], [shop(NAME, J, 100000)])                       # 独立した買取先が 1 社 → 点数が下がる
    assert c1["confidence"]["score"] < c["confidence"]["score"] and c1["status"] == "実行可能A"


def test_必須条件の欠落は高い点数で相殺できない():
    for kw, gate in ((dict(shipping_yen=None), "shipping_confirmed"), (dict(stock_state="OUT_OF_STOCK"), None)):
        c, _ = one(base_B(), [shop(NAME, J, 100000, **kw)])
        assert not c["executable"]
        if gate:
            assert gate in (c["confidence"]["gate_failures"] if c["confidence"] else []) or "送料" in " ".join(c["reasons"])
    f = {k: True for k in ("jan_match", "model_match", "identity_ok", "capacity_ok", "color_ok", "region_ok", "condition_new_ok", "buyback_evidence_ok", "buyback_fresh_ok",
                           "stock_ok", "price_confirmed", "resale_ok", "shipping_confirmed", "costs_numeric", "permitted", "purchase_conditions_ok", "buyback_conditions_ok",
                           "retail_item_url_ok")}
    f.update(buyback_age_h=0.0, stock_age_h=0.0, independent_sources=3, costs_status="all_verified")
    full = cf.compute(f)
    assert full["score"] == 1.0 and cf.tier(50000, full) == "S"
    f2 = {**f, "resale_ok": False}                                                     # 1 項目の欠落だけで、点数が 0.95 以上でも区分なし
    c2 = cf.compute(f2)
    assert c2["score"] >= 0.95 and c2["confidence"] <= 0.5 and cf.tier(50000, c2) == "none" and c2["gate_failures"] == ["resale_ok"]


def test_S_A_の基準():
    conf = lambda s, gates=(): {"confidence": s, "gate_failures": list(gates)}  # noqa: E731
    assert cf.tier(30000, conf(0.80)) == "S" and cf.tier(30000, conf(0.79)) == "A" and cf.tier(29999, conf(0.9)) == "A"
    assert cf.tier(10000, conf(0.70)) == "A" and cf.tier(10000, conf(0.69)) == "B" and cf.tier(4999, conf(0.99)) == "below"


# 5. 独立した買取先 ---------------------------------------------------------------------------------------------------------------
def test_運営会社が不明な店舗は独立した1社に数えない():
    B = [bb(NAME, J, 140000, src="unknown_store_1"), bb(NAME, J, 139000, src="unknown_store_2")]
    c, _ = one(B, [shop(NAME, J, 100000)])
    assert c["independent_buyback_operators"] == 0 and not c["executable"]


def test_同じ運営会社は1社_根拠の弱い最高価格と別店舗の強い価格を組み合わせない():
    B = [bb(NAME, J, 160000, evidence="reference"), bb(NAME, J, 120000)]                # 最高値は根拠が弱い。強い価格は 12 万円
    c, _ = one(B, [shop(NAME, J, 100000)])
    assert c["best_buyback"] == 120000 and c["best_buyback_evidence"] == "strong" and c["independent_buyback_operators"] == 1
    assert c["profit"]["estimated_profit"] == 18200                                    # 採用した価格そのもの（強い価格）で計算
    B2 = [bb(NAME, J, 140000), bb(NAME, J, 139000, operator="別の会社")]
    c2, _ = one(B2, [shop(NAME, J, 100000)])
    assert c2["independent_buyback_operators"] == 1                                    # 運営会社の自由入力を信用しない（マスターと食い違う行は使わない）


# 6. 商品照合 ---------------------------------------------------------------------------------------------------------------------
def test_色違い_型番違い_JAN違いの買取を混ぜない():
    c, _ = one([bb(NAME, J, 140000, color="black"), bb(NAME, J, 138000, src="kaitori_shouten", color="black")], [shop(NAME, J, 100000, color="silver")])
    assert not c["executable"]                                                          # 買取は黒、購入できるのは銀
    c2, _ = one([bb(NAME, J, 140000, color="black", color_scope="any"), bb(NAME, J, 138000, src="kaitori_shouten", color="black", color_scope="any")],
                [shop(NAME, J, 100000, color="silver")])
    assert c2["executable"]                                                             # 色を問わないと買取側が明記
    c3, _ = one([bb(NAME, jan(5555), 140000), bb(NAME, jan(5555), 138000, src="kaitori_shouten")], [shop(NAME, J, 100000)])
    assert c3["best_buyback"] is None and not c3["executable"]                          # JAN 違い
    c4, _ = one([bb(NAME, J, 140000, model_number="X-2"), bb(NAME, J, 138000, src="kaitori_shouten", model_number="X-2")],
                [shop(NAME, J, 100000, model_number="X-1")])
    assert not c4["executable"]                                                         # 型番違い（購入側と買取側が食い違う）


def test_機種名だけの一致では実行可能にしない():
    S = [sig("テスト名前だけ機 256GB", "", 100000, src="maker", mpn="MPN-NAME-ONLY")]
    B = [{**bb("テスト名前だけ機 256GB", "", 140000), "jan": ""}, {**bb("テスト名前だけ機 256GB", "", 138000, src="kaitori_shouten"), "jan": ""}]
    R = [{**shop("テスト名前だけ機 256GB", "", 100000), "jan": ""}]
    out = run(S, B, R)
    assert not any(c["executable"] for c in out["candidates"])


# 7. 手動CSV ----------------------------------------------------------------------------------------------------------------------
def csv_row(**kw):
    d = {c: "" for c in me.COLUMNS}
    d.update(kw)
    return ",".join('"' + d[c] + '"' for c in me.COLUMNS)


def manual_obs(**over):
    at = (NOW - timedelta(hours=1)).isoformat()
    r = dict(product_name=NAME, jan=J, purchase_price="100000", retail_store="shop1", purchase_url="https://shop1.example/p", stock_state="在庫あり", item_condition="新品未開封",
             buyback_price="140000", buyback_store="src_kaitori_rudeya", buyback_url="https://kaitori-rudeya.com/product/item/777", checked_at=at,
             region="domestic", shipping_yen="0", shipping_evidence_url="https://shop1.example/shipping")
    r.update(over)
    parsed = me.parse(me.COLUMNS and ",".join(me.COLUMNS) + "\n" + csv_row(**r) + "\n", NOW)
    assert parsed["rows"], parsed["rejected"]
    return me.to_observations(parsed["rows"], NOW)


def test_手動入力_確認者の記入だけでは確認済みにならず_実行可能に昇格しない():
    o = manual_obs(confirmed_by="担当者1")                                                # confirmed_by のみ。個別の確認が無い
    assert o["buyback"][0]["human_confirmed"] is True and not all(o["buyback"][0]["manual_confirmations"].values())
    out = run([sig(NAME, J, 100000)], o["buyback"], o["retail"])
    assert not any(c["executable"] for c in out["candidates"])
    o0 = manual_obs()                                                                   # 確認者なし → human_confirmed False
    assert o0["buyback"][0]["human_confirmed"] is False
    out0 = run([sig(NAME, J, 100000)], o0["buyback"], o0["retail"])
    assert not any(c["executable"] for c in out0["candidates"])


def test_手動入力_すべて個別に確認済みなら実行可能の対象になる():
    full = dict(confirmed_by="担当者1", conditions_confirmed="yes", item_condition_confirmed="yes")
    o = manual_obs(**full)
    assert all(o["buyback"][0]["manual_confirmations"].values())
    out = run([sig(NAME, J, 100000)], o["buyback"], o["retail"])
    c = next(x for x in out["candidates"] if x.get("name") == NAME)
    assert c["executable"] is True and c["independent_buyback_operators"] == 1
    # 1 項目でも欠けたら昇格しない
    for k in ("conditions_confirmed", "item_condition_confirmed"):
        o2 = manual_obs(**{**full, k: ""})
        out2 = run([sig(NAME, J, 100000)], o2["buyback"], o2["retail"])
        assert not any(x["executable"] for x in out2["candidates"]), k


# 8. 送料不明 ---------------------------------------------------------------------------------------------------------------------
def test_送料不明は参考利益だけ_確定利益や実行可能にしない():
    for kw in (dict(shipping_yen=None), dict(shipping_basis="unknown"), dict(shipping_basis="assumed_zero_unverified")):
        c, out = one(base_B(), [shop(NAME, J, 100000, **kw)])
        assert not c["executable"] and c["profit"]["estimated_profit"] is None and c["profit"]["fully_verified_profit"] is None
        assert c["profit"]["reference_profit"] is not None and "仮定" in c["profit"]["reference_assumption"]
        assert all(n["kind"] != "executable" for n in out["notification_candidates"])
