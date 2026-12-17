# -*- coding: utf-8 -*-
"""既存の価格履歴（買取・公式）から、利益候補を逆引きする（ネットワークに出ない純粋な関数。内部分析専用）。

守ること:
- 日付ごとに照合する。過去の高い買取価格と、現在の低い（または別の日の）仕入れ価格を組み合わせない
  （「その日の買取」と「その日時点の公式価格」だけを比べる）
- 観測日数が足りない（既定 3 日未満）窓は、中央値・推移を計算しない（推測で補わない）
- 発売時定価（商品マスターの定価）と現行価格（公式の履歴の最新）を区別する
- 履歴の買取には状態（新品・未開封）の記録が無い。現在の観測（NPO）で状態が確認できたものだけを、新品系として扱う
- 購入可能（実行可能）にできるのは、購入側の実測（在庫・価格・条件）がそろい、転売目的の仕入れが禁止されていない経路だけ
- 経費は見積（設定値）。全経費が確認済みかは別に表示する
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta

from src.market import price_timeline as pt

MIN_DAYS = 3                                    # 窓の統計に必要な観測日数
SURGE_RATIO = 1.10                              # 直近の価格が、それ以前（8〜30日前）の中央値より10%以上高い
NARROW_RATIO = 0.5                              # 価格差が以前の半分未満に縮小
TIERS = ((30000, 0.80, "S"), (10000, 0.70, "A"), (5000, 0.0, "B"))
TARGETS = (0, 5000, 10000, 30000)
# 観測の信頼度（high / medium / low の段階）を、基準の数値（S 0.80・A 0.70）に対応づける。数値の信頼度が付いた観測はそのまま使う
CONFIDENCE_SCORE = {"high": 0.85, "medium": 0.70, "low": 0.50}
# 転売目的の仕入れ可否（購入経路の規約。UNKNOWN は「可」ではない）。規約の再調査（2026-12-17）による
RESALE_SOURCING = {"store.canon.jp": "NG", "sony.jp": "NG", "store.sony.jp": "NG", "nij.nikon.com": "UNKNOWN"}


def _day(v) -> date | None:
    s = str(v or "")[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def daily(points: list) -> dict:
    """{日付: その日の最後の価格}。価格が正でない・日付が読めない点は捨てる。"""
    out = {}
    for p in sorted((p for p in points or [] if isinstance(p, dict)), key=lambda p: str(p.get("at"))):
        d, pr = _day(p.get("at")), p.get("price")
        if d is not None and isinstance(pr, (int, float)) and not isinstance(pr, bool) and pr > 0:
            out[d] = int(pr)
    return out


def window(dm: dict, today: date, days: int) -> dict:
    vals = [v for d, v in dm.items() if today - timedelta(days=days) < d <= today]
    n = len(vals)
    base = {"days": days, "observed_days": n, "sufficient": n >= MIN_DAYS}
    if n == 0:
        return {**base, "min": None, "median": None, "max": None}
    if n < MIN_DAYS:                              # 観測が足りない窓は中央値を出さない（最小・最大も参考値）
        return {**base, "min": min(vals), "median": None, "max": max(vals)}
    return {**base, "min": min(vals), "median": int(statistics.median(vals)), "max": max(vals)}


def official_asof(retail: dict, msrp, d: date):
    """その日時点の公式価格と根拠。公式の履歴にその日以前の点が無いときは発売時定価（商品マスター）で、根拠を分ける。"""
    prior = [x for x in retail if x <= d]
    if prior:
        return retail[max(prior)], "official_history"
    if isinstance(msrp, (int, float)) and msrp > 0:
        return int(msrp), "current_only"        # 商品マスターの retail_price は現在の公式価格（発売時定価ではない）
    return None, "none"


def over_list_days(bb: dict, retail: dict, msrp, today: date, days: int) -> list:
    out = []
    for d in sorted(bb):
        if today - timedelta(days=days) < d <= today:
            off, basis = official_asof(retail, msrp, d)
            if off is not None and bb[d] > off:
                out.append({"date": d.isoformat(), "buyback": bb[d], "official": off, "basis": basis, "gap": bb[d] - off})
    return out


def surge(bb: dict, today: date) -> dict | None:
    recent = [v for d, v in bb.items() if today - timedelta(days=3) < d <= today]
    prior = [v for d, v in bb.items() if today - timedelta(days=30) < d <= today - timedelta(days=7)]
    if not recent or len(prior) < MIN_DAYS:
        return None
    base = statistics.median(prior)
    cur = max(recent)
    return {"current": cur, "prior_median_8_30d": int(base), "ratio": round(cur / base, 3)} if cur >= base * SURGE_RATIO else None


def gap_trend(bb: dict, retail: dict, msrp, today: date) -> dict | None:
    """現在の価格差（その日の買取 − その日時点の公式）と、14〜30日前の価格差の平均。縮小しているか。"""
    def gap(d):
        off, _ = official_asof(retail, msrp, d)
        return None if off is None else bb[d] - off
    if not bb:
        return None
    last = max(bb)
    cur = gap(last)
    old = [g for d in bb if today - timedelta(days=30) < d <= today - timedelta(days=14) and (g := gap(d)) is not None]
    if cur is None or len(old) < MIN_DAYS:
        return None
    base = statistics.mean(old)
    return {"current_gap": cur, "gap_14_30d_mean": int(base), "narrowed": base > 0 and cur < base * NARROW_RATIO}


def limits(sell, costs_total) -> dict:
    """損益分岐の仕入れ価格と、目標利益ごとの仕入れ上限。経費が不明なら None。"""
    if not sell or costs_total is None:
        return {f"max_buy_for_{t}": None for t in TARGETS}
    return {f"max_buy_for_{t}": int(sell - costs_total - t) for t in TARGETS}


def tier(net, confidence) -> str:
    if net is None:
        return "none"
    for floor, conf, t in TIERS:
        if net >= floor and (confidence or 0) >= conf:
            return t
    return "below"


def resale_status(url_or_domain: str) -> str:
    s = str(url_or_domain or "")
    for dom, st in RESALE_SOURCING.items():
        if dom in s:
            return st
    return "UNKNOWN"


def analyze_product(p: dict, bb_series: dict, retail_pts: list, current_sell: dict | None, acquisition: dict | None,
                    costs_total, now: datetime, history_comparable=None) -> dict:
    """1商品の逆引き。bb_series: {取得元: 点の一覧}（取得元ごとに別。混ぜない）。current_sell: NPO の現在の買取観測（状態確認済み）。"""
    today = now.date()
    retail = daily(retail_pts)
    msrp = p.get("retail_price")
    per_source = {}
    for src, pts in (bb_series or {}).items():
        dm = daily(pts)
        if not dm:
            continue
        per_source[src] = {"last_date": max(dm).isoformat(), "last_price": dm[max(dm)],
                           "windows": {str(w): window(dm, today, w) for w in (7, 30, 90)},
                           "over_list_30d": pt.classify_over_list(p, dm, retail, today, 30, comparable=history_comparable or (lambda d: False)),
                           "over_list_90d": pt.classify_over_list(p, dm, retail, today, 90, comparable=history_comparable or (lambda d: False)),
                           "surge": surge(dm, today), "gap_trend": gap_trend(dm, retail, msrp, today), "_dm": dm}
    fresh = {s: v for s, v in per_source.items() if (today - date.fromisoformat(v["last_date"])).days <= 3}
    best_src = max(fresh, key=lambda s: fresh[s]["last_price"]) if fresh else None
    sell = fresh[best_src]["last_price"] if best_src else None
    cur_official = retail[max(retail)] if retail else None
    official_basis = "official_history" if retail else ("config_msrp" if msrp else "none")
    official = cur_official if cur_official else (int(msrp) if msrp else None)
    net_est = (sell - official - costs_total) if (sell and official and costs_total is not None) else None
    raw = (current_sell or {}).get("confidence")
    conf = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) else CONFIDENCE_SCORE.get(str(raw))
    cond_ok = bool(current_sell) and str(current_sell.get("condition") or "").startswith(("new", "未開封"))
    acq = acquisition or {}
    buy = (acq.get("buy") or {})
    purchasable = bool(acq.get("buy_now"))
    resale = resale_status(buy.get("source_url") or buy.get("store"))
    rec = {"product_id": p["id"], "name": p.get("name"), "category": p.get("genre"),
           "msrp_config": msrp, "official_current": cur_official, "official_basis": official_basis,
           "sources": {s: {k: v for k, v in d.items() if k != "_dm"} for s, d in per_source.items()},
           "best_source": best_src, "current_buyback": sell, "independent_sources_fresh": len(fresh),
           "buyback_condition_confirmed": cond_ok, "confidence": conf, "confidence_label": raw if isinstance(raw, str) else None,
           "est_costs_total": costs_total, "net_estimated": net_est, "tier_by_net": tier(net_est, conf),
           "limits": limits(sell, costs_total), "purchasable_now": purchasable, "resale_sourcing": resale,
           "actual_buy_price": buy.get("price") if purchasable else None,
           "any_over_list_30d": any(v["over_list_30d"]["achievement"] for v in per_source.values()),
           "any_over_list_90d": any(v["over_list_90d"]["achievement"] for v in per_source.values()),
           "ref_over_list_30d": any(v["over_list_30d"]["reference_only"] or v["over_list_30d"]["not_comparable"] for v in per_source.values()),
           "ref_over_list_90d": any(v["over_list_90d"]["reference_only"] or v["over_list_90d"]["not_comparable"] for v in per_source.values()),
           "price_kinds": pt.price_kinds(p, today), "future": pt.scenarios(sell, p, costs_total, today),
           "any_surge": any(v["surge"] for v in per_source.values()),
           "narrowed": any((v["gap_trend"] or {}).get("narrowed") for v in per_source.values()),
           "availability": (acq.get("diagnostics") or {}).get("availability") or "", "acq_class": acq.get("class")}
    rec["status"], rec["status_reason"] = classify(rec)
    return rec


def classify(r: dict) -> tuple[str, str]:
    """実行可能 / 監視 / 参考 / 除外。購入可能でない商品を、S・A・B の実行可能に入れない。"""
    net = r.get("net_estimated")
    if r.get("current_buyback") is None:
        return "除外", "買取価格が古い・観測なし"
    if net is None:
        return "参考", "公式価格または経費が不明"
    if net < 0:
        return "除外", "赤字"
    if r.get("resale_sourcing") == "NG" and r.get("purchasable_now"):
        return "除外", "転売目的の仕入れ不可の経路"
    t = r.get("tier_by_net")
    if r.get("purchasable_now") and r.get("buyback_condition_confirmed") and r.get("resale_sourcing") != "NG" and t in ("S", "A", "B"):
        return "実行可能" + t, "購入可能・新品系の買取・信頼度基準を満たす"
    if str(r.get("availability") or "").startswith(("LOTTERY", "PREORDER")) or r.get("acq_class") == "B":
        return "監視", "抽選・予約・再入荷待ち"
    return "参考", "購入条件または買取条件が未確認" if net >= 0 else "除外"
