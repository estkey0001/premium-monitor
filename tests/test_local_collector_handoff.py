# -*- coding: utf-8 -*-
"""Mac mini 収集環境の試作（受け渡しバンドルの検証）のテスト。ネットワーク・launchd・本番には触れない。"""
import copy
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lch", ROOT / "scripts" / "local_collector_handoff.py")
lch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lch)


def _bundle():
    ok = {"product_id": "prod_gr4", "shop": "shop_a", "price_type": "buyback_new", "price": 198000,
          "observed_at": "2026-12-15T04:23:11+09:00", "source_url": "https://example.invalid/a", "status": "ok", "public_ok": True}
    private = dict(ok, shop="shop_b", public_ok=False)
    blocked = {"product_id": "prod_gr4", "shop": "shop_c", "price_type": "buyback_new", "price": None, "observed_at": None,
               "source_url": "https://example.invalid/c", "status": "site_blocked", "public_ok": True}
    return {"schema": lch.SCHEMA, "collected_at": "2026-12-15T04:30:00+09:00", "collector": "test", "rows": [ok, private, blocked]}


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=9)))


def _entry(sid, domain="example.invalid", **kw):
    e = {"source_id": sid, "official_domains": [domain], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False,
         "evidence_urls": ["https://example.invalid/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2027-06-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


def _ledger(*entries):
    return {"schema": lch.LEDGER_SCHEMA, "sources": list(entries)}


def test_正しいバンドルは受け付ける():
    assert lch.validate(_bundle()) == []


def test_public_okがtrueでも許可台帳に無ければ非公開():
    b = _bundle()                       # shop_a は public_ok=True だが台帳に載っていない
    v = lch.public_view(b, _ledger(), NOW)
    assert v["rows"] == [] and v["aggregates"] == []
    assert lch.public_view(b, None, NOW)["rows"] == []              # 台帳が無い
    assert lch.public_view(b, {"schema": "x"}, NOW)["rows"] == []   # 台帳が読めない


def test_価格再掲載が許可された取得元だけ公開される():
    b = _bundle()
    led = _ledger(_entry("shop_a", price_republish_allowed=True), _entry("shop_b"))   # shop_b は許可なし
    v = lch.public_view(b, led, NOW)
    assert [r["shop"] for r in v["rows"]] == ["shop_a"]


def test_許可期限切れ_未承認_許可の種類が違うは非公開():
    b = _bundle()
    for kw in ({"expires_at": "2026-12-01T00:00:00+09:00"}, {"approval_status": "pending"},
               {"approval_status": "rejected"}, {"price_republish_allowed": False}):
        led = _ledger(_entry("shop_a", **{"price_republish_allowed": True, **kw}))
        assert lch.public_view(b, led, NOW)["rows"] == [], kw
    ok, why = lch.permission(_ledger(_entry("shop_a", price_republish_allowed=True, expires_at="2026-12-01T00:00:00+09:00")),
                             "shop_a", "price_republish_allowed", NOW)
    assert (ok, why) == (False, "expired")


def test_許可対象外ドメインの行は非公開():
    b = _bundle()                       # URL は example.invalid
    led = _ledger(_entry("shop_a", domain="other.example", price_republish_allowed=True))
    v = lch.public_view(b, led, NOW)
    assert v["rows"] == [] and v["withheld"].get("source_mismatch") == 1
    sub = _ledger(_entry("shop_a", domain="invalid", price_republish_allowed=True))      # サブドメインは許可
    assert len(lch.public_view(b, sub, NOW)["rows"]) == 1
    evil = copy.deepcopy(b)
    evil["rows"][0]["source_url"] = "https://notexample.invalid/a"                      # 末尾一致だけでは通さない
    led2 = _ledger(_entry("shop_a", domain="example.invalid", price_republish_allowed=True))
    assert lch.public_view(evil, led2, NOW)["rows"] == []


def test_未承認の取得元と集計だけ許可の扱い():
    b = _bundle()
    b["rows"].append(dict(b["rows"][0], shop="shop_d", price=200000))
    led = _ledger(_entry("shop_a", aggregate_publish_allowed=True), _entry("shop_d", aggregate_publish_allowed=True))
    v = lch.public_view(b, led, NOW)
    assert v["rows"] == []                                               # 価格そのものは出さない
    assert v["aggregates"] == [{"product_id": "prod_gr4", "price_type": "buyback_new", "source_count": 2, "max_price": 200000}]
    single = lch.public_view(b, _ledger(_entry("shop_a", aggregate_publish_allowed=True)), NOW)
    assert single["aggregates"] == [] and single["withheld"].get("aggregate_single_source") == 1   # 1店の集計は出さない


def test_未知の追加フィールドは拒否され_公開側にも出ない():
    b = copy.deepcopy(_bundle())
    b["rows"][0]["internal_margin"] = 12345
    assert any("未知の項目" in e for e in lch.validate(b))
    b2 = _bundle()
    led = _ledger(_entry("shop_a", price_republish_allowed=True))
    row = lch.public_view(b2, led, NOW)["rows"][0]
    assert set(row) == set(lch.PUBLIC_ROW_FIELDS) and "public_ok" not in row and "status" not in row
    b2["rows"][0]["internal_margin"] = 1                  # 検証を通さず直接渡されても、公開側には出ない
    assert "internal_margin" not in lch.public_view(b2, led, NOW)["rows"][0]


@pytest.mark.parametrize("url", ["https://user:pass@example.invalid/a", "https://example.invalid/a?token=abc",
                                 "http://example.invalid/a", "https://example.invalid/a?api_key=1"])
def test_URL内の認証情報や非https_を拒否(url):
    b = copy.deepcopy(_bundle())
    b["rows"][0]["source_url"] = url
    assert any("source_url が不正" in e for e in lch.validate(b)), url


def test_非公開データは公開側に混入しない():
    b = _bundle()
    b["rows"][0]["source_url"] = "https://example.invalid/a"
    led = _ledger(_entry("shop_a", price_republish_allowed=True))
    v = lch.public_view(b, led, NOW)
    blob = json.dumps(v, ensure_ascii=False)
    assert "shop_b" not in blob and "shop_c" not in blob           # 許可なし・失敗した取得元は出ない
    assert all(r["price"] for r in v["rows"])                      # 失敗行（価格なし）は出ない


def test_台帳の形の検証():
    assert lch.validate_ledger(_ledger(_entry("a"))) == []
    bad = _entry("a"); bad.pop("expires_at")
    assert lch.validate_ledger(_ledger(bad))
    assert lch.validate_ledger(_ledger(_entry("a"), _entry("a")))                         # source_id の重複
    assert lch.validate_ledger(_ledger(_entry("a", evidence_urls=[])))                    # 根拠なし
    assert lch.validate_ledger(_ledger(_entry("a", fetch_allowed="yes")))                 # 真偽値でない


@pytest.mark.parametrize("mutate,needle", [
    (lambda b: b["rows"][0].update(html="<html>" + "x" * 50), "持ち込めない項目"),
    (lambda b: b["rows"][0].update(cookie="a=b"), "持ち込めない項目"),
    (lambda b: b["rows"][0].update(source_url="/Users/someone/x"), "絶対パス"),
    (lambda b: b["rows"][0].update(source_url="ghp_" + "a" * 30), "認証情報"),
    (lambda b: b["rows"][0].update(source_url="x" * 2500), "生HTML"),
    (lambda b: b["rows"][0].update(price_type="buyback_mix"), "price_type"),
    (lambda b: b["rows"][0].update(price=0), "正の整数"),
    (lambda b: b["rows"][2].update(price=0), "0円にしない"),
    (lambda b: b["rows"][2].update(observed_at="2026-12-15T04:30:00+09:00"), "失敗の時刻"),
    (lambda b: b["rows"][0].update(observed_at=None), "観測時刻が要る"),
    (lambda b: b.update(schema="other"), "schema"),
])
def test_持ち込めないものは拒否する(mutate, needle):
    b = copy.deepcopy(_bundle())
    mutate(b)
    assert any(needle in e for e in lch.validate(b)), lch.validate(b)


def test_書き出しは作業ツリーの外だけ_台帳と公開用を分ける(tmp_path):
    led = _ledger(_entry("shop_a", price_republish_allowed=True))
    out = lch.write_private(_bundle(), tmp_path / "private", led, NOW)
    assert json.loads(Path(out["ledger"]).read_text())["rows"].__len__() == 3
    assert json.loads(Path(out["public"]).read_text())["rows"].__len__() == 1
    assert out["rows"] == 3 and out["public_rows"] == 1
    none = lch.write_private(_bundle(), tmp_path / "private2")                 # 台帳なし → 公開側は空
    assert none["public_rows"] == 0
    with pytest.raises(ValueError, match="作業ツリーの中"):
        lch.write_private(_bundle(), ROOT / "exports" / "should_not_exist")
    assert not (ROOT / "exports" / "should_not_exist").exists()


def test_不正なバンドルは何も書かない(tmp_path):
    b = _bundle(); b["rows"][0]["cookie"] = "x"
    with pytest.raises(ValueError, match="拒否"):
        lch.write_private(b, tmp_path / "private")
    assert not (tmp_path / "private").exists()
