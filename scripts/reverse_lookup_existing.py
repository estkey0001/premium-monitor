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


def _pd_sid(o: dict) -> str:
    """観測に source_id が無いとき、取得元の名前から台帳の取得元 ID に解決する（解決できなければ空 = 許可なし）。"""
    import yaml
    from src.collectors import buyback_rudeya_items as br
    name = str(o.get("source_name") or "")
    for sid, st in br.STORE_MASTER.items():
        if name and name in (st.get("name"), sid):
            return sid
    return ""


def run(root: Path, now: datetime, acquisition_rows: list | None = None, ledger=None) -> dict:
    """ledger: 公開許可台帳（None = 台帳なし = すべて許可なし）。利用許可は台帳だけで決める。"""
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
    from src.market import condition as cnd
    from src.market import permissions as perm
    registry = perm.load_registry(root)                    # 転売目的の仕入れ可否の台帳（OK は根拠つきで人が足したものだけ）
    from src.market import publication_guard as pg
    from src.market import product_discovery as _pd

    def permit(o):                                         # 買取観測の利用許可: 台帳の取得元（観測の source_id）が取得・内部利用を許可しているときだけ
        sid = o.get("source_id") or _pd_sid(o)
        return bool(sid) and pg.can_use_internally(ledger, sid, now)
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
        cur, cur_obs = None, []
        for o in npo:                                          # 現在の買取の観測（新品系・鮮度あり）。履歴の無い取得元は現在の1点として足す
            if (o.get("product_id") == pid and o.get("canonical_price_type") == "BUYBACK_CASH" and o.get("is_fresh") is True
                    and cnd.is_buyback_target(o.get("condition")) and o.get("is_exact_product_match") is True):
                bb.setdefault(o.get("source_name"), []).append({"at": o.get("observed_at"), "price": o.get("price")})
                if permit(o) and (cur is None or (o.get("price") or 0) > (cur.get("price") or 0)):
                    cur = o                                                       # 現在の観測として使うのは、許可された取得元のものだけ
                if permit(o):
                    cur_obs.append({"source_id": o.get("source_id") or _pd_sid(o)})
        out.append(rh.analyze_product(p, bb, retail, cur, acq.get(pid), total, now, resale_registry=registry, permit=permit,
                                      independent_operators=rh.count_operators(cur_obs)))
    def src_any(r, win, f):
        return any(f(v[win]) for v in r["sources"].values())
    flags = {
        "products_total": len(out),
        "reverse_lookup_products": sum(1 for r in out if r["current_buyback"]),
        "buyback_above_current_official": sum(1 for r in out if r["current_buyback"] and r["official_current"] and r["current_buyback"] > r["official_current"]),
        # 過去の定価超え: 実績（根拠 A・B かつ状態・型番が確認できた日）と、参考（C・D）・比較不可（E）を分けて数える
        "over_list_achievement_30d": sum(1 for r in out if r["any_over_list_30d"]),
        "over_list_achievement_90d": sum(1 for r in out if r["any_over_list_90d"]),
        "over_list_reference_or_not_comparable_30d": sum(1 for r in out if src_any(r, "over_list_30d", lambda w: w["reference_only"] or w["not_comparable"])),
        "over_list_reference_or_not_comparable_90d": sum(1 for r in out if src_any(r, "over_list_90d", lambda w: w["reference_only"] or w["not_comparable"])),
        "over_list_not_comparable_E_90d": sum(1 for r in out if src_any(r, "over_list_90d", lambda w: w["not_comparable"])),
        "same_period_price_compared_AB_90d": sum(1 for r in out if src_any(r, "over_list_90d", lambda w: w["compared_days_by_basis"]["A"] + w["compared_days_by_basis"]["B"] > 0)),
        "surge": sum(1 for r in out if r["any_surge"]),
        "lottery_or_restock_watch": sum(1 for r in out if r["status"] == "監視"),
        "narrowed": sum(1 for r in out if r["narrowed"]),
        # 旧: net_ge_*（参考利益・購入不能の商品を含んでいた）。実行可能な商品の閾値は funnel（executable_ge_*）、参考は reference_profit_ge_*
        "net_ge_5000": sum(1 for r in out if (r["estimated_profit"] or -10**9) >= 5000),
        "net_ge_10000": sum(1 for r in out if (r["estimated_profit"] or -10**9) >= 10000),
        "net_ge_30000": sum(1 for r in out if (r["estimated_profit"] or -10**9) >= 30000),
        "purchasable_now": sum(1 for r in out if r["purchasable_now"]),
        "profit_vanishes_after_revision": sum(1 for r in out if (r.get("future") or {}).get("profit_vanishes_after_revision")),
        "status": dict(Counter(r["status"] for r in out)),
        "funnel": rh.funnel(out),
    }
    return {"generated_at": now.isoformat(timespec="seconds"), "data_kind": "real_existing_data", "cost_basis": "configured_estimate",
            "est_costs_total": total, "assumptions": ["買取側の履歴の状態（新品・未開封）は記録が無い。現在の観測で確認できた分だけ新品系", "購入側の送料は0円と仮定（未確認）"],
            "flags": flags, "products": out}


def main() -> int:
    import argparse
    from src.market import publication_guard as pg
    from src.tcg.models import now_jst
    import product_acquisition_status as pas
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", help="評価日時（時刻つき ISO。変更前後の比較用）")
    a = ap.parse_args()
    now = datetime.fromisoformat(a.now) if a.now else now_jst()
    res = run(ROOT, now, pas.build(now)["rows"], ledger=pg.load_ledger())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["flags"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
