# -*- coding: utf-8 -*-
"""逆引き → 優先順位 → 軽量確認 → 非公開の通知候補の連携（合成データ。ネットワークなし）。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import internal_monitor as im  # noqa: E402
from tests.test_purchase_pipeline import JAN, ledger, page  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)


def make_root(tmp_path):
    """合成データの作業ルート: 商品2つ（利益見込みと赤字）、買取の履歴、公式の履歴。"""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "products.yaml").write_text(
        "products:\n  - {id: hot, genre: camera, name: 利益商品, retail_price: 100000, jan_code: '4900000000000', model_number: X-1}\n  - {id: red, genre: camera, name: 赤字商品, retail_price: 100000, jan_code: '4900000000001', model_number: X-2}\n", encoding="utf-8")
    d = tmp_path / "exports" / "price_history"
    d.mkdir(parents=True)
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    S = {}
    for pid, bb in (("hot", 130000), ("red", 90000)):
        S[f"{pid}|buyback|買取A"] = {"product_id": pid, "kind": "buyback", "source": "買取A", "points": [{"at": a, "price": bb} for a in days]}
        S[f"{pid}|retail|公式"] = {"product_id": pid, "kind": "retail", "source": "公式", "points": [{"at": a, "price": 100000} for a in days]}
    (d / "latest.json").write_text(json.dumps({"schema_version": 1, "series": S}), encoding="utf-8")
    n = tmp_path / "exports" / "normalized_price_observations"
    n.mkdir(parents=True)
    obs = [{"product_id": pid, "canonical_price_type": "BUYBACK_CASH", "is_fresh": True, "condition": "new_unopened", "is_exact_product_match": True,
            "source_name": "買取A", "source_id": "src_kaitori_a", "observed_at": NOW.isoformat(), "price": bb, "region": "domestic", "item_url": "https://kaitori.example/item/" + pid} for pid, bb in (("hot", 130000), ("red", 90000))]
    (n / "latest.json").write_text(json.dumps({"observations": obs}), encoding="utf-8")
    (tmp_path / "config" / "resale_sourcing.yaml").write_text(
        "routes:\n  - {domain: s1.example, status: OK, evidence_url: 'https://s1.example/terms', checked_on: '2026-12-01'}\n", encoding="utf-8")
    return tmp_path


def sell_of(pid="hot", price=130000, store="買取A"):
    """購入側の集計が使った売値（観測キーつき）。観測は make_root と同じ内容。"""
    from src.market import observation_id as oid
    o = {"product_id": pid, "canonical_price_type": "BUYBACK_CASH", "condition": "new_unopened", "source_name": store, "source_id": "src_kaitori_a",
         "observed_at": NOW.isoformat(), "price": price, "item_url": "https://kaitori.example/item/" + pid}
    return {"store": store, "price": price, "obs_key": oid.observation_key(o)}


def _ledger2():
    """小売の取得元 s1 と、買取の取得元（観測の source_id）の両方を許可した台帳。"""
    l1 = ledger("s1")
    l2 = ledger("src_kaitori_a")
    return {**l1, "sources": l1["sources"] + l2["sources"]}


def test_連携_計画だけ_利益商品は利益候補_赤字は休止_取得しない(tmp_path):
    root = make_root(tmp_path)
    out = im.run(NOW, acquisition_rows=[], plan_only=True, root=root, ledger=_ledger2())
    cls = {p["product_id"]: p["class"] for p in out["plan"]}
    assert cls == {"hot": "profit_candidate", "red": "paused"}
    assert out["probe"] is None and out["notify"] is False and out["delivered"] is False
    assert out["executable"] == []                                   # 購入可能でないので、実行可能にはならない


def test_連携_購入可能なら実行可能になり_通知候補は配信しない_台帳が空なら取得しない(tmp_path):
    root = make_root(tmp_path)
    acq = [{"product_id": "hot", "buy_now": True, "sell": sell_of(),
            "buy": {"price": 100000, "source_url": "https://s1.example/hot", "channel": "s1", "last_checked_at": NOW.isoformat(), "price_observed_at": NOW.isoformat(), "condition": "new_unopened"}, "class": "C",
            "cost_status": "estimate_included", "net_profit": 130000 - 100000 - 1800, "diagnostics": {"availability": ""}}]
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
           "entries": [{"product_id": p, "store_id": "s1", "url": f"https://s1.example/{p}", "expected_model_number": "Z8", "expected_jan": JAN} for p in ("hot", "red")]}
    calls = []
    out = im.run(NOW, acquisition_rows=acq, fetch=lambda u: calls.append(u) or (page(), ""), catalog=cat, ledger=_ledger2(), root=root, clock=lambda: NOW)
    assert [e["product_id"] for e in out["executable"]] == ["hot"] and out["executable"][0]["net_estimated"] == 130000 - 100000 - 1800
    assert [c["kind"] for c in out["notification_candidates"]] == ["executable"] and all(c["notify"] is False for c in out["notification_candidates"])
    assert [u.rsplit("/", 1)[1] for u in calls] == ["hot"]           # 赤字（休止）の商品は取りに行かない
    calls.clear()
    out2 = im.run(NOW, acquisition_rows=acq, fetch=lambda u: calls.append(u) or (page(), ""), catalog=cat, ledger={"schema": "publication_ledger/1", "sources": []}, root=root)
    assert calls == []                                               # 台帳に取得元が無ければ、何も取得しない


def test_連携_市場から発見した監視候補は通知候補になるが配信せず_マスターに入れない(tmp_path):
    root = make_root(tmp_path)
    mc = {"candidates": [{"name": "新商品A", "status": "監視候補", "status_reason": "x", "best_buyback": 140000, "net_estimated": 13400, "independent_sources": 1},
                         {"name": "新商品B", "status": "参考", "status_reason": "y", "best_buyback": None, "net_estimated": None, "independent_sources": 0}]}
    out = im.run(NOW, acquisition_rows=[], plan_only=True, root=root, ledger=None, market_candidates=mc)
    assert [c["name"] for c in out["market_candidates"]] == ["新商品A", "新商品B"]
    assert [c["kind"] for c in out["notification_candidates"]] == ["new_candidate"] and out["notification_candidates"][0]["notify"] is False
    assert {p["product_id"] for p in out["plan"]} == {"hot", "red"}              # 取得計画（監視対象）は増えない


def test_連携_取得を伴う実行でも発見の通知候補が消えない(tmp_path):
    root = make_root(tmp_path)
    mc = {"candidates": [{"name": "新商品A", "status": "監視候補", "status_reason": "x", "best_buyback": 1, "net_estimated": 6000, "independent_sources": 1}]}
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}}, "entries": []}
    out = im.run(NOW, acquisition_rows=[], fetch=lambda u: (None, "x"), catalog=cat, ledger=ledger("s1"), root=root, market_candidates=mc)
    assert [c["kind"] for c in out["notification_candidates"]] == ["new_candidate"]


def test_保存許可の無い取得元の価格を使った実行可能は_保存する出力から価格を外す(tmp_path):
    l = _ledger2()
    l["sources"][-1]["storage_allowed"] = False                      # 買取の取得元は内部利用だけ許可
    root = make_root(tmp_path)
    acq = [{"product_id": "hot", "buy_now": True, "sell": sell_of(), "buy": {"price": 100000, "source_url": "https://s1.example/hot", "channel": "s1",
            "last_checked_at": NOW.isoformat(), "price_observed_at": NOW.isoformat(), "condition": "new_unopened"}, "class": "C", "cost_status": "estimate_included", "net_profit": 28200, "diagnostics": {"availability": ""}}]
    out = im.run(NOW, acquisition_rows=acq, plan_only=True, root=root, ledger=l)
    assert [e["product_id"] for e in out["executable"]] == ["hot"]                # 内部の判定には使える
    saved = json.dumps(im.persistable(out), ensure_ascii=False)
    assert "130000" not in saved and "28200" not in saved and "保存許可なし" in saved
