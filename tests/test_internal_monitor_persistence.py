# -*- coding: utf-8 -*-
"""内部監視の通常の入口（scripts/internal_monitor.py の CLI）を、別プロセスで繰り返し起動して確かめる回帰テスト。
前回の状態の読み込み・保存、在庫切れ・取得失敗・価格変化の後に過去の利益候補が残らないこと、重複しないこと、配信しないこと（合成データ・ネットワークなし）。"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from tests.test_purchase_pipeline import JAN, ledger, page  # noqa: E402
from tests.test_stock_probe_persistence import NOW, catalog, make_data_root, mins, set_fixture  # noqa: E402

SCRIPT = ROOT / "scripts" / "internal_monitor.py"
PID = "prod_ps5_pro"                                   # 送料の根拠が登録されている商品
URL = f"https://s1.example/{PID}"


def setup(tmp_path, sell=130000, resale_ok=True, member=False, approved=True):
    root = make_data_root(tmp_path, pid=PID, sell_price=sell, member=member, approved=approved)
    days = [(NOW.date() - timedelta(days=k)).isoformat() for k in range(0, 4)]
    (root / "exports" / "price_history").mkdir(parents=True, exist_ok=True)
    S = {f"{PID}|buyback|買取A": {"product_id": PID, "kind": "buyback", "source": "買取A", "points": [{"at": d, "price": sell} for d in days]},
         f"{PID}|retail|公式": {"product_id": PID, "kind": "retail", "source": "公式", "points": [{"at": d, "price": 100000} for d in days]}}
    (root / "exports" / "price_history" / "latest.json").write_text(json.dumps({"schema_version": 1, "series": S}), encoding="utf-8")
    if resale_ok:
        (root / "config" / "resale_sourcing.yaml").write_text(
            "routes:\n  - {domain: s1.example, status: OK, evidence_url: 'https://s1.example/terms', checked_on: '2026-12-01'}\n", encoding="utf-8")
    # 買取の観測に、商品の識別・地域・根拠 URL を足す
    npp = root / "exports" / "normalized_price_observations" / "latest.json"
    d = json.loads(npp.read_text(encoding="utf-8"))
    for o in d["observations"]:
        o.update(region="domestic", source_id="src_kaitori_a", source_name="買取A")
    npp.write_text(json.dumps(d), encoding="utf-8")
    fx = tmp_path / "fx"
    fx.mkdir(exist_ok=True)
    cat = tmp_path / "catalog.yaml"
    cat.write_text(yaml.safe_dump(catalog("s1", products=(PID,))), encoding="utf-8")
    led = tmp_path / "ledger.json"
    l1, l2 = ledger("s1"), ledger("src_kaitori_a")                     # 小売の取得元と、買取の取得元（観測の source_id）の両方を許可
    led.write_text(json.dumps({**l1, "sources": l1["sources"] + l2["sources"]}), encoding="utf-8")
    return root, fx, cat, led


def run_cli(tmp_path, root, fx, cat, led, now, *extra):
    cmd = [sys.executable, str(SCRIPT), "--fixture-dir", str(fx), "--state-dir", str(tmp_path / "st"), "--catalog", str(cat), "--ledger-file", str(led),
           "--data-root", str(root), "--now", now.isoformat(), *extra]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads((tmp_path / "st" / "internal_monitor.json").read_text(encoding="utf-8")), p.stdout


def state(tmp_path):
    return json.loads((tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8"))


def ids(res):
    return [e["product_id"] for e in res["executable"]]


def test_別プロセス3回_状態が引き継がれ_重複せず_配信の記録は作らない(tmp_path):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000)})
    o1, out1 = run_cli(tmp_path, root, fx, cat, led, NOW)
    assert ids(o1) == [PID] and o1["probe"]["state"]["load"]["status"] == "new"
    assert [c["kind"] for c in o1["notification_candidates"] if c["kind"] == "executable"] == ["executable"]
    assert all(c["notify"] is False and c["delivered"] is False for c in o1["notification_candidates"]) and o1["delivered"] is False
    o2, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert o2["probe"]["state"]["load"]["status"] == "loaded"                       # 前回の状態を読んだ
    assert ids(o2) == [PID] and [c for c in o2["notification_candidates"] if c["kind"] == "executable"] == []     # 同じ候補は再生成しない
    assert o2["executable_unchanged_suppressed"] == [PID]
    o3, _ = run_cli(tmp_path, root, fx, cat, led, mins(240))
    assert [c for c in o3["notification_candidates"] if c["kind"] == "executable"] == []
    st = state(tmp_path)
    assert len(st["candidates_generated"]) == 1 and st["candidates_delivered"] == {}
    assert st["stores"]["s1"]["last_attempt_at"] and st["products"]                   # 店舗ごとの最終試行・商品ごとの最終取得


def test_前回利益あり_今回在庫切れなら実行可能は消え_通知候補も作らない(tmp_path):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == [PID]
    set_fixture(fx, {URL: page(price=100000, stock="在庫なし")})
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert o["executable"] == [] and not [c for c in o["notification_candidates"] if c["kind"] == "executable"]
    assert {"product_id": PID, "reason": "latest_probe_not_buyable"} in o["dropped_executable"] or o["probe"]["groups"]["out_of_stock"]


@pytest.mark.parametrize("err", ["http_403", "rate_limited_429", "service_unavailable", "timeout"])
def test_前回利益あり_今回取得失敗なら過去の利益候補を残さない(tmp_path, err):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == [PID]
    set_fixture(fx, {URL: "error:" + err})
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert o["executable"] == [] and o["probe"]["groups"]["unknown"] and not o["probe"]["groups"]["buy_now"]
    assert not [c for c in o["notification_candidates"] if c["kind"] == "executable"]
    assert state(tmp_path)["stores"]["s1"]["consecutive_failures"] == 1


def test_前回在庫切れ_今回復活なら実行可能になり_復活の通知候補が出る(tmp_path):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000, stock="在庫なし")})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == []
    set_fixture(fx, {URL: page(price=100000)})
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert ids(o) == [PID] and {c["kind"] for c in o["notification_candidates"]} >= {"executable", "restock"}


def test_購入価格が上がって赤字になれば実行可能から外れる(tmp_path):
    root, fx, cat, led = setup(tmp_path, sell=130000)
    set_fixture(fx, {URL: page(price=100000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == [PID]
    set_fixture(fx, {URL: page(price=140000)})                                       # 買取 13 万円より高い
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert o["executable"] == [] and not [c for c in o["notification_candidates"] if c["kind"] == "executable"]


def test_前回赤字_今回黒字なら新しく実行可能になる(tmp_path):
    root, fx, cat, led = setup(tmp_path, sell=130000)
    set_fixture(fx, {URL: page(price=140000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == []
    set_fixture(fx, {URL: page(price=100000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, mins(120))[0]) == [PID]


def test_転売仕入れの許可が未確認なら_取得できても実行可能にしない(tmp_path):
    root, fx, cat, led = setup(tmp_path, resale_ok=False)
    set_fixture(fx, {URL: page(price=100000)})
    o, _ = run_cli(tmp_path, root, fx, cat, led, NOW)
    assert o["executable"] == [] and not [c for c in o["notification_candidates"] if c["kind"] == "executable"]


def test_取得元の許可が失効したら_以前の履歴を新しい判定にも出力にも使わない(tmp_path):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000)})
    assert ids(run_cli(tmp_path, root, fx, cat, led, NOW)[0]) == [PID]
    led.write_text(json.dumps({"schema": "publication_ledger/1", "sources": []}), encoding="utf-8")           # 承認 0 件（失効）
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120))
    assert o["executable"] == [] and not [c for c in o["notification_candidates"] if c["kind"] == "executable"]
    assert json.loads((tmp_path / "st" / "stock_history.json").read_text(encoding="utf-8")).get("entries", {}) == {}      # 失効した取得元の行は書き戻さない
    assert "s1.example" not in json.dumps(state(tmp_path))


def test_計画だけの実行は前回の状態を書き換えない(tmp_path):
    root, fx, cat, led = setup(tmp_path)
    set_fixture(fx, {URL: page(price=100000)})
    run_cli(tmp_path, root, fx, cat, led, NOW)
    before = (tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8")
    o, _ = run_cli(tmp_path, root, fx, cat, led, mins(120), "--plan")
    assert o["probe"] is None and (tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8") == before


def test_オフライン用の引数は実取得では使えない(tmp_path):
    p = subprocess.run([sys.executable, str(SCRIPT), "--now", NOW.isoformat(), "--state-dir", str(tmp_path / "x")], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert p.returncode != 0 and not (tmp_path / "x").exists()
