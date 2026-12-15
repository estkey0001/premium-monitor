# -*- coding: utf-8 -*-
"""Mac mini 収集環境の試作（受け渡しバンドルの検証）のテスト。ネットワーク・launchd・本番には触れない。"""
import copy
import importlib.util
import json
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


def test_正しいバンドルは受け付け_公開できる行は許可のある成功行だけ():
    b = _bundle()
    assert lch.validate(b) == []
    assert [r["shop"] for r in lch.public_rows(b)] == ["shop_a"]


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
    out = lch.write_private(_bundle(), tmp_path / "private")
    assert json.loads(Path(out["ledger"]).read_text())["rows"].__len__() == 3
    assert json.loads(Path(out["public"]).read_text())["rows"].__len__() == 1
    assert out["rows"] == 3 and out["public_rows"] == 1
    with pytest.raises(ValueError, match="作業ツリーの中"):
        lch.write_private(_bundle(), ROOT / "exports" / "should_not_exist")
    assert not (ROOT / "exports" / "should_not_exist").exists()


def test_不正なバンドルは何も書かない(tmp_path):
    b = _bundle(); b["rows"][0]["cookie"] = "x"
    with pytest.raises(ValueError, match="拒否"):
        lch.write_private(b, tmp_path / "private")
    assert not (tmp_path / "private").exists()
