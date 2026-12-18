# -*- coding: utf-8 -*-
"""公開の関門: 価格・在庫・商品識別・URL・集計の許可を独立に判定する。1 店の許可が他店や取得元不明の価格に波及しない。
生成処理とは独立した検査（出力ファイルの全文を、値の表記ゆれ込みで走査する）で混入を確認する。"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.market import public_gate as g

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
AP, BP, UP, PROFIT, AGG, RATE = 111111, 222222, 333333, 55555, 777777, 0.4321
ALIASES = {"A店": "src_a", "B店": "src_b", "src_a": "src_a", "src_b": "src_b"}


def entry(sid, **kw):
    e = {"source_id": sid, "official_domains": [f"{sid[4:]}.example"], "fetch_allowed": True, "internal_use_allowed": True, "storage_allowed": True,
         "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [], "evidence_urls": [f"https://{sid[4:]}.example/terms"],
         "verified_at": "2026-12-01T00:00:00+09:00", "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


def ledger(*entries):
    return {"schema": "publication_ledger/1", "sources": list(entries)}


HTML = f"""<html><head><title>速報</title><meta name="description" content="最高 {UP:,}円"></head><body>
<table><tr><td>A店</td><td>{AP:,}円</td></tr><tr><td>B店</td><td>{BP:,}円</td></tr></table>
<p class="max">最高値 {UP:,}円 / 利益 {PROFIT:,}円</p><div data-price="{UP}" title="{UP:,}円">表示</div>
<script type="application/json" id="s">{{"rows":[{{"shop":"A店","price":{AP}}},{{"shop":"B店","price":{BP}}}],"best_buyback":{UP},"profit":{PROFIT}}}</script>
<script>window.S={{best:{UP},profit:{PROFIT}}};</script></body></html>"""

JSON_DOC = {"rows": [{"shop": "A店", "product_name": "商品X", "price": AP, "stock_state": "IN_STOCK", "net_profit": AP - 100000},
                     {"shop": "B店", "product_name": "商品X", "price": BP, "stock_state": "OUT_OF_STOCK", "net_profit": BP - 100000}],
            "unknown": {"name": "商品X", "best_buyback": UP, "profit": PROFIT, "profit_rate": RATE, "median": UP + 1, "max": UP + 2, "price_text": f"¥{UP:,}"},
            "agg_traced": {"aggregate_kind": "max", "sources": ["A店", "B店"], "aggregate_fields": ["best_buyback"], "best_buyback": AGG},
            "agg_untraced": {"aggregate_kind": "max", "best_buyback": AGG + 1},
            "ranking": [{"rank": 1, "name": "商品X", "profit": PROFIT + 1}], "history": [{"date": "2026-12-01", "best_buyback": UP + 3}]}


def build(tmp_path, led):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "exports").mkdir()
    (repo / "docs" / "index.html").write_text(HTML, encoding="utf-8")
    (repo / "docs" / "chart.svg").write_text(f'<svg><text>{UP:,}円</text></svg>', encoding="utf-8")
    (repo / "docs" / "app.js").write_text(f"var best={UP};", encoding="utf-8")
    (repo / "docs" / "list.md").write_text(f"- A店 {AP:,}円\n- B店 {BP:,}円\n- 最高値 {UP:,}円\n", encoding="utf-8")
    (repo / "exports" / "data.json").write_text(json.dumps(JSON_DOC, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out"
    pol = g.Policy(led, NOW, ALIASES, {})
    g.build_public(repo, out, pol, dirs=("docs", "exports"))
    return repo, out, pol


def forms(n):
    return {str(n), f"{n:,}"}


def all_text(out):
    return {str(f.relative_to(out)): f.read_text(encoding="utf-8") for f in out.rglob("*") if f.is_file()}


def present(out, n):
    return [name for name, t in all_text(out).items() if any(x in t for x in forms(n))]


def assert_absent(out, *nums):
    for n in nums:
        assert present(out, n) == [], (n, present(out, n))


UNATTRIBUTED = (UP, PROFIT, UP + 1, UP + 2, UP + 3, PROFIT + 1, AGG + 1)


def test_1_全取得元が未承認なら_どの価格も出ない(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a"), entry("src_b")))
    assert_absent(out, AP, BP, AGG, *UNATTRIBUTED)
    assert "0.4321" not in "".join(all_text(out).values())
    assert g.verify_output(out, repo, pol) == []


def test_2_A店だけ価格公開_B店_取得元不明_集計は出ない(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True), entry("src_b")))
    assert present(out, AP) != []                                                                  # A店の価格は出る
    assert_absent(out, BP, AGG, *UNATTRIBUTED)                                                     # 他店・取得元不明・集計は波及しない
    assert g.verify_output(out, repo, pol) == []


def test_3_A店だけ在庫公開_価格はどこにも出ない(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", stock_publish_allowed=True), entry("src_b")))
    assert_absent(out, AP, BP, AGG, *UNATTRIBUTED)
    rows = json.loads((out / "exports" / "data.json").read_text(encoding="utf-8"))["rows"]
    assert [r["shop"] for r in rows] == ["A店"] and rows[0]["stock_state"] == "IN_STOCK" and "price" not in rows[0] and "net_profit" not in rows[0]
    assert g.verify_output(out, repo, pol) == []


def test_4_A店価格公開_B店公開禁止(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True), entry("src_b", approval_status="rejected")))
    assert present(out, AP) != [] and "B店" not in json.dumps(json.loads((out / "exports" / "data.json").read_text(encoding="utf-8"))["rows"], ensure_ascii=False)
    assert_absent(out, BP, AGG, *UNATTRIBUTED)


def test_5_A店価格公開_B店在庫公開_価格だけの許可は在庫を出さず_在庫だけの許可は価格を出さない(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True), entry("src_b", stock_publish_allowed=True)))
    rows = {r["shop"]: r for r in json.loads((out / "exports" / "data.json").read_text(encoding="utf-8"))["rows"]}
    assert rows["A店"]["price"] == AP and "stock_state" not in rows["A店"]                        # 価格だけの許可は在庫を出さない
    assert "price" not in rows["B店"] and rows["B店"]["stock_state"] == "OUT_OF_STOCK"             # 在庫だけの許可は価格を出さない
    assert_absent(out, BP, AGG, *UNATTRIBUTED)
    assert g.verify_output(out, repo, pol) == []


def test_6_7_取得元が特定できない価格_利益額_利益率_最高値_中央値は出ない_承認があっても(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True, aggregate_publish_allowed=True, aggregate_kinds=["max"]),
                                            entry("src_b", price_republish_allowed=True, aggregate_publish_allowed=True, aggregate_kinds=["max"])))
    assert_absent(out, *UNATTRIBUTED)
    assert "0.4321" not in "".join(all_text(out).values())
    d = json.loads((out / "exports" / "data.json").read_text(encoding="utf-8"))
    assert "best_buyback" not in d.get("agg_untraced", {}) and "best_buyback" not in d.get("unknown", {})   # 根拠を追跡できない集計は出さない


def test_集計は_構成元がすべて集計の公開を許可しているときだけ_構成元を持って出る(tmp_path):
    both = ledger(entry("src_a", aggregate_publish_allowed=True, aggregate_kinds=["max"]), entry("src_b", aggregate_publish_allowed=True, aggregate_kinds=["max"]))
    repo, out, pol = build(tmp_path / "x", both)
    d = json.loads((out / "exports" / "data.json").read_text(encoding="utf-8"))
    assert d["agg_traced"]["best_buyback"] == AGG and d["agg_traced"]["sources"] == ["A店", "B店"]
    assert_absent(out, AP, BP, *UNATTRIBUTED)
    one = ledger(entry("src_a", aggregate_publish_allowed=True, aggregate_kinds=["max"]), entry("src_b"))                  # B 店は集計の許可なし
    repo, out, pol = build(tmp_path / "y", one)
    assert_absent(out, AGG)
    wrong_kind = ledger(entry("src_a", aggregate_publish_allowed=True, aggregate_kinds=["median"]), entry("src_b", aggregate_publish_allowed=True, aggregate_kinds=["median"]))
    repo, out, pol = build(tmp_path / "z", wrong_kind)
    assert_absent(out, AGG)


@pytest.mark.parametrize("kw", [{"expires_at": "2026-12-01T00:00:00+09:00"}, {"storage_allowed": False}, {"approval_status": "rejected"}])
def test_8_9_公開期限切れ_保存許可失効_承認取消_は再判定で非公開(tmp_path, kw):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True, stock_publish_allowed=True, **kw), entry("src_b")))
    assert_absent(out, AP, BP, AGG, *UNATTRIBUTED)
    assert g.verify_output(out, repo, pol) == []


@pytest.mark.parametrize("led", [None, {}, {"schema": "broken"}, {"schema": "publication_ledger/1", "sources": "x"}])
def test_10_台帳の破損_削除_は全部非公開(tmp_path, led):
    repo, out, pol = build(tmp_path, led)
    assert_absent(out, AP, BP, AGG, *UNATTRIBUTED)


def test_元ファイルを壊さない(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True)))
    assert f"{BP:,}円" in (repo / "docs" / "index.html").read_text(encoding="utf-8") and json.loads((repo / "exports" / "data.json").read_text(encoding="utf-8")) == JSON_DOC


def test_検査は生成とは別の経路_出力に価格を戻すと検出する(tmp_path):
    repo, out, pol = build(tmp_path, ledger(entry("src_a", price_republish_allowed=True)))
    (out / "docs" / "leak.html").write_text(f"<p>最高値 {UP:,}円</p>", encoding="utf-8")
    assert any(p[0].endswith("leak.html") for p in g.verify_output(out, repo, pol))


def test_価格の配列は取得元不明なら外し_件数だけの要約は残す_検査は要約を価格と誤認しない():
    from src.market import public_gate as g
    from src.market import strict_sanitize as ss
    pol = g.Policy(None, NOW if "NOW" in globals() else __import__("datetime").datetime(2026, 12, 18, 12, 0).astimezone(), {}, {})
    obj = {"product_price_stats": {"gr4": {"prices": [130000, 128000], "count": 2}}, "buyback": {"observations": 145, "fresh": 55},
           "category_summary": {"buyback": {"with_price": 125}}}
    new = g.redact_json(obj, pol, {})
    assert "prices" not in new["product_price_stats"]["gr4"] and new["buyback"] == {"observations": 145, "fresh": 55}
    assert ss.leaks_in_json(new) == []
    assert ss.leaks_in_json({"prices": [130000]}) != [] and ss.leaks_in_json({"buyback_price": 130000}) != []     # 本物の価格は検査が見つける
