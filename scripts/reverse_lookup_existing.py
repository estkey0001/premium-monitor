#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""既存データ（商品マスター・価格履歴・買取の現在の観測・購入側の取得状況）による逆引き（内部分析専用。公開しない）。

出力は `.private/reverse_lookup_existing.json`（git 管理外）。価格を含むので公開リポジトリに入れない。
  python scripts/reverse_lookup_existing.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
OUT = ROOT / ".private" / "reverse_lookup_existing.json"


def _load(rel: str, root: Path = ROOT):
    try:
        return json.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run(root: Path, now: datetime, acquisition_rows: list | None = None) -> dict:
    import yaml

    from src.market import profit_classes as pc
    from src.market import reverse_history as rh
    from src.models.beginner_deal import DEFAULT_COSTS
    products = (yaml.safe_load((root / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    series = (_load("exports/price_history/latest.json", root).get("series") or {})
    npo = [o for o in _load("exports/normalized_price_observations/latest.json", root).get("observations") or [] if isinstance(o, dict)]
    acq = {r["product_id"]: r for r in acquisition_rows or []}
    costs = pc.build_costs(buy_shipping=0, buy_shipping_basis="assumed_zero_unverified", defaults=DEFAULT_COSTS)
    total = pc.costs_total(costs)
    out = []
    for p in products:
        pid = p["id"]
        bb, retail = {}, []
        for k, s in series.items():
            if s.get("product_id") != pid:
                continue
            if s.get("kind") == "buyback":
                bb.setdefault(s.get("source"), []).extend(s.get("points") or [])
            elif s.get("kind") == "retail":
                retail = s.get("points") or []
        cur = None
        for o in npo:                                          # 現在の買取の観測（新品系・鮮度あり）。履歴の無い取得元は現在の1点として足す
            if (o.get("product_id") == pid and o.get("canonical_price_type") == "BUYBACK_CASH" and o.get("is_fresh") is True
                    and str(o.get("condition") or "").startswith("new") and o.get("is_exact_product_match") is True):
                bb.setdefault(o.get("source_name"), []).append({"at": o.get("observed_at"), "price": o.get("price")})
                if cur is None or (o.get("price") or 0) > (cur.get("price") or 0):
                    cur = o
        out.append(rh.analyze_product(p, bb, retail, cur, acq.get(pid), total, now))
    flags = {
        "reverse_lookup_products": sum(1 for r in out if r["current_buyback"]),
        "buyback_above_current_official": sum(1 for r in out if r["current_buyback"] and (r["official_current"] or r["msrp_config"]) and r["current_buyback"] > (r["official_current"] or r["msrp_config"])),
        "over_list_30d": sum(1 for r in out if r["any_over_list_30d"]),
        "over_list_90d": sum(1 for r in out if r["any_over_list_90d"]),
        "surge": sum(1 for r in out if r["any_surge"]),
        "resale_profit_ref_ge_5000": sum(1 for r in out if (r["net_estimated"] or -1) >= 5000),
        "lottery_or_restock_watch": sum(1 for r in out if r["status"] == "監視"),
        "narrowed": sum(1 for r in out if r["narrowed"]),
        "net_ge_5000": sum(1 for r in out if (r["net_estimated"] or -10**9) >= 5000),
        "net_ge_10000": sum(1 for r in out if (r["net_estimated"] or -10**9) >= 10000),
        "net_ge_30000": sum(1 for r in out if (r["net_estimated"] or -10**9) >= 30000),
        "purchasable_now": sum(1 for r in out if r["purchasable_now"]),
        "status": dict(Counter(r["status"] for r in out)),
    }
    return {"generated_at": now.isoformat(timespec="seconds"), "data_kind": "real_existing_data", "cost_basis": "configured_estimate",
            "est_costs_total": total, "assumptions": ["買取側の履歴の状態（新品・未開封）は記録が無い。現在の観測で確認できた分だけ新品系", "購入側の送料は0円と仮定（未確認）"],
            "flags": flags, "products": out}


def main() -> int:
    from src.tcg.models import now_jst
    import product_acquisition_status as pas
    now = now_jst()
    res = run(ROOT, now, pas.build(now)["rows"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["flags"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
