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


OFFICIAL_LIST_SOURCES = frozenset({"メーカー公式/定価"})     # 履歴のうち、取得元の許可を要しない定価（メーカーの公式定価。第三者の価格ではない）


def _name_to_id(npo: list) -> dict:
    """取得元の名前 → 取得元 ID。現在の観測が名前と ID の両方を持ち、名前に対して ID が 1 つに決まるものだけ（曖昧・不明は含めない）。"""
    m: dict = {}
    for o in npo:
        n, i = o.get("source_name"), o.get("source_id")
        if n and i:
            m.setdefault(str(n), set()).add(str(i))
    return {n: next(iter(ids)) for n, ids in m.items() if len(ids) == 1}


def _official_point_ok(pt, ledger) -> bool:
    """公式定価の履歴の 1 点を、公式価格として採用してよいか。観測日時・価格・公式 URL（https）があり、URL が台帳に載る第三者の取得元のドメインでないこと。
    商品マスターの定価と同額かどうかは根拠にしない（価格改定前の履歴・第三者の同額の価格・表示名だけの偽装を、公式として扱わないため）。"""
    from urllib.parse import urlparse
    if not isinstance(pt, dict) or not pt.get("at") or not isinstance(pt.get("price"), (int, float)) or isinstance(pt.get("price"), bool) or pt["price"] <= 0:
        return False
    u = str(pt.get("url") or "")
    host = (urlparse(u).hostname or "").lower() if u.startswith("https://") else ""
    if not host:
        return False
    third = {str(d).lower() for src in ((ledger or {}).get("sources") or []) if isinstance(src, dict) for d in (src.get("official_domains") or [])}
    return not any(host == d or host.endswith("." + d) for d in third)


def run(root: Path, now: datetime, acquisition_rows: list | None = None, ledger=None, storage_only: bool = False, storage_rows: list | None = None) -> dict:
    """ledger: 公開許可台帳（None = 台帳なし = すべて許可なし）。利用許可は台帳だけで決める。
    storage_only=True: 保存を許可された取得元の入力だけから再生成する（保存する出力はこの結果から作る。内部利用だけ許可の取得元の価格は、計算にも集計にも入れない）。
    storage_rows: 保存用の購入側の行（product_acquisition_status.build(storage_only=True) の結果）。渡されなければ、渡された行から保存を許可されていない購入側・買取側を外して作る（別の店舗への置き換えはしない）。
    内部の結果には、保存用の結果（storage_view）を添える。"""
    import yaml

    from src.market import profit_classes as pc
    from src.market import reverse_history as rh
    from src.models.beginner_deal import DEFAULT_COSTS
    products = (yaml.safe_load((root / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    series = (_load("exports/price_history/latest.json", root).get("series") or {})
    npo = [o for o in _load("exports/normalized_price_observations/latest.json", root).get("observations") or [] if isinstance(o, dict)]
    from src.market import publication_guard as _pg

    def _stor_ok(sid) -> bool:
        return bool(sid) and bool(_pg.can_use_internally(ledger, str(sid), now)) and bool(_pg.can_store(ledger, str(sid), now))

    def _storage_filter(r: dict) -> dict:           # 保存用の購入側の行を渡されなかったとき: 購入側・買取側のどちらかが保存不可・識別不能なら、その行の価格と利益は算出しない
        buy, sell = r.get("buy") or {}, r.get("sell") or {}
        if (buy and not _stor_ok(buy.get("store_id") or buy.get("channel"))) or (sell and not _stor_ok(sell.get("source_id"))):
            return {**{k: v for k, v in r.items() if k not in ("buy", "sell", "net_profit", "theoretical")}, "buy": {}, "sell": {}, "buy_now": False, "net_profit": None, "class": "X"}
        return r
    if storage_only:
        acq = {r["product_id"]: r for r in (storage_rows if storage_rows is not None else [_storage_filter(x) for x in acquisition_rows or []])}
    else:
        acq = {r["product_id"]: r for r in acquisition_rows or []}
    costs = pc.build_costs(buy_shipping=0, buy_shipping_basis="assumed_zero_unverified", defaults=DEFAULT_COSTS)
    total = pc.costs_total(costs)
    from src.market import condition as cnd
    from src.market import permissions as perm
    registry = perm.load_registry(root)                    # 転売目的の仕入れ可否の台帳（OK は根拠つきで人が足したものだけ）
    from src.market import publication_guard as pg
    from src.market import product_discovery as _pd

    name_id = _name_to_id(npo)
    excl: Counter = Counter()                                   # 許可の範囲で記録する、利用しなかった件数（価格は含めない）
    unstorable_used: set = set()

    def sid_of(name=None, obs=None):
        return str((obs or {}).get("source_id") or name_id.get(str(name if name is not None else (obs or {}).get("source_name")), "") or "")

    def allowed_id(sid: str) -> bool:
        return bool(sid) and bool(pg.can_use_internally(ledger, sid, now)) and (not storage_only or bool(pg.can_store(ledger, sid, now)))

    def permit(o):                                         # 現在の観測の利用許可: 台帳の取得元が取得・内部利用を許可しているときだけ
        return allowed_id(sid_of(obs=o))

    def use_series(source_name) -> str:                    # 履歴の取得元。許可された取得元の ID を返す（使えなければ空。理由を数える）
        sid = sid_of(name=source_name)
        if not sid:
            excl["source_unidentified"] += 1
            return ""
        if not allowed_id(sid):
            excl["not_permitted"] += 1
            return ""
        if not pg.can_store(ledger, sid, now):
            unstorable_used.add(sid)
        return sid
    out = []
    for p in products:
        pid = p["id"]
        bb, retail = {}, []
        used_sids: set = set()
        for k, s in series.items():
            if s.get("product_id") != pid:
                continue
            if s.get("kind") == "buyback":
                if use_series(s.get("source")):                          # 許可された取得元の履歴だけ（取得元を識別できない・許可のない履歴は使わない）
                    bb.setdefault(s.get("source"), []).extend(s.get("points") or [])
                    used_sids.add(sid_of(name=s.get("source")))
            elif s.get("kind") == "retail":
                if s.get("source") in OFFICIAL_LIST_SOURCES:                    # 例外: 点ごとに根拠（観測日時・公式 URL）がある公式定価の履歴だけ。価格が商品マスターと同じことは根拠にしない
                    retail = [x for x in (s.get("points") or []) if _official_point_ok(x, ledger)]
                    excl["official_point_unverified"] += len(s.get("points") or []) - len(retail)
                elif use_series(s.get("source")):                               # 購入側の履歴も、使った取得元として追跡する（保存許可の判定に含める）
                    retail = s.get("points") or []
                    used_sids.add(sid_of(name=s.get("source")))
        cur, cur_obs = None, []
        for o in npo:                                          # 現在の買取の観測（新品系・鮮度あり）。履歴の無い取得元は現在の1点として足す
            if (o.get("product_id") == pid and o.get("canonical_price_type") == "BUYBACK_CASH" and o.get("is_fresh") is True
                    and cnd.is_buyback_target(o.get("condition")) and o.get("is_exact_product_match") is True):
                sid = sid_of(obs=o)
                if not sid:
                    excl["source_unidentified"] += 1
                    continue
                if not allowed_id(sid):
                    excl["not_permitted"] += 1
                    continue                                                      # 許可のない取得元の観測は、履歴にも現在の観測にも足さない
                if not pg.can_store(ledger, sid, now):
                    unstorable_used.add(sid)
                used_sids.add(sid)
                bb.setdefault(o.get("source_name"), []).append({"at": o.get("observed_at"), "price": o.get("price")})
                if cur is None or (o.get("price") or 0) > (cur.get("price") or 0):
                    cur = o
                cur_obs.append({"source_id": sid})
        rec = rh.analyze_product(p, bb, retail, cur, acq.get(pid), total, now, resale_registry=registry, permit=permit,
                                 independent_operators=rh.count_operators(cur_obs))
        ab = (acq.get(pid) or {}).get("buy") or {}
        if ab.get("price") and not storage_only:                                  # 購入側の取得元（採用した購入価格の店）も、保存許可の判定に含める。識別できなければ保存不可とみなす
            bsid = str(ab.get("store_id") or ab.get("channel") or "")
            used_sids.add(bsid if bsid else "__unidentified_buy_source__")
        rec["uses_unstorable"] = any(not pg.can_store(ledger, x, now) for x in used_sids)    # 保存が許可されていない取得元の価格を使った記録（保存する出力では価格を外す）
        out.append(rec)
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
        "permission_excluded": dict(excl),
    }
    res = {"generated_at": now.isoformat(timespec="seconds"), "data_kind": "real_existing_data", "cost_basis": "configured_estimate",
           "est_costs_total": total, "assumptions": ["買取側の履歴の状態（新品・未開封）は記録が無い。現在の観測で確認できた分だけ新品系", "購入側の送料は0円と仮定（未確認）"],
           "flags": flags, "permission_excluded": dict(excl), "products": out}
    if not storage_only:                                                          # 保存する出力・標準出力は、保存を許可された入力だけから再生成したこの結果から作る
        sv = run(root, now, acquisition_rows, ledger=ledger, storage_only=True, storage_rows=storage_rows)
        res["storage_view"] = {"products": sv["products"], "flags": sv["flags"], "permission_excluded": sv["permission_excluded"]}
    return res


def persistable(res: dict, ledger=None, now: datetime | None = None) -> dict:
    """保存する（永続化する・標準出力へ出す）出力。商品行・集計の旗・除外件数とも、保存を許可された入力だけから再生成した結果（storage_view）に置き換える。
    内部利用だけ許可の取得元の価格は、最高値・価格差・利益額別の件数・監視状態・優先順位のどれにも影響しない（項目を消すだけではなく、再計算した値）。"""
    import copy
    out = copy.deepcopy(res)
    view = out.pop("storage_view", None)
    if view is None:                                                              # 再生成の結果が無い呼び出しは、安全側に倒して価格・派生値をすべて外す
        out["products"] = [{"product_id": r.get("product_id"), "name": r.get("name"), "status": "非公開（保存用の再計算なし）"} for r in out.get("products", [])]
        out.pop("flags", None)
        out.pop("permission_excluded", None)
        return out
    out["products"], out["flags"], out["permission_excluded"] = view["products"], view["flags"], view["permission_excluded"]
    return out


def main(argv=None, *, root: Path = ROOT, ledger="load", rows=None, storage_rows=None, out: Path | None = None) -> int:
    import argparse
    from src.market import publication_guard as pg
    from src.tcg.models import now_jst
    import product_acquisition_status as pas
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", help="評価日時（時刻つき ISO。変更前後の比較用）")
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now) if a.now else now_jst()
    led = pg.load_ledger() if ledger == "load" else ledger
    if rows is None:
        rows = pas.build(now, ledger=led)["rows"]
        storage_rows = pas.build(now, ledger=led, storage_only=True)["rows"] if storage_rows is None else storage_rows
    res = run(root, now, rows, ledger=led, storage_rows=storage_rows)
    pr = persistable(res, led, now)
    dest = out or OUT
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(pr, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(pr["flags"], ensure_ascii=False))                           # 標準出力も保存と同じ方針（保存用に再計算した旗だけ）
    return 0


if __name__ == "__main__":
    sys.exit(main())
