#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""商品別の取得状況の集計（読み取り専用）。

CI の生成物（exports/・data/・config/）だけを読み、何も書き換えない（--json / --md を指定したときだけ、
指定されたパスに結果を書く）。判定をやり直さない: 確定の売値は normalized_prices.confirmed_sell_keys、
利益の判定と純利益は opportunity_diagnostics（opportunity.eligibility / actionability）の結果をそのまま使う。

各商品について、定価・購入できる価格・在庫・新品買取・中古買取・参考価格・取得店舗数・鮮度・不足している情報・
取得失敗の理由を並べ、カテゴリ別に「何件取れているか」を数える。

混ぜないもの:
  - 公式の定価（RETAIL）と、実際に購入できる価格（在庫の確認がある販売価格）
  - 新品の買取・中古の買取・参考価格（上限の目安）・販売中の価格・成約価格
  - 0円 / 未取得 / 未掲載 / 遮断 / 未試行 / 価格不明（取得できなかった理由の種類）
鮮度の区分は 24時間以内 / 72時間以内 / 7日以内 / 14日以内 / 期限切れ / 日時なし。
14日以内でも「今も取引できる価格」とは判断しない（購入できる価格は在庫の確認時刻で見る）。

使い方:
  python scripts/product_acquisition_status.py                       # 集計を JSON で表示
  python scripts/product_acquisition_status.py --md OUT.md --json OUT.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

JST = timezone(timedelta(hours=9))

CATEGORIES = (("camera", "カメラ"), ("iphone", "iPhone"), ("game_console", "ゲーム機"))
BUCKETS = ("24h", "72h", "7d", "14d", "expired", "no_timestamp")
BUCKET_LABEL = {"24h": "24時間以内", "72h": "72時間以内", "7d": "7日以内", "14d": "14日以内",
                "expired": "期限切れ", "no_timestamp": "日時なし"}
# 診断（opportunity_diagnostics）の理由のうち、利益計算の材料が足りないことを表すもの
MISSING_REASONS = {
    "no_buy_price": "仕入れ価格なし", "unverified_buy_price": "仕入れ価格が未確認（定価の確認日なし・参考値）",
    "no_sell_price": "買取価格なし", "stale_buyback": "買取価格が古い", "unknown_type": "価格の種類が不明",
    "no_sold_period": "成約の期間なし", "insufficient_sold_samples": "成約の件数不足",
    "invalid_identity": "商品の同一性が未確認", "missing_costs": "諸経費（送料・手数料）が不明",
}


def _load(rel: str):
    try:
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _dt(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=JST)


def freshness_bucket(observed_at, now: datetime) -> str:
    """取得日時から鮮度の区分を返す。日時が読めなければ no_timestamp（未来の日時も信用しない）。"""
    d = _dt(observed_at)
    if d is None or d > now + timedelta(minutes=5):
        return "no_timestamp"
    age = now - d
    if age <= timedelta(hours=24):
        return "24h"
    if age <= timedelta(hours=72):
        return "72h"
    if age <= timedelta(days=7):
        return "7d"
    if age <= timedelta(days=14):
        return "14d"
    return "expired"


def _domain(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    parts = host.split(".")
    return ".".join(parts[-3:] if len(parts) >= 3 and parts[-2] in ("co", "or", "ne", "ac") else parts[-2:]) or ""


def _cond_family(c: str) -> str:
    c = str(c or "").lower()
    if c.startswith("new"):
        return "new"
    if c.startswith("used") or "中古" in c:
        return "used"
    return "unknown"


def _money(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return int(n) if n > 0 else None


def _camera_failures() -> dict:
    """カメラの買取コレクターの失敗理由を商品ごとに集める（遮断・未試行・未掲載・価格不明を区別）。"""
    d = _load("exports/camera_buyback_status.json")
    out = defaultdict(list)
    for r in d.get("detail") or []:
        if not isinstance(r, dict) or r.get("status") == "OK":
            continue
        out["prod_" + str(r.get("product_alias"))].append(
            {"shop": r.get("shop_id"), "reason": r.get("reason") or "unknown"})
    return out


def _unattempted_reason(reason: str) -> str:
    return {"site_blocked": "遮断", "rate_limited_429": "遮断(429)", "http_403": "遮断(403)",
            "robots_disallowed": "robots で禁止", "robots_unreachable": "robots 取得不可",
            "product_not_listed": "未掲載", "price_not_found": "価格不明", "page_not_found": "ページなし",
            "search_route_not_found": "検索経路なし"}.get(reason, reason)


def build(now: datetime | None = None) -> dict:
    """集計を作る（読むだけ）。"""
    import yaml
    from src.market import normalized_prices as npx

    now = now or datetime.now(JST)
    products = (yaml.safe_load((ROOT / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    diag = _load("exports/opportunity_diagnostics/latest.json")
    npo = _load("exports/normalized_price_observations/latest.json")
    obs = [o for o in npo.get("observations") or [] if isinstance(o, dict)]
    stock = [e for e in (_load("exports/stock_history/latest.json").get("entries") or {}).values() if isinstance(e, dict)]
    camera_fail = _camera_failures()

    retail = {p["product_id"]: p for p in (diag.get("retail_prices") or {}).get("products") or [] if isinstance(p, dict)}
    cand = {c["product_id"]: c for c in diag.get("candidates") or [] if isinstance(c, dict)}
    act = {a["product_id"]: a for a in (diag.get("actionability") or {}).get("products") or [] if isinstance(a, dict)}
    # 診断の candidates は「確定しなかった候補」だけ。確定した商品（利益あり・行動の可否は別）は actionability 側にいる
    eligible_ids = {pid for pid, a in act.items() if a.get("confirmed")} | {pid for pid, c in cand.items() if not c.get("reasons")}
    confirmed_keys = npx.confirmed_sell_keys(obs)
    confirmed_by_pid = defaultdict(set)
    for pid, shop, price in confirmed_keys:
        confirmed_by_pid[pid].add((shop, price))

    rows = []
    for p in products:
        pid = p["id"]
        mine = [o for o in obs if o.get("product_id") == pid]
        # 買取（売る側）。価格が正のものだけ「取得できた」。0円は取得失敗として別に数える
        bb = [o for o in mine if o.get("canonical_price_type") == "BUYBACK_CASH"]
        bb_ok = [o for o in bb if _money(o.get("price"))]
        bb_new = [o for o in bb_ok if _cond_family(o.get("condition")) == "new"]
        bb_used = [o for o in bb_ok if _cond_family(o.get("condition")) == "used"]
        bb_fresh = [o for o in bb_new if freshness_bucket(o.get("observed_at"), now) in ("24h", "72h", "7d", "14d")]
        # 参考価格（買取の上限の目安など）は買取と別。いまの集計には、確定の買取の外に置く
        ref = [o for o in mine if "reference" in str(o.get("price_type") or "") and _money(o.get("price"))]
        # 購入できる価格（在庫の確認がある販売価格）。定価とは別
        st = [e for e in stock if e.get("product_id") == pid]
        in_stock = [e for e in st if str(e.get("state") or e.get("last_definite_state")) == "IN_STOCK" and _money(e.get("price"))]
        st_states = sorted({str(e.get("state") or "UNKNOWN") for e in st})
        buy_price = min((_money(e["price"]) for e in in_stock), default=None)
        buy_checked = max((str(e.get("last_checked_at") or "") for e in in_stock), default="")
        r = retail.get(pid) or {}
        official_verified = r.get("evidence") == "VERIFIED_CURRENT"
        c = cand.get(pid) or {}
        reasons = list(c.get("reasons") or [])
        a = act.get(pid) or {}
        # 利益計算の可否: 材料が足りないことを表す理由が1つも無い（利益が出ない no_profit は「計算できた」側）
        missing = [MISSING_REASONS[x] for x in reasons if x in MISSING_REASONS]
        calculable = (pid in eligible_ids) or (bool(c) and not missing)
        net = a.get("net_profit") if pid in eligible_ids else None
        sells = {s for s, _p in confirmed_by_pid.get(pid, set())}
        sell_domains = {_domain(o.get("source_url") or o.get("item_url") or "") or str(o.get("source_name"))
                        for o in bb_ok if o.get("source_name") in sells}
        newest = max((str(o.get("observed_at") or "") for o in bb_ok), default="")
        fails = camera_fail.get(pid) or []
        fail_counts = Counter(_unattempted_reason(f["reason"]) for f in fails)
        rows.append({
            "product_id": pid, "name": p.get("name"), "category": p.get("genre"),
            "model_number": p.get("model_number") or "", "jan": p.get("jan_code") or "",
            "official_price": r.get("price") or p.get("retail_price"),
            "official_price_state": r.get("evidence") or "UNKNOWN",
            "official_price_verified_at": r.get("verified_at") or "",
            "purchasable_price": buy_price, "stock_state": ",".join(st_states) or "UNKNOWN",
            "purchasable_checked_at": buy_checked,
            "purchasable_freshness": freshness_bucket(buy_checked, now) if buy_price else "no_timestamp",
            "new_buyback_best": max((_money(o["price"]) for o in bb_new), default=None),
            "used_buyback_best": max((_money(o["price"]) for o in bb_used), default=None),
            "reference_price": max((_money(o["price"]) for o in ref), default=None),
            "buyback_shops": len({o.get("source_name") for o in bb_ok}),
            "confirmed_buyback_shops": len(sells),
            "independent_sources": len(sell_domains),
            "buyback_observed_at": newest,
            "buyback_freshness": freshness_bucket(newest, now) if newest else "no_timestamp",
            "fresh_new_buyback": bool(bb_fresh),
            "shipping_cost": "公式の一次情報で確認できたときだけ（不明は 0 円にしない）",
            "profit_calculable": calculable, "net_profit": net,
            # 計算できて利益が出ない商品は純利益を持たない（診断は金額を残さない）。「0円」と書かない
            "profit_state": ("PROFITABLE" if net is not None else "NO_PROFIT" if calculable else "NOT_CALCULABLE"),
            "roi": a.get("roi") if net is not None else None,
            "missing": missing, "reasons": reasons,
            "failures": dict(fail_counts),
            "buyback_zero_rows": sum(1 for o in bb if not _money(o.get("price"))),
        })
    return {"generated_at": now.isoformat(), "rows": rows, "summary": summarize(rows, now),
            "tcg": tcg_summary(now), "sources": {"observations": npo.get("generated_at"),
                                                 "diagnostics": diag.get("generated_at")}}


def summarize(rows: list, now: datetime) -> dict:
    """カテゴリ別の ① 〜 ⑩。"""
    out = {}
    groups = {k: [r for r in rows if r["category"] == k] for k, _l in CATEGORIES}
    groups["_other"] = [r for r in rows if r["category"] not in dict(CATEGORIES)]
    for key, rs in groups.items():
        both = [r for r in rs if r["purchasable_price"] and r["fresh_new_buyback"]]
        out[key] = {
            "monitored": len(rs),
            "fresh_24h_price": sum(1 for r in rs if "24h" in (r["buyback_freshness"], r["purchasable_freshness"])),
            "purchasable_with_stock": sum(1 for r in rs if r["purchasable_price"]),
            "buyback_obtained": sum(1 for r in rs if r["new_buyback_best"] or r["used_buyback_best"]),
            "buy_and_sell_both": len(both),
            "profit_calculable": sum(1 for r in rs if r["profit_calculable"]),
            "net_profit_positive": sum(1 for r in rs if (r["net_profit"] or 0) > 0),
            "net_profit_ge_10000": sum(1 for r in rs if (r["net_profit"] or 0) >= 10000),
            "net_profit_ge_30000": sum(1 for r in rs if (r["net_profit"] or 0) >= 30000),
            "multi_independent_buyback": sum(1 for r in rs if r["independent_sources"] >= 2),
            "multi_shop_buyback": sum(1 for r in rs if r["confirmed_buyback_shops"] >= 2),
            "multi_shop_buyback_unconfirmed": sum(1 for r in rs if r["buyback_shops"] >= 2),
            "official_price_verified": sum(1 for r in rs if r["official_price_state"] == "VERIFIED_CURRENT"),
            "freshness": {b: sum(1 for r in rs if r["buyback_freshness"] == b) for b in BUCKETS},
        }
    return out


def tcg_summary(now: datetime) -> dict:
    """TCG の集計。買取は店ごとの行（exports/tcg/buyback.json）。購入側は公式の定価・抽選・販売店 BOX 価格。"""
    bb = _load("exports/tcg/buyback.json")
    msrp = _load("exports/tcg/msrp.json")
    ver = _load("data/tcg_verified_products.json")
    rows = [r for r in bb.get("rows") or [] if isinstance(r, dict)]
    by_prod = defaultdict(list)
    for r in rows:
        by_prod[r.get("product_id") or r.get("jan") or r.get("raw_product_name")].append(r)
    prods = ver.get("products") or []
    monitored = len(prods)
    price_ok = {k: [r for r in v if _money(r.get("price"))] for k, v in by_prod.items()}
    fresh24 = [k for k, v in price_ok.items() if any(freshness_bucket(r.get("observed_at"), now) == "24h" for r in v)]
    executable = [k for k, v in price_ok.items() if any(r.get("executable") for r in v)]
    multi = [k for k, v in price_ok.items() if len({r.get("shop") for r in v}) >= 2]
    retailer = (_load("exports/tcg/retailer_box.json") or {})
    return {
        "monitored_products": monitored,
        "official_msrp_verified": int((msrp.get("counts") or {}).get("verified") or len(msrp.get("verified") or [])),
        "buyback_products_with_price": len(price_ok),
        "fresh_24h_buyback_products": len(fresh24),
        "executable_buyback_products": len(executable),
        "multi_shop_buyback_products": len(multi),
        "purchasable_price_and_stock_products": 0,
        "purchasable_note": "TCG には在庫の確認つきの販売価格の取得元が無い（抽選・予約の受付と公式定価のみ）。"
                            "BOX 実売価格の台帳は手動記録で、在庫の確認ではない",
        "retailer_box_records": len(retailer.get("rows") or retailer.get("items") or []),
        "shops": {k: v.get("state") for k, v in (bb.get("shops") or {}).items()},
        "net_profit_computable_products": 0,
        "net_profit_note": "TCG は購入できる価格と在庫の確認が無いため、純利益を確定しない",
    }


def to_markdown(d: dict) -> str:
    lines = ["# 商品別の取得状況（読み取り専用の集計）", "", f"生成: {d['generated_at']}", ""]
    labels = dict(CATEGORIES)
    labels["_other"] = "その他（PC・タブレット等）"
    head = ["指標", *[labels[k] for k in d["summary"]]]
    keys = [("monitored", "① 監視対象商品数"), ("fresh_24h_price", "② 24時間以内の価格取得"),
            ("purchasable_with_stock", "③ 購入可能価格と在庫あり"), ("buyback_obtained", "④ 買取価格を取得"),
            ("buy_and_sell_both", "⑤ 仕入れと買取の両方（買取は14日以内の新品）"),
            ("profit_calculable", "⑥ 諸経費込みで利益計算可能"), ("net_profit_positive", "⑦ 純利益プラス"),
            ("net_profit_ge_10000", "⑧ 純利益1万円以上"), ("net_profit_ge_30000", "⑨ 純利益3万円以上"),
            ("multi_independent_buyback", "⑩ 独立した買取先2件以上"), ("multi_shop_buyback", "（参考）確定した買取店舗2件以上"),
            ("multi_shop_buyback_unconfirmed", "（参考）買取店舗2件以上（確定前を含む）"),
            ("official_price_verified", "（参考）定価を確認済み")]
    lines += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for k, label in keys:
        lines.append("| " + label + " | " + " | ".join(str(d["summary"][g][k]) for g in d["summary"]) + " |")
    lines += ["", "## 買取の鮮度（商品数）", "", "| 区分 | " + " | ".join(labels[k] for k in d["summary"]) + " |",
              "|" + "---|" * (len(d["summary"]) + 1)]
    for b in BUCKETS:
        lines.append(f"| {BUCKET_LABEL[b]} | " + " | ".join(str(d["summary"][g]["freshness"][b]) for g in d["summary"]) + " |")
    t = d["tcg"]
    lines += ["", "## TCG", ""] + [f"- {k}: {v}" for k, v in t.items() if k != "shops"]
    lines += ["", "## 商品一覧", "", "| 商品 | カテゴリ | 定価 | 購入可能価格 | 在庫 | 新品買取 | 中古買取 | 店舗数 | 独立 | 鮮度 | 利益計算 | 純利益 | 不足・失敗 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in d["rows"]:
        gap = "、".join(r["missing"] + [f"{k}×{v}" for k, v in r["failures"].items()])
        lines.append("| " + " | ".join(str(x) for x in (
            r["name"], r["category"], r["official_price"] or "-", r["purchasable_price"] or "-", r["stock_state"],
            r["new_buyback_best"] or "-", r["used_buyback_best"] or "-", r["buyback_shops"],
            r["independent_sources"], BUCKET_LABEL[r["buyback_freshness"]], "可" if r["profit_calculable"] else "不可",
            r["net_profit"] if r["net_profit"] is not None else "-", gap or "-")) + " |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    d = build()
    if a.json:
        Path(a.json).write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.md:
        Path(a.md).write_text(to_markdown(d), encoding="utf-8")
    if not (a.json or a.md):
        print(json.dumps({"summary": d["summary"], "tcg": d["tcg"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
