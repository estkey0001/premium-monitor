# -*- coding: utf-8 -*-
"""TCG の集計は、台帳が無い・壊れている・不正でも許可確認を省略しない（None を「確認不要」として扱わない）。関数単体と、日次と同じ引数の通常 CLI の両方で検証する。"""
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import product_acquisition_status as pas  # noqa: E402
from src.market import publication_guard as pg  # noqa: E402
from tests.test_acquisition_cli_storage import _CHILD, _ledger  # noqa: E402

JST = timezone(timedelta(hours=9))
PRICE_OK, PRICE_BAD = 88777, 66655
SHOP_OK, SHOP_BAD = "tcg_ok", "tcg_bad"


def _write_root(tmp_path, ledger_text=None, *, rows=None):
    root = tmp_path / "root"
    for d in ("config", "data", "exports/tcg", ".private"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "config/products.yaml").write_text("products: []\n", encoding="utf-8")
    now = datetime.now(JST).isoformat()

    def row(shop, price):
        return {"shop": shop, "product_id": f"p_{shop}", "price": price, "observed_at": now, "executable": True, "item_url": f"https://{shop}.example/i", "jan": "4900000000017"}
    rows = rows if rows is not None else [row(SHOP_OK, PRICE_OK)]
    (root / "exports/tcg/buyback.json").write_text(json.dumps({"rows": rows, "shops": {r["shop"]: {"state": "OK"} for r in rows if r.get("shop")}}), encoding="utf-8")
    (root / "data/tcg_verified_products.json").write_text(json.dumps({"products": [{"product_id": "m1"}, {"product_id": "m2"}]}), encoding="utf-8")
    (root / "exports/tcg/retailer_box.json").write_text(json.dumps({"rows": [{"store_id": SHOP_OK, "price": 1234567}, {"store_id": SHOP_BAD, "price": 7654321}]}), encoding="utf-8")
    if ledger_text is not None:
        (root / "data/publication_ledger.json").write_text(ledger_text, encoding="utf-8")
    return root, row


def _led(states):
    return json.dumps(_ledger_dict(states))


def _ledger_dict(states):
    from tests import test_acquisition_cli_storage as t
    src = dict(t.SRC)
    t.SRC.update({"ok": SHOP_OK, "bad": SHOP_BAD})
    try:
        return t._ledger({k: v for k, v in states.items()})
    finally:
        t.SRC.clear()
        t.SRC.update(src)


def _summary(root, ledger, storage_only, monkeypatch):
    monkeypatch.setattr(pas, "ROOT", root)
    return pas.tcg_summary(datetime.now(JST), ledger=ledger, storage_only=storage_only)


def _denied(t):
    assert t["products"] == [] and t["buyback_products_with_price"] == 0 and t["fresh_24h_buyback_products"] == 0
    assert t["executable_buyback_products"] == 0 and t["multi_shop_buyback_products"] == 0 and t["multi_independent_source_products"] == 0
    assert t["retailer_box_records"] == 0 and t["shops"] == {}
    assert t["monitored_products"] == 2                                              # 商品マスター由来の件数は、取得データの許可とは別（区別して残る）
    assert "monitored_products" in t["count_basis"]["master_derived"]


def _allowed_one(t):
    assert len(t["products"]) == 1 and t["buyback_products_with_price"] == 1 and t["fresh_24h_buyback_products"] == 1 and t["executable_buyback_products"] == 1
    assert t["shops"] == {SHOP_OK: "OK"} and t["retailer_box_records"] == 1


# ---- 関数単体: 台帳の状態 14 区分 ----
@pytest.mark.parametrize("storage_only", [True, False])
def test_台帳が不存在_None_は許可確認の省略ではなく全拒否(tmp_path, monkeypatch, storage_only):
    root, _ = _write_root(tmp_path)
    _denied(_summary(root, pg.load_ledger(root / "data/publication_ledger.json"), storage_only, monkeypatch))    # 1 不存在
    _denied(_summary(root, None, storage_only, monkeypatch))


@pytest.mark.parametrize("storage_only", [True, False])
@pytest.mark.parametrize("name,text", [("2_空ファイル", ""), ("3_JSON破損", "{not json"), ("4_形式不正", json.dumps({"schema": "x", "sources": "nope"})),
                                       ("4b_配列", "[]"), ("4c_ソース形式不正", json.dumps({"schema": "publication_ledger/1", "sources": [1, "a"]}))])
def test_台帳が空_破損_形式不正は全拒否(tmp_path, monkeypatch, storage_only, name, text):
    root, _ = _write_root(tmp_path, text)
    _denied(_summary(root, pg.load_ledger(root / "data/publication_ledger.json"), storage_only, monkeypatch))


@pytest.mark.skipif(os.geteuid() == 0, reason="root は読めてしまう")
def test_5_読取不能は全拒否(tmp_path, monkeypatch):
    root, _ = _write_root(tmp_path, _led({"ok": "ok"}))
    f = root / "data/publication_ledger.json"
    f.chmod(0)
    try:
        for so in (True, False):
            _denied(_summary(root, pg.load_ledger(f), so, monkeypatch))
    finally:
        f.chmod(stat.S_IRUSR | stat.S_IWUSR)


@pytest.mark.parametrize("storage_only", [True, False])
@pytest.mark.parametrize("bad", [{}, [], "x", 5, {"sources": 5}, {"schema": "publication_ledger/1"}])
def test_関数に不正な台帳オブジェクトを直接渡しても全拒否(tmp_path, monkeypatch, storage_only, bad):
    root, _ = _write_root(tmp_path)
    _denied(_summary(root, bad, storage_only, monkeypatch))


@pytest.mark.parametrize("storage_only", [True, False])
@pytest.mark.parametrize("name,states", [("6_承認0件", {"ok": "pending", "bad": "pending"}), ("7_未承認", {"ok": "pending"}), ("7b_台帳に無い", {}),
                                         ("11_期限切れ", {"ok": "expired"}), ("12_承認取消", {"ok": "revoked"})])
def test_承認0件_未承認_期限切れ_承認取消は全拒否(tmp_path, monkeypatch, storage_only, name, states):
    root, _ = _write_root(tmp_path)
    _denied(_summary(root, _ledger_dict(states), storage_only, monkeypatch))


@pytest.mark.parametrize("storage_only", [True, False])
@pytest.mark.parametrize("flag", ["fetch_allowed", "internal_use_allowed"])
def test_8_9_取得許可なし_内部利用許可なしは内部でも保存用でも拒否(tmp_path, monkeypatch, storage_only, flag):
    root, _ = _write_root(tmp_path)
    led = _ledger_dict({"ok": "ok"})
    led["sources"][0][flag] = False
    _denied(_summary(root, led, storage_only, monkeypatch))


def test_10_保存許可なしは_内部用では採用し_保存用では拒否(tmp_path, monkeypatch):
    root, _ = _write_root(tmp_path)
    led = _ledger_dict({"ok": "nostore"})
    _allowed_one(_summary(root, led, False, monkeypatch))
    _denied(_summary(root, led, True, monkeypatch))


@pytest.mark.parametrize("storage_only", [True, False])
def test_13_正常な許可済み取得元は採用する(tmp_path, monkeypatch, storage_only):
    root, _ = _write_root(tmp_path)
    t = _summary(root, _ledger_dict({"ok": "ok"}), storage_only, monkeypatch)
    _allowed_one(t)
    assert t["excluded_unpermitted"] == {"buyback_rows": 0, "retailer_box_rows": 1}


@pytest.mark.parametrize("storage_only", [True, False])
def test_14_許可済みと未承認の混在_未承認の行は数えない_取得元不明の行も数えない(tmp_path, monkeypatch, storage_only):
    root0, row = _write_root(tmp_path)
    rows = [row(SHOP_OK, PRICE_OK), row(SHOP_BAD, PRICE_BAD), {**row("x", 55555), "shop": ""}]
    root, _ = _write_root(tmp_path / "m", rows=rows)
    t = _summary(root, _ledger_dict({"ok": "ok", "bad": "pending"}), storage_only, monkeypatch)
    _allowed_one(t)
    assert t["excluded_unpermitted"]["buyback_rows"] == 2 and t["multi_shop_buyback_products"] == 0
    assert str(PRICE_BAD) not in json.dumps(t) and SHOP_BAD not in json.dumps(t) and "55555" not in json.dumps(t)


# ---- 日次と同じ引数の通常 CLI（別プロセス）。JSON・Markdown・標準出力・全ファイルを独立スキャン ----
def _cli_all(root):
    def run(*args):
        p = subprocess.run([sys.executable, "-I", "-c", _CHILD.format(r=str(ROOT), s=str(ROOT / "scripts")), str(root), *args], capture_output=True, text=True, timeout=120, cwd=str(root))
        assert p.returncode == 0, p.stderr[-600:]
        return p.stdout + p.stderr
    blobs = {"stdout1": run("--json", ".private/product_acquisition_status.json", "--md", ".private/product_acquisition_status.md"), "stdout2": run(), "stdout3": run("--internal")}
    for f in (root / ".private").glob("product_acquisition_status.*"):
        blobs[f.name] = f.read_text(encoding="utf-8")
    return blobs


def _tcg_of(blobs):
    return json.loads(blobs["product_acquisition_status.json"])["tcg"]


@pytest.mark.parametrize("name,ledger_text", [("不存在", None), ("空ファイル", ""), ("JSON破損", "{x"), ("形式不正", json.dumps({"schema": "bad", "sources": 3})),
                                               ("承認0件", _led({"ok": "pending", "bad": "pending"})), ("未承認", _led({"ok": "pending"})), ("取得許可なし", None),
                                               ("期限切れ", _led({"ok": "expired"})), ("承認取消", _led({"ok": "revoked"})), ("保存許可なし", _led({"ok": "nostore"}))])
def test_通常CLI_台帳が使えない_許可が無いなら_TCG価格もBOX価格も店舗も全出力に残らない(tmp_path, name, ledger_text):
    if name == "取得許可なし":
        d = _ledger_dict({"ok": "ok"})
        d["sources"][0]["fetch_allowed"] = False
        ledger_text = json.dumps(d)
    root, _ = _write_root(tmp_path, ledger_text)
    blobs = _cli_all(root)
    _denied(_tcg_of(blobs))
    for n, b in blobs.items():
        if n == "stdout3" and name == "保存許可なし":
            continue                                                                  # --internal（標準出力だけ）は保存許可を要しない
        for x in (str(PRICE_OK), "1234567", "7654321", SHOP_OK, SHOP_BAD):
            assert not re.search(rf"(?<![\d_a-z]){x}(?![\d_a-z])", b), (n, x)


def test_通常CLI_正常な許可済み取得元は_保存用にも内部用にも出る(tmp_path):
    root, _ = _write_root(tmp_path, _led({"ok": "ok"}))
    blobs = _cli_all(root)
    _allowed_one(_tcg_of(blobs))
    assert json.loads(blobs["stdout3"])["tcg"]["buyback_products_with_price"] == 1


def test_通常CLI_保存許可なしは_内部用の標準出力には出て_保存するJSONとMarkdownには出ない(tmp_path):
    root, _ = _write_root(tmp_path, _led({"ok": "nostore"}))
    blobs = _cli_all(root)
    _denied(_tcg_of(blobs))
    assert json.loads(blobs["stdout3"])["tcg"]["buyback_products_with_price"] == 1
