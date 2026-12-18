#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""市場からの新商品・利益候補の発見（非公開）。出力は `.private/discovery/product_candidates_market.json`（git 管理外）。

  python scripts/discover_products.py            # 台帳で許可された取得元・人が確認済みの発表元だけを取得する
  python scripts/discover_products.py --offline  # 取得しない（前回の候補の再評価だけ）

取得元が 1 つも承認されていないときは何も取得せず、その旨を出す（承認は人。AI は台帳・enabled を変えない）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
OUT = ROOT / ".private" / "discovery" / "product_candidates_market.json"


def run(now, *, root: Path = ROOT, ledger="load", fetch=None, state: dict | None = None, offline: bool = False) -> dict:
    import yaml

    from src.collectors import buyback_rudeya_items as rudeya
    from src.discovery.engine import fetch as dfetch
    from src.discovery.engine import frontier
    from src.market import product_discovery as pd
    from src.market import profit_classes as pc
    from src.market import publication_guard as pg
    from src.models.beginner_deal import DEFAULT_COSTS
    ledger = pg.load_ledger() if ledger == "load" else ledger
    products = (yaml.safe_load((root / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    cand_yaml = yaml.safe_load((root / "config" / "product_master_candidates.yaml").read_text(encoding="utf-8")) or {}
    idx, refs = pd.master_index(products), pd.official_refs(cand_yaml)
    total = pc.costs_total(pc.build_costs(buy_shipping=0, buy_shipping_basis="assumed_zero_unverified", defaults=DEFAULT_COSTS))
    items, report = [], {"sources": {}, "fetched": 0}
    if not offline and fetch is not None:
        r = rudeya.fetch_shop(fetch=fetch, now=now, ledger=ledger)
        report["sources"][rudeya.SOURCE_ID] = r.get("error") or "ok"
        items += pd.from_rudeya(r["observations"])
        report["fetched"] += 1 if r["ok"] else 0
        sources, skipped = frontier.load_config(root / "config" / "product_discovery_sources.yaml")
        report["feeds_skipped"] = {s["id"]: s["reason"] for s in skipped}
        if sources:
            fr = frontier.discover(sources, (state or {}).get("frontier") or {}, dfetch.Fetcher(fetch, max_total=dfetch.FRONTIER_MAX_TOTAL,
                                   max_per_host=dfetch.FRONTIER_MAX_PER_HOST), now=now, bootstrap=True)
            items += pd.from_leads(fr.leads)
            report["feeds_failed"] = fr.failed
    storable = lambda sid: bool(pg.can_store(ledger, sid, now))                    # noqa: E731  台帳が無い・取得元が未登録・失効は、すべて False
    allowed = lambda sid: bool(pg.can_use_internally(ledger, sid, now))            # noqa: E731
    found = pd.discover(items, idx, refs, now, costs_total=total, storable=storable, allowed=allowed)
    # 公式価格を人が確認済みで、買取がまだ観測できていない未登録商品も候補に載せる（買取の観測を待つ）
    seen_lines = {c["line_key"] for c in found["candidates"]}
    for k, ref in refs.items():
        if k not in idx["line"] and k not in seen_lines:
            found["candidates"].append({"key": "line:" + k, "line_key": k, "name": ref["name"], "model_numbers": [], "status": "参考",
                                        "status_reason": "公式価格は確認済み。買取価格の観測がまだ無い（取得元の承認待ち）", "official_reference": ref,
                                        "best_buyback": None, "net_estimated": None, "independent_sources": 0, "tier_if_purchasable": "none",
                                        "purchasable_now": None, "executable": False, "registered_in_master": False, "buybacks": {}})
    merged = pd.merge_state((state or {}).get("candidates") or {}, found, now, refs=refs, costs_total=total, storable=storable, allowed=allowed)
    merged["report"] = {**report, "known_skipped": found["known_skipped"], "stale_skipped": found["stale_skipped"], "suppressed_rows": found["suppressed_rows"]}
    return merged


def main(argv=None) -> int:
    from src.tcg.models import now_jst
    argv = list(sys.argv[1:] if argv is None else argv)
    fetch = None
    if "--offline" not in argv:
        from recheck_official import _fetch as fetch  # type: ignore
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prev = {}
    res = run(now_jst(), fetch=fetch, state={"candidates": prev}, offline="--offline" in argv)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(f"[discover_products] 候補 {len(res['candidates'])} 件 {dict(Counter(c['status'] for c in res['candidates']))} / 発表 {len(res['announcements'])} 件 / 取得できた取得元 {res['report']['fetched']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
