# -*- coding: utf-8 -*-
"""公開集計: 集計に使った全取得元の識別と許可が必要。正常な 2 店だけを抜き出して許可判定しない（合成データ）。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.market import public_gate as g
from tests.test_public_gate_independent import entry, ledger

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
AGGV, INDIV = 777777, 654321                     # 集計値 / 同じ辞書の中にある無関係な個別価格
ALIASES = {"A店": "src_a", "B店": "src_b", "C店": "src_c", "A店(別名)": "src_a", "src_a": "src_a", "src_b": "src_b", "src_c": "src_c"}


def ok_entries(**c_over):
    kw = dict(aggregate_publish_allowed=True, aggregate_kinds=["max", "median"])
    es = [entry("src_a", **kw), entry("src_b", **kw)]
    if c_over is not None:
        es.append(entry("src_c", **{**kw, **c_over}))
    return es


def agg_rec(sources, kind="max", **extra):
    return {"aggregate_kind": kind, "sources": sources, "aggregate_fields": ["value"], "value": AGGV, **extra}


def publish(rec, entries, aliases=ALIASES):
    pol = g.Policy(ledger(*entries), NOW, aliases, {})
    out = g.redact_json({"summary": rec}, pol, {})
    return out["summary"] if "summary" in out else {}


def shown(rec_out):
    return rec_out.get("value") == AGGV


def test_承認AとB_のみ_公開できる():
    assert shown(publish(agg_rec(["A店", "B店"]), ok_entries()[:2]))


@pytest.mark.parametrize("third,label", [("不明の店", "不明C"), (None, "None"), ("", "空文字"), ({"x": 1}, "不正な辞書"), (123, "数値"), ({}, "空の辞書")])
def test_AとBが承認でも_構成元に識別できないものがあれば非公開(third, label):
    assert not shown(publish(agg_rec(["A店", "B店", third]), ok_entries()[:2])), label


def test_構成元の1つが_期限切れ_公開禁止_集計不許可_種類不許可_保存不可_なら非公開():
    for over in ({"expires_at": "2026-01-01T00:00:00+09:00"}, {"approval_status": "rejected"}, {"aggregate_publish_allowed": False},
                 {"aggregate_kinds": ["median"]}, {"storage_allowed": False}, {"fetch_allowed": False}):
        assert not shown(publish(agg_rec(["A店", "B店", "C店"]), ok_entries(**over))), over
    assert shown(publish(agg_rec(["A店", "B店", "C店"]), ok_entries()))                    # 3 店ともに許可なら公開


def test_同一店舗の別名は_独立した2店として数えない():
    assert not shown(publish(agg_rec(["A店", "A店(別名)"]), ok_entries()[:1]))
    assert not shown(publish(agg_rec(["A店", "A店(別名)"]), ok_entries()))                  # B・C があっても、構成元として書かれたのは同一店舗だけ


def test_集計のみ許可_個別価格は出ない_価格のみ許可_集計は出ない():
    only_agg = [entry("src_a", aggregate_publish_allowed=True, aggregate_kinds=["max"]), entry("src_b", aggregate_publish_allowed=True, aggregate_kinds=["max"])]
    rec = {"shop_rows": [{"shop": "A店", "price": INDIV}], "summary": agg_rec(["A店", "B店"])}
    pol = g.Policy(ledger(*only_agg), NOW, ALIASES, {})
    out = g.redact_json(rec, pol, {})
    assert out["summary"]["value"] == AGGV and out["shop_rows"] == []                  # 個別の行（価格の公開は不許可）は出ない
    only_price = [entry("src_a", price_republish_allowed=True), entry("src_b", price_republish_allowed=True)]
    pol = g.Policy(ledger(*only_price), NOW, ALIASES, {})
    out = g.redact_json(rec, pol, {})
    assert "value" not in out["summary"] and out["shop_rows"][0]["price"] == INDIV


def test_集計の種類ごとに許可される_許可のない種類は出ない():
    es = [entry("src_a", aggregate_publish_allowed=True, aggregate_kinds=["max"]), entry("src_b", aggregate_publish_allowed=True, aggregate_kinds=["max"])]
    assert shown(publish(agg_rec(["A店", "B店"], kind="max"), es))
    for k in ("median", "mean", "min", "count", "不明な種類", None, 5):
        assert not shown(publish(agg_rec(["A店", "B店"], kind=k), es)), k


def test_許可された集計の辞書にある無関係な個別価格は残らない():
    rec = agg_rec(["A店", "B店"], best_store_price=INDIV, c_price=INDIV + 1, note=f"最安 {INDIV:,}円")
    out = publish(rec, ok_entries()[:2])
    assert out["value"] == AGGV
    text = json.dumps(out, ensure_ascii=False)
    assert str(INDIV) not in text and f"{INDIV:,}" not in text and str(INDIV + 1) not in text


def test_集計の値を持つ項目を明示しない記録_構成元を持たない記録は出ない():
    rec = {"aggregate_kind": "max", "sources": ["A店", "B店"], "best_buyback": AGGV}      # 値の項目（aggregate_fields / value）が明示されていない
    assert "best_buyback" not in publish(rec, ok_entries()[:2])
    assert not shown(publish({"aggregate_kind": "max", "value": AGGV}, ok_entries()[:2]))
    assert not shown(publish(agg_rec([]), ok_entries()[:2])) and not shown(publish(agg_rec("A店,B店"), ok_entries()[:2]))


def test_各形式_HTML_埋め込みJSON_インラインJS_CSV_履歴_ランキング_で_不明な構成元の集計は出ない(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "exports").mkdir()
    bad = agg_rec(["A店", "B店", "不明の店"])
    (repo / "docs" / "index.html").write_text(
        f'<html><body><p>概要</p><script type="application/json" id="s">{json.dumps({"summary": bad})}</script><script>window.S={{best:{AGGV}}};</script></body></html>', encoding="utf-8")
    (repo / "exports" / "rank.csv").write_text(f"rank,best\n1,{AGGV}\n", encoding="utf-8")
    (repo / "exports" / "data.json").write_text(json.dumps({"ranking": [{"rank": 1, "summary": bad}], "history": [{"date": "2026-12-01", "summary": bad}]}), encoding="utf-8")
    out = tmp_path / "out"
    pol = g.Policy(ledger(*ok_entries()[:2]), NOW, ALIASES, {})
    g.build_public(repo, out, pol, dirs=("docs", "exports"))
    for f in out.rglob("*"):
        if f.is_file():
            t = f.read_text(encoding="utf-8")
            assert str(AGGV) not in t and f"{AGGV:,}" not in t, f.name
    assert not (out / "exports" / "rank.csv").exists()                      # CSV は公開の対象外
    assert g.verify_output(out, repo, pol) == []
