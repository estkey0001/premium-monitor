# -*- coding: utf-8 -*-
"""市場からの発見（合成データ。ネットワークなし）。マスターに無い商品を候補として別管理し、マスターには入れない。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import discover_products as dp  # noqa: E402
from src.collectors import buyback_rudeya_items as br  # noqa: E402
from src.market import product_discovery as pd  # noqa: E402
from tests.test_buyback_rudeya_items import _ledger, anchor, page  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
PRODUCTS = [{"id": "p1", "name": "iPhone 17 Pro 256GB SIMフリー", "model_number": ""}, {"id": "p2", "name": "iPhone Air 256GB SIMフリー"}]
CAND = {"candidates": [
    {"name": "iPhone 17e 256GB SIMフリー", "price_tax_included": 124800, "url": "https://www.apple.com/jp/x", "verified_on": "2026-12-16"},
    {"name": "iPhone 18 Pro 256GB SIMフリー", "price_tax_included": 219800, "url": "https://www.apple.com/jp/y", "verified_on": "2026-12-16"},
    {"name": "確認日なし 256GB", "price_tax_included": 1000, "url": "https://x"}]}
HTML = page(anchor(1, "iPhone 17 Pro 256GB シルバー MG854J/A 未開封 SIMフリー", "178,000円"),        # 既知（マスター）
            anchor(2, "iPhone Air 256GB ライトゴールド MG294J/A 未開封 SIMフリー", "135,500円"),    # 既知
            anchor(3, "iPhone 17e 256GB ブラック MHRN4J/A 未開封 SIMフリー", "140,000円"),           # 未登録・利益見込み
            anchor(4, "iPhone 17e 256GB ホワイト MHRP4J/A 未開封 SIMフリー", "138,000円"),           # 同じ商品の別の色（低い方を採る）
            anchor(5, "iPhone 18 Pro 256GB ブラック MJR54J/A 未開封 SIMフリー", "200,000円"),        # 未登録・赤字
            anchor(6, "iPhone 17 Pro 512GB シルバー MG8Q4J/A 未開封 SIMフリー", "190,000円"))        # 未登録（マスターは256GBだけ。容量違いは別商品）


def make_root(tmp_path):
    import yaml
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "products.yaml").write_text(yaml.safe_dump({"products": PRODUCTS}, allow_unicode=True), encoding="utf-8")
    (tmp_path / "config" / "product_master_candidates.yaml").write_text(yaml.safe_dump(CAND, allow_unicode=True), encoding="utf-8")
    return tmp_path


def test_既知と未登録の判定_容量違いは別商品_名前の類似だけで同一にしない():
    idx = pd.master_index(PRODUCTS)
    assert pd.is_known({"name": "iPhone 17 Pro 256GB ブルー"}, idx)
    assert not pd.is_known({"name": "iPhone 17 Pro 512GB"}, idx)
    assert not pd.is_known({"name": "iPhone 17 Pro Max 256GB"}, idx)
    assert not pd.is_known({"name": "iPhone 17 Pro"}, idx)                 # 容量が無ければ推測しない（既知とは言わない）
    assert pd.line_key("iPhone 17 Pro") == ""


def test_発見_台帳が許可すれば未登録だけが候補になり_マスターには入らない(tmp_path):
    root = make_root(tmp_path)
    before = (root / "config" / "products.yaml").read_text(encoding="utf-8")
    res = dp.run(NOW, root=root, ledger=_ledger(), fetch=lambda u: (HTML, "") if "rudeya" in u else (None, "x"))
    by = {c["name"]: c for c in res["candidates"]}
    assert res["report"]["known_skipped"] == 2
    e = by["iPhone 17e 256GB"]
    assert e["best_buyback"] == 138000 and e["net_estimated"] == 138000 - 124800 - 1800 and e["status"] == "監視候補"   # 色違いは低い方（保守的）
    assert e["executable"] is False and e["purchasable_now"] is None and e["registered_in_master"] is False
    assert by["iPhone 18 Pro 256GB"]["status"] == "除外"
    assert by["iPhone 17 Pro 512GB"]["status"] == "参考" and by["iPhone 17 Pro 512GB"]["net_estimated"] is None      # 公式価格が未確認なら利益を計算しない
    assert (root / "config" / "products.yaml").read_text(encoding="utf-8") == before                                  # マスターは変わらない
    assert "確認日なし 256GB" not in by                                                                             # 確認日の無い公式価格は使わない


def test_台帳が許可しなければ取得せず_公式価格だけの候補は買取待ち(tmp_path):
    root = make_root(tmp_path)
    calls = []
    res = dp.run(NOW, root=root, ledger={"schema": "publication_ledger/1", "sources": []}, fetch=lambda u: calls.append(u) or (HTML, ""))
    assert calls == [] and res["report"]["sources"][br.SOURCE_ID] == "fetch_not_permitted"
    assert {c["name"] for c in res["candidates"]} == {"iPhone 17e 256GB SIMフリー", "iPhone 18 Pro 256GB SIMフリー"}
    assert all(c["status"] == "参考" and c["best_buyback"] is None for c in res["candidates"])


def test_保存の許可が無い取得元の価格は残さない(tmp_path):
    root = make_root(tmp_path)
    res = dp.run(NOW, root=root, ledger=_ledger(storage_allowed=False), fetch=lambda u: (HTML, ""))
    dumped = json.dumps(res, ensure_ascii=False)
    assert all(c["buybacks"] == {} and c["best_buyback"] is None and c["net_estimated"] is None for c in res["candidates"])   # 保存できない取得元の価格・派生値は残さない
    assert "138000" not in dumped and "140000" not in dumped and "200000" not in dumped and res["report"]["suppressed_rows"] >= 4


def test_候補は消さず_同じ価格なら観測時刻を進めず_first_seenを保つ(tmp_path):
    root = make_root(tmp_path)
    r1 = dp.run(NOW, root=root, ledger=_ledger(), fetch=lambda u: (HTML, ""))
    later = NOW + timedelta(hours=3)
    r2 = dp.run(later, root=root, ledger=_ledger(), fetch=lambda u: (HTML, ""), state={"candidates": r1})
    e1 = next(c for c in r1["candidates"] if c["name"] == "iPhone 17e 256GB")
    e2 = next(c for c in r2["candidates"] if c["name"] == "iPhone 17e 256GB")
    assert e2["first_seen_at"] == e1["first_seen_at"] and e2["last_seen_at"] != e1["last_seen_at"]
    assert e2["buybacks"][br.SOURCE_ID]["checked_at"] == e1["buybacks"][br.SOURCE_ID]["checked_at"]    # 価格が同じなら取得時刻を進めない
    r3 = dp.run(later, root=root, ledger={"schema": "publication_ledger/1", "sources": []}, fetch=lambda u: (HTML, ""), state={"candidates": r2})
    assert {c["key"] for c in r3["candidates"]} >= {c["key"] for c in r2["candidates"]}                 # 取得できなくなっても候補は消えない
    assert all(c["buybacks"] == {} and c["best_buyback"] is None and c["net_estimated"] is None for c in r3["candidates"])   # ただし、許可が失効した取得元の価格・派生値は残さない


def test_期限切れ_未来_価格なし_識別できない行は候補にしない():
    idx, refs = pd.master_index([]), {}
    mk = lambda **k: {"kind": "buyback_list", "source_id": "s", "name": "X 256GB MHRN4J/A", "price": 1000, "url": "https://s/x", "observed_at": NOW.isoformat(), **k}  # noqa: E731
    items = [mk(), mk(observed_at=(NOW - timedelta(hours=30)).isoformat()), mk(observed_at=(NOW + timedelta(hours=2)).isoformat()), mk(price=0), mk(name="名前だけ")]
    out = pd.discover(items, idx, refs, NOW, costs_total=1800, storable=lambda s: True, allowed=lambda s: True)
    assert len(out["candidates"]) == 1 and out["stale_skipped"] == 4


def test_発表の発見は価格なしの発表のみ_購入先や利益を推測しない():
    from src.discovery.engine import models as m
    lead = m.Lead(lead_id="ld1", url="https://blog.ja.playstation.com/2026/12/01/x/", host="blog.ja.playstation.com", found_by="rss",
                  first_seen_at=NOW.isoformat(), last_seen_on="2026-12-17", source_url="https://blog.ja.playstation.com/feed/", decision_reason="new_url")
    out = pd.discover(pd.from_leads([lead]), pd.master_index([]), {}, NOW, costs_total=1800, storable=lambda s: True, allowed=lambda s: True)
    assert out["candidates"] == [] and out["announcements"][0]["status"].startswith("発表のみ")
