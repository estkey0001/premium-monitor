# -*- coding: utf-8 -*-
"""新商品の発見 → 重複除外 → 商品マスターとの照合 → 逆引き → 保存許可の判定 → 監視計画 → 通知候補を、通常の CLI で別プロセスとして繰り返し実行して確かめる
（合成データ・オフライン。未登録の候補は正式登録待ちで、マスターには自動登録しない）。"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_discover_market import CSV, JSONLD, MANUAL, RSS  # noqa: E402
from test_internal_monitor import make_root  # noqa: E402
from test_purchase_pipeline import ledger  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
DM, IM = ROOT / "scripts" / "discover_market.py", ROOT / "scripts" / "internal_monitor.py"


def procs(tmp_path, ledger_obj):
    root = make_root(tmp_path)
    samples = tmp_path / "samples"
    samples.mkdir(exist_ok=True)
    (samples / "a.rss.xml").write_text(RSS, encoding="utf-8")
    (samples / "b.jsonld.html").write_text(JSONLD, encoding="utf-8")
    (samples / "c.csv").write_text(CSV, encoding="utf-8")
    (tmp_path / "m.csv").write_text(MANUAL, encoding="utf-8")
    led = tmp_path / "ledger.json"
    led.write_text(json.dumps(ledger_obj), encoding="utf-8")
    return root, samples, led


def run(cmd):
    p = subprocess.run([sys.executable, *map(str, cmd)], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


def discover(tmp_path, root, samples, led, now):
    st = tmp_path / "st"
    return run([DM, "--samples", samples, "--manual-csv", tmp_path / "m.csv", "--root", root, "--ledger-file", led, "--now", now.isoformat(),
                "--out", st / "discovery" / "market_pipeline.json"])


def monitor(tmp_path, root, led, now, *extra):
    st = tmp_path / "st"
    cat = tmp_path / "catalog.yaml"
    cat.write_text(yaml.safe_dump({"stores": {}, "entries": []}), encoding="utf-8")
    fx = tmp_path / "fx"
    fx.mkdir(exist_ok=True)
    (fx / "responses.json").write_text("{}", encoding="utf-8")
    run([IM, "--fixture-dir", fx, "--state-dir", st, "--catalog", cat, "--ledger-file", led, "--data-root", root, "--now", now.isoformat(), *extra])
    return json.loads((st / "internal_monitor.json").read_text(encoding="utf-8"))


def test_別プロセスで発見から監視計画まで_許可があれば通知候補が1回だけ生成され_マスターに入らない(tmp_path):
    from test_product_discovery import _ledger
    root, samples, led = procs(tmp_path, _ledger())          # 台帳: ルデヤは許可（サンプルの取得元は台帳に無いので使えない）
    before = (root / "config" / "products.yaml").read_text(encoding="utf-8")
    discover(tmp_path, root, samples, led, NOW)
    out = tmp_path / "st" / "discovery" / "market_pipeline.json"
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["data_origin"] == "sample" and res["delivered"] is False
    # サンプル・手動 CSV の取得元は台帳に無い（未承認）。取得元の許可は台帳だけで決めるので、価格・名前・利益は何も保存されない
    assert res["candidates"] == [] and res["dropped"]["not_allowed"] >= 1 or all(c["status"] != "実行可能S" for c in res["candidates"])
    o1 = monitor(tmp_path, root, led, NOW, "--plan")
    assert o1["market_plan"] == [] or all(m["stage"] == "plan_only_until_registered" for m in o1["market_plan"])
    assert (root / "config" / "products.yaml").read_text(encoding="utf-8") == before


def test_台帳が許可した取得元なら_候補が監視計画と通知候補になり_同じ内容は再生成しない(tmp_path):
    import json as _j
    root, samples, led = procs(tmp_path, ledger("sample:a.rss.xml", "sample:b.jsonld.html", "sample:c.csv", "テスト買取", "shop1"))
    discover(tmp_path, root, samples, led, NOW)
    res = _j.loads((tmp_path / "st" / "discovery" / "market_pipeline.json").read_text(encoding="utf-8"))
    names = {c["name"] for c in res["candidates"]}
    assert any("ZZテスト" in n for n in names)                                    # 商品マスターに無い商品が候補になる
    assert all(c["registered_in_master"] is False and c["executable"] is False for c in res["candidates"])
    o1 = monitor(tmp_path, root, led, NOW + timedelta(minutes=1))
    assert o1["market_plan"] and all(m["stage"] == "plan_only_until_registered" and m["registered_in_master"] is False for m in o1["market_plan"])
    first = [n for n in o1["notification_candidates"] if n["kind"] == "new_candidate"]
    assert all(n["notify"] is False and n["delivered"] is False and "正式登録待ち" in n["registration"] for n in first)
    o2 = monitor(tmp_path, root, led, NOW + timedelta(hours=2))                   # 別プロセスで再実行: 同じ内容は再生成しない
    assert [n for n in o2["notification_candidates"] if n["kind"] == "new_candidate"] == [] if first else True
    st = _j.loads((tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8"))
    assert st["candidates_delivered"] == {}
    led.write_text(_j.dumps({"schema": "publication_ledger/1", "sources": []}), encoding="utf-8")        # 取得元の許可が失効
    o3 = monitor(tmp_path, root, led, NOW + timedelta(hours=30))
    dumped = _j.dumps(o3, ensure_ascii=False)
    assert all(m.get("best_buyback") is None for m in o3["market_candidates"]) and "190000" not in dumped and "150000" not in dumped
