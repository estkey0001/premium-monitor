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

from src.market import profit_classes as pc  # noqa: E402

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
            "robots_disallowed": "robots で禁止", "robots_unreachable": "robots 取得不可", "robots_forbidden": "robots 取得が拒否（401・403）", "robots_rate_limited": "robots 取得が制限（429）",
            "product_not_listed": "未掲載", "price_not_found": "価格不明", "page_not_found": "ページなし",
            "search_route_not_found": "検索経路なし"}.get(reason, reason)


def _condition_registry() -> dict:
    d = _load("data/purchase_channel_conditions.json")
    return {c["channel_id"]: c for c in d.get("channels") or [] if isinstance(c, dict) and c.get("channel_id")}


def build(now: datetime | None = None, fresh_hours: float = pc.DEFAULT_FRESH_HOURS, extra_stock=None, ledger="load", storage_only: bool = False) -> dict:
    """集計を作る（読むだけ）。extra_stock は軽量確認（stock_probe）が今回取得した販売店の履歴の行（同じキーなら新しい確認時刻のものを使う。行に latest_attempt_at / latest_attempt_ok があれば、最新の取得の結果として使う）。ledger は公開許可台帳（既定は data/publication_ledger.json。テスト・オフライン再生では差し替える）。購入側・買取側とも、選んだ「1行」から価格・店・日時・URL を取る（pc 参照）。"""
    import yaml
    from src.market import normalized_prices as npx
    from src.market import official_shipping
    from src.models.beginner_deal import DEFAULT_COSTS

    now = now or datetime.now(JST)
    products = (yaml.safe_load((ROOT / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    diag = _load("exports/opportunity_diagnostics/latest.json")
    npo = _load("exports/normalized_price_observations/latest.json")
    obs = [o for o in npo.get("observations") or [] if isinstance(o, dict)]
    stock = [e for e in (_load("exports/stock_history/latest.json").get("entries") or {}).values() if isinstance(e, dict)]
    # 販売店別の購入側の観測のうち、公開できないもの（非公開の履歴 .private/stock_history_retail.json）も計算には使う（公開はしない）
    stock += [e for e in (_load(".private/stock_history_retail.json").get("entries") or {}).values() if isinstance(e, dict)]
    # 販売店の観測は、使う時点でも許可（取得・内部利用・保存）を確かめる。許可が失効した取得元・台帳に無い取得元の履歴は、新しい判定に使わない
    # （既存の非公開の履歴ファイルは消さない。使わないだけ）
    from src.market import publication_guard as pg
    ledger = pg.load_ledger() if ledger == "load" else ledger

    def _stor_ok(e) -> bool:       # 保存用の再生成（storage_only）: 購入側の行は、すべて「取得元が識別でき、内部利用・保存とも許可されている」ものだけ
        sid = str(e.get("store_id") or e.get("source_id") or "")
        return bool(sid) and bool(pg.can_use_internally(ledger, sid, now)) and bool(pg.can_store(ledger, sid, now))
    stock = [e for e in stock if (_stor_ok(e) if storage_only else (e.get("source_type") != "retail_store" or pg.can_store(ledger, str(e.get("store_id") or ""), now)))]
    if storage_only:                                           # 買取側の観測も同様（取得元の ID が無い・未許可・保存禁止は使わない）
        obs = [o for o in obs if _stor_ok({"source_id": o.get("source_id")})]
    if extra_stock:
        by_key = {e.get("key"): e for e in stock}
        for e in extra_stock:
            if not isinstance(e, dict) or (e.get("source_type") == "retail_store" and not pg.can_store(ledger, str(e.get("store_id") or ""), now)) or (storage_only and not _stor_ok(e)):
                continue
            old = by_key.get(e.get("key"))
            if old is None or str(e.get("last_checked_at") or "") >= str(old.get("last_checked_at") or ""):
                by_key[e.get("key")] = e
        stock = list(by_key.values())
    camera_fail = _camera_failures()
    retail = {p["product_id"]: p for p in (diag.get("retail_prices") or {}).get("products") or [] if isinstance(p, dict)}
    cand = {c["product_id"]: c for c in diag.get("candidates") or [] if isinstance(c, dict)}
    act = {a["product_id"]: a for a in (diag.get("actionability") or {}).get("products") or [] if isinstance(a, dict)}

    from src.market import retail_observations as ro
    probe_attempts = {e.get("key"): (e.get("latest_attempt_at"), e.get("latest_attempt_ok")) for e in extra_stock or []
                      if isinstance(e, dict) and e.get("latest_attempt_at") and e.get("latest_attempt_ok") is not None}
    stock = ro.attach_latest_attempts(stock, [o for o in ro.load(ROOT / ".private" / "retail_observations" / "latest.json")
                                              if pg.can_store(ledger, str(o.get("store_id") or ""), now)])
    # 軽量確認（stock_probe）の最新の取得の結果は、別の観測ファイルの結果より新しければそちらを使う（どちらが選ばれても、最新の失敗は残る）
    merged = []
    for r in stock:
        pa = probe_attempts.get(r.get("key"))
        if pa and (not r.get("latest_attempt_at") or str(pa[0]) > str(r["latest_attempt_at"])):
            r = dict(r, latest_attempt_at=pa[0], latest_attempt_ok=bool(pa[1]))
        merged.append(r)
    stock = merged
    cond_registry = _condition_registry()
    rows, candidates = [], []
    for p in products:
        pid = p["id"]
        model = p.get("model_number") or ""
        mine = [o for o in obs if o.get("product_id") == pid]
        stock_rows = [e for e in stock if e.get("product_id") == pid]
        a = act.get(pid) or {}
        c = cand.get(pid) or {}
        r = retail.get(pid) or {}
        availability = str(a.get("availability") or "")

        # 買取側: 売値として使える観測（確定の関門のうち「古い」の判定だけ、設定した時間で別に行う）
        gate_ok = [o for o in mine if set(npx.sell_confirmation_reasons(o)) <= {"stale_sell_price"}]
        gate_14d = [o for o in gate_ok if o.get("is_fresh") is True]
        sell_row, sell_fresh = pc.pick_sell_row(gate_ok, now, fresh_hours)
        theory_sell, _f = pc.pick_sell_row(gate_14d, now, 24 * 14)

        # 購入側
        # 終了（抽選終了・販売終了）が確認された販売経路のドメイン。別の経路の通常販売は無効にしない
        retail_ended = r.get("evidence") == "SALE_ENDED" or r.get("action") == "SALE_ENDED"
        closed_domains = set()
        if availability in pc.CLOSED or retail_ended:
            closed_domains = {d for d in (pc.row_domain({"url": a.get("cta_url")}), pc.row_domain({"url": r.get("url")})) if d}
        target = {"model_number": model, "jan": str(p.get("jan_code") or ""), "capacity": p.get("capacity") or ""}
        from src.market import purchase_pipeline as pp
        res = pp.evaluate_product(product_id=pid, target=target, stock_rows=stock_rows, sell_row=sell_row, sell_fresh=sell_fresh,
                                  availability=availability, retail_ended=retail_ended, closed_domains=closed_domains,
                                  registry=cond_registry, now=now, hours=fresh_hours,
                                  ship_fn=official_shipping.purchase_shipping, defaults=DEFAULT_COSTS, category=p.get("category"))
        buy_row, buy_now = res.pop("buy_row"), res.pop("buy_now")
        cnd = pp.candidate(res, pid)                      # LP・通知の候補（配信しない: notify=False。ここでは内部の集計に載せるだけ）
        if cnd:
            candidates.append(cnd)
        buy_url = (buy_row or {}).get("source_url") or (buy_row or {}).get("url") or ""
        # 理論上の利益: 確認済みの公式定価 × 有効な買取（14日以内）
        official_ok = (not storage_only) and r.get("evidence") in ("VERIFIED_CURRENT", "VERIFIED_DATED") and pc._money(r.get("price"))   # 保存用は理論上の利益を作らない
        theory = None
        if official_ok and theory_sell:
            t_ship = official_shipping.purchase_shipping(pid, r.get("url") or buy_url, pc._money(r.get("price")))
            theory = {"buy_price": pc._money(r["price"]), "sell_row": theory_sell, "buy_basis": "official_retail",
                      "costs": pc.build_costs(buy_shipping=t_ship["fee"], buy_shipping_basis=f"official:{t_ship.get('source')}",
                                              defaults=DEFAULT_COSTS)}
        if theory:
            tn = pc.compute_net(theory["buy_price"], theory_sell.get("price"), theory["costs"])
            res["theoretical"] = {"net_profit": tn, "state": pc.net_state(tn), "buy_price": theory["buy_price"],
                                  "buy_basis": "official_retail", "sell": pc.sell_view(theory_sell),
                                  "costs": theory["costs"]}
        for side in ('buy', 'sell'):
            if res.get(side):
                res[side]['model_number'] = model
        # 診断の判定（confirmed / actionable）は別の意味。そのまま添えるだけで、区分には使わない
        diag_block = {"confirmed": bool(a.get("confirmed")), "actionable": bool(a.get("actionable")),
                      "availability": availability, "diag_net_profit": a.get("net_profit"),
                      "diag_reasons": list(c.get("reasons") or a.get("reasons") or [])}
        if storage_only:      # 診断データ（exports/opportunity_diagnostics）は保存許可を確かめられない入力から計算されている。保存用には、利益額・確定・実行可能・理由を入れない
            diag_block = {"confirmed": False, "actionable": False, "availability": availability, "diag_net_profit": None,
                          "diag_reasons": [], "diag_excluded_for_storage": True}

        sell_valid = [o for o in gate_14d]
        domains = {_domain(o.get("item_url") or o.get("source_url") or "") or str(o.get("source_name")) for o in sell_valid}
        bb_all = [o for o in mine if o.get("canonical_price_type") == "BUYBACK_CASH"]
        bb_pos = [o for o in bb_all if pc._money(o.get("price"))]
        ref = [o for o in mine if "reference" in str(o.get("price_type") or "") and pc._money(o.get("price"))]
        fails = Counter(_unattempted_reason(f["reason"]) for f in camera_fail.get(pid) or [])
        missing = [MISSING_REASONS[x] for x in diag_block["diag_reasons"] if x in MISSING_REASONS]
        fresh_any = bool((buy_row and (buy_now or pc.is_fresh(buy_row.get("last_checked_at"), now, fresh_hours)))
                         or (sell_row and sell_fresh))
        used_best = max((pc._money(o["price"]) for o in bb_pos if _cond_family(o.get("condition")) == "used"), default=None)
        rows.append({
            "product_id": pid, "name": p.get("name"), "category": p.get("genre"), "model_number": model, "jan": p.get("jan_code") or "",
            "official_price": (p.get("retail_price") if storage_only else (r.get("price") or p.get("retail_price"))),
            "official_price_state": ("MASTER_VALUE" if storage_only else (r.get("evidence") or "UNKNOWN")),          # 保存用: 外部取得の診断値は使わず、商品マスターの管理値だけ
            "official_price_verified_at": ("" if storage_only else (r.get("verified_at") or "")),
            **res,
            "buy_now": buy_now, "sell_fresh": bool(sell_row and sell_fresh),
            "fresh_any": fresh_any, "independent_sources": len(domains),
            "buy_freshness": pc.freshness_bucket((buy_row or {}).get("last_checked_at"), now) if buy_row else "no_timestamp",
            "sell_freshness": pc.freshness_bucket((sell_row or {}).get("observed_at"), now) if sell_row else "no_timestamp",
            "used_buyback_best": used_best,
            "reference_price": max((pc._money(o["price"]) for o in ref), default=None),
            "buyback_shops": len({o.get("source_name") for o in bb_pos}),
            "diagnostics": diag_block, "missing": missing, "failures": dict(fails),
            "buyback_zero_rows": sum(1 for o in bb_all if not pc._money(o.get("price"))),
        })
    return {"generated_at": now.isoformat(), "fresh_hours": fresh_hours, "rows": rows, "summary": summarize(rows, now),
            "purchase_candidates": candidates, "candidates_delivered": False,
            "tcg": tcg_summary(now, ledger=ledger, storage_only=storage_only), "sources": {"observations": npo.get("generated_at"), "diagnostics": diag.get("generated_at")}}


def summarize(rows: list, now: datetime) -> dict:
    """カテゴリ別の ① 〜 ⑩（理論上・条件付きは別集計）。"""
    out = {}
    groups = {k: [r for r in rows if r["category"] == k] for k, _l in CATEGORIES}
    groups["_other"] = [r for r in rows if r["category"] not in dict(CATEGORIES)]
    for key, rs in groups.items():
        d = pc.summarize_hierarchy(rs)
        d["official_price_verified"] = sum(1 for r in rs if r["official_price_state"] == "VERIFIED_CURRENT")
        d["sell_freshness"] = {b: sum(1 for r in rs if r["sell_freshness"] == b) for b in BUCKETS}
        d["buy_freshness"] = {b: sum(1 for r in rs if r["buy_freshness"] == b) for b in BUCKETS}
        out[key] = d
    return out


def _tcg_row_permitted(r: dict, ledger, now: datetime, storage_only: bool) -> bool:
    """TCG の行（買取・販売店 BOX）を、台帳に照らして採用してよいか。取得元が識別でき、取得と内部利用の許可が有効なこと（保存用はさらに保存の許可）。
    台帳が無い・読めない・壊れている・形式不正（None を含む）は、すべて拒否（許可確認を省略する経路は無い）。取得元が不明な行も拒否。"""
    from src.market import publication_guard as pg
    sid = str(r.get("source_id") or r.get("store_id") or r.get("shop") or r.get("store") or "")
    if not sid or not isinstance(ledger, dict):
        return False
    try:
        return bool(pg.can_fetch(ledger, sid, now) and pg.can_use_internally(ledger, sid, now) and (not storage_only or pg.can_store(ledger, sid, now)))
    except Exception:
        return False


def tcg_summary(now: datetime, ledger="load", storage_only: bool = False) -> dict:
    """TCG の集計。買取は店ごとの行（exports/tcg/buyback.json）。購入側は公式の定価・抽選・販売店 BOX 価格。
    取得データ由来の件数（買取・BOX・店舗）は、必ず台帳の許可を確かめた行だけから数える（ledger は既定で読み込む。None・不正は全拒否。省略の経路は無い）。
    商品マスター由来の件数（monitored_products など）は取得データとは別の項目（count_basis）で区別する。"""
    from src.market import publication_guard as pg
    ledger = pg.load_ledger() if ledger == "load" else ledger
    bb = _load("exports/tcg/buyback.json")
    msrp = _load("exports/tcg/msrp.json")
    ver = _load("data/tcg_verified_products.json")
    all_rows = [r for r in bb.get("rows") or [] if isinstance(r, dict)]
    rows = [r for r in all_rows if _tcg_row_permitted(r, ledger, now, storage_only)]
    excluded_rows = len(all_rows) - len(rows)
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
    box_all = [r for r in (retailer.get("rows") or retailer.get("items") or []) if isinstance(r, dict)]
    box_rows = [r for r in box_all if _tcg_row_permitted(r, ledger, now, storage_only)]
    products = []
    for k, v in price_ok.items():
        shops = {r.get("shop") for r in v}
        domains = {_domain(r.get("item_url") or r.get("source_url") or "") for r in v} - {""}
        fresh = any(freshness_bucket(r.get("observed_at"), now) == "24h" for r in v)
        missing = ["purchase_price_and_stock_unavailable"]          # TCG には在庫つきの販売価格の取得元が無い
        if not fresh:
            missing.append("buyback_not_fresh_24h")
        if not any(r.get("executable") for r in v):
            missing.append("buyback_not_executable")
        if len(domains) < 2:
            missing.append("single_independent_source")
        products.append({"key": k, "buyback_shops": len(shops), "independent_sources": len(domains),
                         "fresh_24h": fresh, "missing": missing})
    return {
        "products": products,
        # 店舗数と独立した情報源数は別。同じドメインから出た複数の店の行は、独立した情報源としては数えない
        "multi_independent_source_products": sum(1 for p in products if p["independent_sources"] >= 2),
        "monitored_products": monitored,
        "official_msrp_verified": int((msrp.get("counts") or {}).get("verified") or len(msrp.get("verified") or [])),
        "buyback_products_with_price": len(price_ok),
        "fresh_24h_buyback_products": len(fresh24),
        "executable_buyback_products": len(executable),
        "multi_shop_buyback_products": len(multi),
        "purchasable_price_and_stock_products": 0,
        "purchasable_note": "TCG には在庫の確認つきの販売価格の取得元が無い（抽選・予約の受付と公式定価のみ）。"
                            "BOX 実売価格の台帳は手動記録で、在庫の確認ではない",
        "retailer_box_records": len(box_rows),
        "shops": {k: v.get("state") for k, v in (bb.get("shops") or {}).items()
                  if isinstance(v, dict) and _tcg_row_permitted({"shop": k}, ledger, now, storage_only)},
        "excluded_unpermitted": {"buyback_rows": excluded_rows, "retailer_box_rows": len(box_all) - len(box_rows)},      # 件数だけ（価格・店名は出さない）
        "count_basis": {"master_derived": ["monitored_products", "official_msrp_verified"],
                        "data_derived_permitted_only": ["products", "buyback_products_with_price", "fresh_24h_buyback_products", "executable_buyback_products",
                                                        "multi_shop_buyback_products", "multi_independent_source_products", "retailer_box_records", "shops"]},
        "net_profit_computable_products": 0,
        "net_profit_note": "TCG は購入できる価格と在庫の確認が無いため、純利益を確定しない",
    }


def to_markdown(d: dict) -> str:
    lines = ["# 商品別の取得状況（読み取り専用の集計）", "",
             f"生成: {d['generated_at']}（鮮度の基準: {d['fresh_hours']}時間）", ""]
    labels = dict(CATEGORIES)
    labels["_other"] = "その他（PC・タブレット等）"
    head = ["指標", *[labels[k] for k in d["summary"]]]
    keys = [("monitored", "① 監視対象商品数"), ("fresh_acquired", "② 基準時間以内の取得商品数"),
            ("buy_now", "③ 現在購入可能（在庫あり・基準時間以内）"), ("valid_new_buyback", "④ 有効な新品買取価格（基準時間以内）"),
            ("buy_and_sell", "⑤ ③と④の両方"), ("net_computable", "⑥ 必要経費込みで見込純利益を計算できる"),
            ("net_positive", "⑦ 現在購入可能で見込純利益プラス"), ("net_ge_10000", "⑧ 同 1万円以上"),
            ("net_ge_30000", "⑨ 同 3万円以上"),
            ("net_computable_estimate_costs", "（⑥内訳）標準の見積経費を含む"), ("net_positive_estimate_costs", "（⑦内訳）見積経費を含む利益プラス"),
            ("net_computable_verified_costs", "（⑥内訳）全費用が根拠つき"), ("net_positive_verified_costs", "（⑦内訳）全費用が根拠つきの利益プラス"), ("multi_independent_buyback", "⑩ 独立した買取先2社以上"),
            ("theoretical_computable", "（理論）公式定価−有効な買取で計算できる"), ("theoretical_positive", "（理論）利益プラス"),
            ("theoretical_ge_10000", "（理論）1万円以上"), ("conditional_computable", "（条件付き）計算できる"),
            ("conditional_positive", "（条件付き）利益プラス"), ("official_price_verified", "（参考）定価を確認済み")]
    lines += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for k, label in keys:
        lines.append("| " + label + " | " + " | ".join(str(d["summary"][g][k]) for g in d["summary"]) + " |")
    lines += ["", "## 区分（C 現在購入可能 / B 条件付き / E 受付終了 / D 情報不足）", "",
              "| 区分 | " + " | ".join(labels[k] for k in d["summary"]) + " |", "|" + "---|" * (len(d["summary"]) + 1)]
    for k in "CBED":
        lines.append(f"| {k} | " + " | ".join(str(d["summary"][g]["class_counts"][k]) for g in d["summary"]) + " |")
    for title, key in (("買取価格の鮮度（商品数）", "sell_freshness"), ("購入側の在庫確認の鮮度（商品数）", "buy_freshness")):
        lines += ["", f"## {title}", "", "| 区分 | " + " | ".join(labels[k] for k in d["summary"]) + " |",
                  "|" + "---|" * (len(d["summary"]) + 1)]
        for b in BUCKETS:
            lines.append(f"| {BUCKET_LABEL[b]} | " + " | ".join(str(d["summary"][g][key][b]) for g in d["summary"]) + " |")
    t = d["tcg"]
    lines += ["", "## TCG", ""] + [f"- {k}: {v}" for k, v in t.items() if k not in ("shops", "products")]
    if t.get("products"):
        lines += ["", "| TCG 商品 | 買取店舗数 | 独立した情報源数 | 24時間以内 | 不足項目 |", "|---|---|---|---|---|"]
        for p in t["products"][:60]:
            lines.append(f"| {p['key']} | {p['buyback_shops']} | {p['independent_sources']} | {p['fresh_24h']} | {'、'.join(p['missing'])} |")
    lines += ["", "## 商品一覧", "",
              "| 商品 | カテゴリ | 区分 | 購入価格（店・在庫） | 買取価格（店） | 純利益 | 理論上の利益 | 理由 |",
              "|---|---|---|---|---|---|---|---|"]
    for r in d["rows"]:
        buy, sell, th = r["buy"], r["sell"], r.get("theoretical") or {}
        reason = "、".join(r["reasons"] + r["missing"] + [f"{k}×{v}" for k, v in r["failures"].items()])
        lines.append("| " + " | ".join(str(x) for x in (
            r["name"], r["category"], r["class"],
            f"{buy.get('price')}（{buy.get('store')}・{buy.get('stock_state')}）" if buy else "-",
            f"{sell.get('price')}（{sell.get('store')}）" if sell else "-",
            r["net_profit"] if r["net_profit"] is not None else r["net_state"],
            th.get("net_profit") if th.get("net_profit") is not None else "-", reason or "-")) + " |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--md")
    ap.add_argument("--internal", action="store_true", help="内部用の計算結果を標準出力へ（保存しない）")
    ap.add_argument("--fresh-hours", type=float, default=pc.DEFAULT_FRESH_HOURS, help="鮮度の基準（時間）")
    a = ap.parse_args(argv)
    d = build(fresh_hours=a.fresh_hours, storage_only=not a.internal)       # 既定は保存用（保存を許可された入力だけから再生成）。--internal は標準出力だけ（保存しない）
    if a.internal and (a.json or a.md):
        raise SystemExit("--internal は保存先（--json / --md）と同時に使えない（内部用の結果は保存しない）")
    if a.json:
        Path(a.json).write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.md:
        Path(a.md).write_text(to_markdown(d), encoding="utf-8")
    if not (a.json or a.md):
        print(json.dumps({"summary": d["summary"], "tcg": d["tcg"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
