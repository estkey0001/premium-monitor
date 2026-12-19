# -*- coding: utf-8 -*-
"""日次ワークフローと同じ CLI（scripts/product_acquisition_status.py --json ... --md ...）を別プロセスで起動し、
保存禁止の取得元に由来する価格・利益額が、JSON・Markdown・標準出力・作られた全ファイルのどこにも残らないこと（合成データ。固有の価格で独立スキャン）。"""
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
PID = "px"
SELL_A, SELL_B = 137419, 120333            # 買取側（A は最高値）
BUY_1, BUY_2 = 80111, 95555                # 購入側（1 が最安）
TCG_P, DIAG_PROFIT, DIAG_PRICE = 88777, 41234, 99999
SRC = {"sell_a": "src_kaitori_a", "sell_b": "src_kaitori_b", "buy_1": "s_buy1", "buy_2": "s_buy2", "tcg": "tcg_shop_x"}


def _ledger(states: dict):
    """states: 取得元キー -> 'ok'|'nostore'|'expired'|'revoked'|'pending'|None（台帳に載せない）。"""
    out = []
    for k, st in states.items():
        if st is None:
            continue
        sid = SRC[k]
        out.append({"source_id": sid, "official_domains": [f"{sid}.example"], "fetch_allowed": True, "internal_use_allowed": True,
                    "storage_allowed": st != "nostore", "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
                    "evidence_urls": [f"https://{sid}.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
                    "expires_at": "2026-12-10T00:00:00+09:00" if st == "expired" else "2099-06-01T00:00:00+09:00",
                    "approval_status": {"revoked": "rejected", "pending": "pending"}.get(st, "approved")})
    return {"schema": "publication_ledger/1", "sources": out}


def _build_root(tmp_path, states, *, vals=None, ledger_present=True):
    v = {"sell_a": SELL_A, "buy_1": BUY_1, "tcg": TCG_P, "diag": DIAG_PROFIT, **(vals or {})}
    now = datetime.now(JST)
    root = tmp_path / "root"
    for d in ("config", "data", ".private", "exports/normalized_price_observations", "exports/opportunity_diagnostics", "exports/tcg", "exports/stock_history"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "config" / "products.yaml").write_text(yaml.safe_dump({"products": [
        {"id": PID, "name": "合成カメラ", "model_number": "M1", "jan_code": "4900000000017", "genre": "camera", "category": "camera", "retail_price": 100000}]},
        allow_unicode=True), encoding="utf-8")

    def sell(key, price):
        return {"product_id": PID, "price_role": "sell", "canonical_price_type": "BUYBACK_CASH", "price_type": "BUYBACK_CASH", "price": price,
                "is_exact_product_match": True, "is_fresh": True, "condition": "new_unopened", "source_name": key, "source_id": SRC[key],
                "item_url": f"https://{SRC[key]}.example/i", "source_url": f"https://{SRC[key]}.example/i", "observed_at": (now - timedelta(hours=1)).isoformat()}
    obs = [sell("sell_a", v["sell_a"]), sell("sell_b", SELL_B)]
    (root / "exports/normalized_price_observations/latest.json").write_text(json.dumps({"generated_at": now.isoformat(), "observations": obs}), encoding="utf-8")

    def stock(k, price):
        sid = SRC[k]
        return {"key": f"official:{PID}:{sid}", "product_id": PID, "store_id": sid, "source_type": "retail_store", "store": sid, "state": "IN_STOCK", "price": price,
                "price_observed_at": now.isoformat(), "last_checked_at": now.isoformat(), "source_url": f"https://{sid}.example/p", "url": f"https://{sid}.example/p",
                "condition": "new_unopened", "jan": "4900000000017"}
    entries = {f"official:{PID}:{SRC[k]}": stock(k, p) for k, p in (("buy_1", v["buy_1"]), ("buy_2", BUY_2))}
    (root / ".private/stock_history_retail.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")
    reg = {SRC[k]: {"channel_id": SRC[k], "condition": "new_unopened", "evidence_url": f"https://{SRC[k]}.example/about", "verified_at": "2026-12-01", "status": "approved",
                    "valid_days": 90, "confirmation": {"method": "human", "human_confirmed": True}, "domains": [f"{SRC[k]}.example"],
                    "scope": {"product_ids": [PID]}, "new_only": True, "membership_required": False} for k in ("buy_1", "buy_2")}
    (root / "data/purchase_channel_conditions.json").write_text(json.dumps({"channels": list(reg.values())}), encoding="utf-8")
    diag = {"generated_at": now.isoformat(),
            "actionability": {"products": [{"product_id": PID, "confirmed": True, "actionable": True, "net_profit": v["diag"], "availability": "IN_STOCK", "reasons": [f"diag_profit_{v['diag']}"]}]},
            "candidates": [{"product_id": PID, "reasons": [f"cand_{v['diag']}"]}],
            "retail_prices": {"products": [{"product_id": PID, "price": DIAG_PRICE, "evidence": "VERIFIED_CURRENT", "verified_at": now.isoformat(), "url": "https://m.example/x"}]}}
    (root / "exports/opportunity_diagnostics/latest.json").write_text(json.dumps(diag), encoding="utf-8")
    (root / "exports/tcg/buyback.json").write_text(json.dumps({"rows": [{"product_id": "tcgp", "shop": SRC["tcg"], "price": v["tcg"], "observed_at": now.isoformat(), "executable": True,
                                                                          "item_url": "https://tcg_shop_x.example/i"}], "shops": {SRC["tcg"]: {"state": "OK"}}}), encoding="utf-8")
    (root / "data/tcg_verified_products.json").write_text(json.dumps({"products": [{"product_id": "tcgp"}]}), encoding="utf-8")
    if ledger_present:
        (root / "data/publication_ledger.json").write_text(json.dumps(_ledger(states)), encoding="utf-8")
    return root


_CHILD = """
import sys
from pathlib import Path
sys.path[:0] = [{r!r}, {s!r}]
root = Path(sys.argv[1])
import product_acquisition_status as pas
from src.market import publication_guard as pg
import src.market.official_shipping as osh
pas.ROOT = root
_orig = pg.load_ledger
pg.load_ledger = lambda path=None: _orig(root / "data" / "publication_ledger.json")
osh.purchase_shipping = lambda *a, **k: {{"fee": 0, "source": "test_free"}}
raise SystemExit(pas.main(sys.argv[2:]))
"""


def _cli(root, *args):
    p = subprocess.run([sys.executable, "-I", "-c", _CHILD.format(r=str(ROOT), s=str(ROOT / "scripts")), str(root), *args], capture_output=True, text=True, timeout=120, cwd=str(root))
    assert p.returncode == 0, p.stderr[-800:]
    return p


def _run_daily(root):
    """日次ワークフローと同じ引数（--json .private/... --md .private/...）と、引数なし（標準出力）の両方。"""
    p1 = _cli(root, "--json", ".private/product_acquisition_status.json", "--md", ".private/product_acquisition_status.md")
    p2 = _cli(root)
    blobs = {"stdout(json/md)": p1.stdout + p1.stderr, "stdout(no-args)": p2.stdout + p2.stderr}
    for f in sorted(root.rglob("*")):
        if f.is_file() and f.relative_to(root).parts[0] == ".private" and f.name != "stock_history_retail.json":
            blobs[str(f.relative_to(root))] = f.read_text(encoding="utf-8")
    return blobs


def _forbidden_found(blobs, forbidden):
    return {(n, str(x)) for n, b in blobs.items() for x in forbidden if re.search(rf"(?<!\d){x}(?!\d)", b)}


def _loadj(root):
    t = (root / ".private/product_acquisition_status.json").read_text(encoding="utf-8")
    t = re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.]+(?:[+-]\d{2}:\d{2})?", "T", t)          # 実行時刻・観測時刻の違いは比べない（価格・利益・分類・集計を比べる）
    t = re.sub(r'"obs_key": "[0-9a-f]+"', '"obs_key": "K"', t)                       # 観測キーは観測時刻のハッシュを含む
    return json.loads(t)


ALWAYS = {DIAG_PROFIT, DIAG_PRICE}          # 診断データ由来（保存許可を確かめられない）は、どの場合も保存用に入れない
OK = {k: "ok" for k in SRC}


@pytest.mark.parametrize("name,states,forbidden", [
    ("1_買取価格のみ保存禁止", {**OK, "sell_a": "nostore", "sell_b": "nostore"}, {SELL_A, SELL_B}),
    ("2_購入価格のみ保存禁止", {**OK, "buy_1": "nostore", "buy_2": "nostore"}, {BUY_1, BUY_2}),
    ("3_両方保存禁止", {**OK, "sell_a": "nostore", "buy_1": "nostore", "buy_2": "nostore", "tcg": "nostore"}, {SELL_A, BUY_1, BUY_2, TCG_P}),
    ("4_混在_購入1が禁止・2は可", {**OK, "buy_1": "nostore"}, {BUY_1}),
    ("5_最高買取価格が保存禁止", {**OK, "sell_a": "nostore"}, {SELL_A}),
    ("6_最安購入価格が保存禁止", {**OK, "buy_1": "nostore"}, {BUY_1}),
    ("7_許可失効", {**OK, "sell_a": "expired", "buy_1": "expired", "tcg": "expired"}, {SELL_A, BUY_1, TCG_P}),
    ("8_承認取消", {**OK, "sell_a": "revoked", "buy_1": "revoked", "tcg": "revoked"}, {SELL_A, BUY_1, TCG_P}),
    ("10_承認済みが0件", {k: "pending" for k in SRC}, {SELL_A, SELL_B, BUY_1, BUY_2, TCG_P}),
])
def test_日次と同じCLI_保存禁止の取得元の価格は_JSON_Markdown_標準出力_全ファイルに残らない(tmp_path, name, states, forbidden):
    root = _build_root(tmp_path, states)
    blobs = _run_daily(root)
    assert (root / ".private/product_acquisition_status.json").exists() and (root / ".private/product_acquisition_status.md").exists()
    assert not _forbidden_found(blobs, forbidden | ALWAYS), _forbidden_found(blobs, forbidden | ALWAYS)


def test_9_台帳削除_保存可能な取得元が無いので_価格は一切残らない(tmp_path):
    root = _build_root(tmp_path, OK, ledger_present=False)
    blobs = _run_daily(root)
    assert not _forbidden_found(blobs, {SELL_A, SELL_B, BUY_1, BUY_2, TCG_P} | ALWAYS)


def test_保存可能な取得元の価格は_従来どおり保存用の出力に残る(tmp_path):
    root = _build_root(tmp_path, {**OK, "sell_a": "nostore", "buy_1": "nostore"})
    _run_daily(root)
    j = (root / ".private/product_acquisition_status.json").read_text(encoding="utf-8")
    assert re.search(rf"(?<!\d){SELL_B}(?!\d)", j) and re.search(rf"(?<!\d){BUY_2}(?!\d)", j)      # 保存可能な別店舗の価格だけで再計算されている


@pytest.mark.parametrize("states,key,vals", [
    ({**OK, "sell_a": "nostore"}, "sell_a", (SELL_A, 777001)),
    ({**OK, "buy_1": "nostore"}, "buy_1", (BUY_1, 70002)),
    ({**OK, "tcg": "nostore"}, "tcg", (TCG_P, 66003)),
])
def test_保存禁止の入力だけを変えても_保存用の出力は変わらない(tmp_path, states, key, vals):
    outs = []
    for i, val in enumerate(vals):
        root = _build_root(tmp_path / f"r{i}", states, vals={key: val})
        _run_daily(root)
        outs.append(_loadj(root))
    assert outs[0] == outs[1]


def test_診断データの値を変えても_保存用の出力は変わらない_診断の項目は除外される(tmp_path):
    outs = []
    for i, val in enumerate((DIAG_PROFIT, 55501)):
        root = _build_root(tmp_path / f"d{i}", OK, vals={"diag": val})
        _run_daily(root)
        outs.append(_loadj(root))
    assert outs[0] == outs[1]
    row = outs[0]["rows"][0]
    assert row["diagnostics"]["diag_net_profit"] is None and row["diagnostics"]["confirmed"] is False and row["diagnostics"]["actionable"] is False
    assert row["diagnostics"]["diag_reasons"] == [] and row["official_price"] == 100000 and row["official_price_state"] == "MASTER_VALUE"


def test_内部用の計算は従来どおり_標準出力へだけ出せて_保存先とは同時に使えない(tmp_path):
    root = _build_root(tmp_path, {**OK, "sell_a": "nostore"})
    p = _cli(root, "--internal")
    assert json.loads(p.stdout)["summary"]
    q = subprocess.run([sys.executable, "-I", "-c", _CHILD.format(r=str(ROOT), s=str(ROOT / "scripts")), str(root), "--internal", "--json", "x.json"], capture_output=True, text=True, cwd=str(root))
    assert q.returncode != 0 and not (root / "x.json").exists()
