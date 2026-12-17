#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""価格・在庫だけを確認する軽量な処理（Daily LP Update とは別。ローカルで手動実行。cron・通知には接続しない）。

流れ: 取得元ごとの最短間隔の確認 → 許可された取得元だけ polite 経由で取得（連続失敗・403・429 で停止）→ 非公開の履歴へ反映 →
前回との差（価格変化・在庫復活・売り切れ）→ 購入側の状態を5つに分ける → （--profit のとき）在庫確認の直後に利益判定 → 通知候補（重複を除く。配信しない）。
在庫の有効期間（3時間）は延ばさない。出力は .private/ だけ（公開リポジトリに入れない）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

STATE = ROOT / ".private" / "stock_probe_state.json"
OUT = ROOT / ".private" / "stock_probe.json"
HISTORY = ROOT / ".private" / "stock_history_probe.json"


def _load(p: Path) -> dict:
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run(catalog: dict, fetch, now: datetime, ledger, state: dict, history: dict, *, min_interval_min: float = 30.0,
        profit_fn=None, clock=None, product_intervals: dict | None = None) -> dict:
    from src.collectors import polite
    from src.market import retail_observations as ro
    from src.market import stock_history as sh
    from src.market import stock_probe as sp
    from src.market import publication_guard as pg
    import collect_retail_stock as crs
    attempts = dict(state.get("attempts") or {})
    # 商品ごとの取得間隔（優先順位。None は取得しない）。指定の無い商品は既定の最短間隔。どの商品も最短間隔（polite）を下回らない
    iv = product_intervals or {}
    due_entries = [e for e in catalog.get("entries") or []
                   if iv.get(e.get("product_id"), min_interval_min) is not None
                   and sp.due(attempts, e["store_id"], now, max(min_interval_min, iv.get(e.get("product_id"), min_interval_min)))]
    skipped = sorted({e["store_id"] for e in catalog.get("entries") or []} - {e["store_id"] for e in due_entries})
    guarded = sp.StopOnFailures(fetch, polite.source_id_for_url)
    rows, status = crs.collect({**catalog, "entries": due_entries}, guarded, now, ledger, clock=clock)
    for e in due_entries:
        if pg.can_fetch(ledger, e["store_id"], now):
            attempts[e["store_id"]] = now.isoformat(timespec="seconds")        # 実際に取得を試みた取得元だけ、間隔の起点にする
    storable = [r for r in rows if pg.can_store(ledger, r["store_id"], now)]
    prev = dict(state.get("snapshot") or {})
    sh.apply(history, [h for h in (ro.to_history_observation(r) for r in storable) if h], now=now)
    cur = sp.snapshot(history["entries"].values())
    events = sp.diff(prev, cur)
    groups = {k: [] for k in sp.KINDS}
    for e in history["entries"].values():
        s = sp.buy_state(e, now)
        groups[s["kind"]].append({"key": e["key"], "product_id": e.get("product_id"), "store_id": e.get("store_id"),
                                  "price": e.get("price"), **{k: s[k] for k in ("checked_at", "valid_until")}})
        if s.get("also_buy_now"):
            groups["buy_now"].append(groups["restocked"][-1])
    cands = list(profit_fn(now, history) if profit_fn else [])
    fresh, notified = sp.dedupe(state.get("notified") or {}, cands, now)
    return {"generated_at": now.isoformat(timespec="seconds"), "status": status, "skipped_by_interval": skipped,
            "stopped_sources": sorted(guarded.cut.cut), "groups": groups, "events": events, "candidates": fresh,
            "candidates_delivered": False, "_state": {"attempts": attempts, "snapshot": cur, "notified": notified}}


def main(fetch=None, now: datetime | None = None, ledger="load", catalog_path: Path | None = None, state_path: Path = STATE,
         out_path: Path = OUT, history_path: Path = HISTORY, profit: bool = False) -> int:
    import yaml
    from src.market import publication_guard as pg
    from src.market import stock_history as sh
    from src.tcg.models import now_jst
    real = fetch is None
    if real:
        from recheck_official import _fetch as fetch
    now = now or now_jst()
    ledger = pg.load_ledger() if ledger == "load" else ledger
    catalog = yaml.safe_load((catalog_path or ROOT / "config" / "retail_store_catalog.yaml").read_text(encoding="utf-8")) or {}
    history = sh.load(history_path)

    def profit_fn(n, h):
        import product_acquisition_status as pas
        return [c for c in pas.build(n, extra_stock=list(h["entries"].values())).get("purchase_candidates") or []]   # 今回取得した履歴も使う

    res = run(catalog, fetch, now, ledger, _load(state_path), history, profit_fn=profit_fn if profit else None,
              clock=now_jst if real else None)
    state = res.pop("_state")
    for p in (state_path, out_path, history_path):
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(state_path).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(out_path).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    sh.save(history_path, history)
    print(f"[stock_probe] {({k: len(v) for k, v in res['groups'].items() if v})} / 差 {len(res['events'])} 件 / 間隔で見送り {res['skipped_by_interval']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(profit="--profit" in sys.argv))
