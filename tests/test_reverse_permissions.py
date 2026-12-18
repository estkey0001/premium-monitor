# -*- coding: utf-8 -*-
"""逆引きへの未承認価格の混入防止（履歴・現在の観測の両方）。同一商品に承認済み店舗と未承認店舗が混在し、未承認店舗の価格だけが高額なケースを含む（合成データ）。"""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import reverse_lookup_existing as rle  # noqa: E402
from tests.test_purchase_pipeline import ledger  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
LOW, HIGH = 123456, 198765            # 承認済み店舗の価格 / 未承認店舗の価格（高額）。出力のどこにも HIGH が現れてはならない


def make_root(tmp_path, with_b=True, name_b="買取B", id_b="src_b"):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "products.yaml").write_text(
        "products:\n  - {id: p1, genre: camera, name: 商品, retail_price: 100000, jan_code: '4900000000000', model_number: X-1}\n", encoding="utf-8")
    d = tmp_path / "exports" / "price_history"
    d.mkdir(parents=True, exist_ok=True)
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 5)]
    S = {"p1|buyback|買取A": {"product_id": "p1", "kind": "buyback", "source": "買取A", "points": [{"at": a, "price": LOW} for a in days]},
         "p1|retail|メーカー公式/定価": {"product_id": "p1", "kind": "retail", "source": "メーカー公式/定価", "points": [{"at": a, "price": 100000} for a in days]}}
    if with_b:
        S["p1|buyback|" + name_b] = {"product_id": "p1", "kind": "buyback", "source": name_b, "points": [{"at": a, "price": HIGH} for a in days]}
    (d / "latest.json").write_text(json.dumps({"schema_version": 1, "series": S}), encoding="utf-8")
    n = tmp_path / "exports" / "normalized_price_observations"
    n.mkdir(parents=True, exist_ok=True)
    mk = lambda nm, sid, pr: {"product_id": "p1", "canonical_price_type": "BUYBACK_CASH", "is_fresh": True, "condition": "new_unopened", "is_exact_product_match": True,   # noqa: E731
                              "source_name": nm, "source_id": sid, "observed_at": NOW.isoformat(), "price": pr, "region": "domestic", "item_url": f"https://{sid}.example/i"}
    obs = [mk("買取A", "src_a", LOW)] + ([mk(name_b, id_b, HIGH)] if with_b else [])
    (n / "latest.json").write_text(json.dumps({"observations": obs}), encoding="utf-8")
    return tmp_path


def run(root, led, **kw):
    return rle.run(root, NOW, [], ledger=led, **kw)


def rec(res):
    return res["products"][0]


def led_ab(**over_b):
    l = ledger("src_a", "src_b")
    l["sources"][1].update(over_b)
    return l


def no_high(res):
    return str(HIGH) not in json.dumps(res, ensure_ascii=False) and "198,765" not in json.dumps(res, ensure_ascii=False)


def test_未承認店舗の高額な価格は_最高買取_参考利益_仕入れ上限_監視優先順位に混ざらない(tmp_path):
    root = make_root(tmp_path)
    res = run(root, ledger("src_a"))                                  # B は台帳に無い
    r = rec(res)
    assert r["reference_buyback"] == LOW and r["observed_buyback"] == LOW and no_high(res)
    assert r["reference_profit"] == LOW - 100000 - res["est_costs_total"]
    assert r["limits"]["max_buy_for_0"] == LOW - res["est_costs_total"]


@pytest.mark.parametrize("name,over", [
    ("台帳に無い", None),
    ("承認取消", {"approval_status": "rejected"}),
    ("保留", {"approval_status": "pending"}),
    ("期限切れ", {"expires_at": "2026-01-01T00:00:00+09:00"}),
    ("取得不許可", {"fetch_allowed": False}),
    ("内部利用不可", {"internal_use_allowed": False}),
])
def test_許可の無い_または失効した取得元の価格は計算にも出力にも使わない(tmp_path, name, over):
    root = make_root(tmp_path)
    led = ledger("src_a") if over is None else led_ab(**over)
    res = run(root, led)
    assert rec(res)["reference_buyback"] == LOW and no_high(res), name
    assert res["permission_excluded"]["not_permitted"] >= 1                 # 件数は記録する（価格は含まない）


def test_台帳が無い_または破損なら_買取は使わない(tmp_path):
    root = make_root(tmp_path)
    for led in (None, {"schema": "x"}, {"schema": "publication_ledger/1", "sources": "壊れ"}):
        res = run(root, led)
        assert rec(res)["reference_buyback"] is None and rec(res)["status"] == "除外" and no_high(res) and str(LOW) not in json.dumps(res["flags"])


def test_履歴の取得元を識別できなければ使わない(tmp_path):
    root = make_root(tmp_path, name_b="正体不明の店", id_b="")                  # 現在の観測にも source_id が無く、名前から取得元を決められない
    res = run(root, ledger("src_a", "src_b"))
    assert rec(res)["reference_buyback"] == LOW and no_high(res) and res["permission_excluded"]["source_unidentified"] >= 1


def test_許可の失効後は以前の計算結果を再評価する(tmp_path):
    root = make_root(tmp_path)
    ok = run(root, led_ab())
    assert rec(ok)["reference_buyback"] == HIGH                              # 承認されている間は最高値を使う
    gone = run(root, led_ab(approval_status="rejected"))
    assert rec(gone)["reference_buyback"] == LOW and no_high(gone)           # 取り消された後は、同じ原本から再計算して外れる


def test_原本ファイルは削除も変更もしない(tmp_path):
    root = make_root(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    run(root, ledger("src_a"))
    assert {p: p.read_bytes() for p in root.rglob("*.json")} == before


def test_保存許可が無い取得元の価格は_内部の計算には使うが_保存する出力には含めない(tmp_path):
    root = make_root(tmp_path)
    res = run(root, led_ab(storage_allowed=False))
    assert rec(res)["reference_buyback"] == HIGH                              # 内部利用は許可されている
    saved = rle.persistable(res, led_ab(storage_allowed=False), NOW)
    assert str(HIGH) not in json.dumps(saved, ensure_ascii=False) and rec(saved)["uses_unstorable"] is False       # 保存する結果は、保存を許可された入力だけからの再計算（内部の結果は True のまま）
    assert rec(res)["uses_unstorable"] is True
    saved_ok = rle.persistable(run(root, led_ab()), led_ab(), NOW)
    assert str(HIGH) in json.dumps(saved_ok, ensure_ascii=False)              # 保存も許可されていれば残す
