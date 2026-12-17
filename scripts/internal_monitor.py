#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内部監視（非公開）: 逆引き（reverse_lookup_existing）→ 取得の優先順位（watch_priority）→ 軽量確認（stock_probe）→ 通知候補。

1. 既存データで商品ごとに買取と公式価格を日付ごとに照合し、見積利益・仕入れ上限・区分を出す
2. 区分から商品ごとの取得間隔を決める（利益候補は短く、通常は長く、赤字・転売不可は取らない。polite の最短間隔 30 分を下回らない）
3. 販売店の価格・在庫を確認する（承認済みの取得元だけ。台帳が空なら何も取得しない）
4. 非公開の通知候補を作る（配信しない。cron・常駐には接続しない）
出力は `.private/internal_monitor.json` だけ（公開リポジトリに入れない）。

  python scripts/internal_monitor.py            # 取得を伴う（台帳で許可された取得元だけ）
  python scripts/internal_monitor.py --plan     # 計画だけ（取得しない）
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
OUT = ROOT / ".private" / "internal_monitor.json"


def run(now: datetime, *, acquisition_rows: list, fetch=None, catalog: dict | None = None, ledger="load", state: dict | None = None,
        history: dict | None = None, plan_only: bool = False, root: Path = ROOT, clock=None, market_candidates: dict | None = None) -> dict:
    import reverse_lookup_existing as rle
    import stock_probe as probe
    from src.market import publication_guard as pg
    from src.market import stock_history as sh
    from src.market import watch_priority as wp
    ledger = pg.load_ledger() if ledger == "load" else ledger
    analysis = rle.run(root, now, acquisition_rows)
    recs = analysis["products"]
    iv = wp.intervals(recs)
    out = {"generated_at": now.isoformat(timespec="seconds"), "data_kind": "real_existing_data", "flags": analysis["flags"],
           "plan": wp.plan(recs), "notification_candidates": [], "notify": False, "delivered": False}
    # 実行可能な候補（購入可能・新品系・信頼度基準）。購入可能でないものは入れない
    out["executable"] = [{k: r[k] for k in ("product_id", "name", "status", "current_buyback", "actual_buy_price", "net_estimated", "limits",
                                            "best_source", "independent_sources_fresh")} for r in recs if r["status"].startswith("実行可能")]
    # 市場から発見した未登録の候補（商品マスターには入れない。監視候補は人が確認してマスターに移すまで購入側の監視はしない）
    mc = (market_candidates or {}).get("candidates") or []
    out["market_candidates"] = [{k: c.get(k) for k in ("name", "status", "status_reason", "best_buyback", "net_estimated", "independent_sources")}
                                for c in mc]
    out["notification_candidates"] += [{"kind": "new_candidate", "name": c["name"], "net_estimated": c.get("net_estimated"), "notify": False}
                                       for c in mc if c.get("status") == "監視候補"]
    if plan_only or fetch is None or not catalog:
        out["probe"] = None
        return out
    res = probe.run(catalog, fetch, now, ledger, state or {}, history if history is not None else sh.empty(), product_intervals=iv, clock=clock,
                    profit_fn=lambda n, h: [])
    out["probe"] = {k: res[k] for k in ("status", "skipped_by_interval", "stopped_sources", "groups", "events")}
    out["_state"] = res["_state"]
    # 通知候補: 実行可能な候補と、軽量確認が見つけた在庫復活（配信しない）
    out["notification_candidates"] += [{"kind": "executable", **e, "notify": False} for e in out["executable"]] + \
        [{"kind": "restock", **e, "notify": False} for e in res["events"] if e.get("kind") == "restock"]
    return out


def main(argv=None) -> int:
    from src.tcg.models import now_jst
    import product_acquisition_status as pas
    argv = list(sys.argv[1:] if argv is None else argv)
    now = now_jst()
    fetch = None
    if "--plan" not in argv:
        from recheck_official import _fetch as fetch  # type: ignore
    import yaml
    catalog = yaml.safe_load((ROOT / "config" / "retail_store_catalog.yaml").read_text(encoding="utf-8")) or {}
    try:
        mkt = json.loads((ROOT / ".private" / "discovery" / "product_candidates_market.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        mkt = None
    res = run(now, acquisition_rows=pas.build(now)["rows"], market_candidates=mkt, fetch=fetch, catalog=catalog, plan_only="--plan" in argv,
              clock=now_jst if fetch else None)
    res.pop("_state", None)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[internal_monitor] 計画 {len(res['plan'])} 件 / 実行可能 {len(res['executable'])} 件 / 通知候補 {len(res['notification_candidates'])} 件（配信しない）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
