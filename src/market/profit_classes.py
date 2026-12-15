"""利益の区分（理論上 / 条件付き / 現在購入可能 / 情報不足 / 受付終了）を、1つの観測行から作る。

混ぜないもの（用語）:
  confirmed   = 利益の判定を通った案件（opportunity.eligibility）。購入できるかは見ていない
  actionable  = confirmed のうち、いま購入・申込できる証拠がある（market.actionability。在庫確認は3時間）
  ここでの C = 現在購入可能な商品の見込純利益（購入価格・在庫・買取価格が、設定した時間（既定24時間）以内の観測で
               そろい、必要経費がすべて数値で確認できるもの）。actionable とは別の物差しで、置き換えない。

区分（互いに排他。1商品に1つ）:
  C 現在購入可能 / B 条件付き（抽選・予約・再入荷などの条件つき） / E 受付終了・販売終了 / D 情報不足
理論上の利益（A）は区分ではなく別の見方: 公式定価（確認済み）と有効な買取価格の差額。C/B/E/D と重なってよい。

不変条件:
  - 価格・店・商品ID・型番・状態・在庫・各日時・根拠 URL は、必ず同じ観測行から取る
    （安値の行と別の行の日時を組み合わせない。買取も同じ）
  - 経費は数値か None。説明文は金額ではない。不明（None）を 0 円にしない。適用されない費用は根拠があるときだけ 0 円
  - ポイント・クーポンは現金利益に足さない（points_reference に別に持つだけ）
  - 純利益は 利益あり / 0円 / 赤字 / 計算不可 を区別する
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
DEFAULT_FRESH_HOURS = 24.0

CLOSED = frozenset({"LOTTERY_CLOSED", "PREORDER_CLOSED", "FIRST_COME_CLOSED", "SALE_ENDED", "PURCHASE_PERIOD_CLOSED"})
CONDITIONAL_OPEN = frozenset({"LOTTERY_OPEN", "LOTTERY_UPCOMING", "PREORDER_OPEN", "FIRST_COME_OPEN", "UPCOMING"})

PROFIT, ZERO, LOSS, NOT_COMPUTABLE = "PROFIT", "ZERO", "LOSS", "NOT_COMPUTABLE"
BUCKETS = ("24h", "72h", "7d", "14d", "expired", "no_timestamp")


def parse_dt(v):
    """日時を JST 付きに読む。日付だけの値は、その日の 0 時（いちばん古い側）として扱う。"""
    if not v:
        return None
    s = str(v).strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=JST)


def age_hours(v, now: datetime):
    d = parse_dt(v)
    if d is None or d > now + timedelta(minutes=5):    # 読めない・未来の日時は信用しない
        return None
    return (now - d).total_seconds() / 3600.0


def freshness_bucket(v, now: datetime) -> str:
    a = age_hours(v, now)
    if a is None:
        return "no_timestamp"
    for limit, name in ((24, "24h"), (72, "72h"), (24 * 7, "7d"), (24 * 14, "14d")):
        if a <= limit:
            return name
    return "expired"


def is_fresh(v, now: datetime, hours: float) -> bool:
    a = age_hours(v, now)
    return a is not None and a <= hours


def _money(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return int(n) if n > 0 else None


def _cost(value, basis: str) -> dict:
    """経費1項目。value は int か None（不明）。basis は根拠の種類。"""
    return {"value": value if isinstance(value, int) and not isinstance(value, bool) else None, "basis": basis}


def build_costs(*, buy_shipping, buy_shipping_basis: str, defaults: dict) -> dict:
    """経費の内訳。defaults は設定値の標準費用（DEFAULT_COSTS）で、見積値として basis に残す。

    buy_shipping が None（公式の一次情報で確認できない）なら None のまま（0 円にしない）。
    買取店への売却には販売手数料がかからないため、sales_fee だけは根拠つきで 0 円。
    """
    est = "configured_estimate"
    return {
        "buy_shipping": _cost(buy_shipping, buy_shipping_basis if buy_shipping is not None else "unknown"),
        "outbound_shipping": _cost(defaults.get("shipping_jpy"), est),     # 買取先への発送費
        "sales_fee": _cost(0, "buyback_no_marketplace_fee"),               # 買取店への売却。販売手数料は発生しない
        "payment_fee": _cost(defaults.get("transfer_fee_jpy"), est),       # 振込手数料
        "other_required": _cost(
            (defaults.get("transport_jpy") or 0) + (defaults.get("insurance_jpy") or 0)
            if "transport_jpy" in defaults else None, est),
    }


def costs_total(costs: dict):
    """経費の合計。1つでも不明（None）なら None（足りない分を 0 円とみなさない）。"""
    vals = [c["value"] for c in costs.values()]
    return None if any(v is None for v in vals) else sum(vals)


VERIFIED_BASIS_PREFIXES = ("official:", "buyback_no_marketplace_fee")


def cost_status(costs: dict) -> str:
    """経費の確認状況: unknown（数値でないものがある）/ estimate_included（標準の見積額を含む）/ all_verified（全部が根拠つき）。"""
    if any(c["value"] is None for c in costs.values()):
        return "unknown"
    if all(str(c.get("basis", "")).startswith(VERIFIED_BASIS_PREFIXES) for c in costs.values()):
        return "all_verified"
    return "estimate_included"


def unknown_costs(costs: dict) -> list:
    return sorted(k for k, c in costs.items() if c["value"] is None)


def net_state(net) -> str:
    if net is None:
        return NOT_COMPUTABLE
    return PROFIT if net > 0 else ZERO if net == 0 else LOSS


def compute_net(buy_price, sell_price, costs: dict):
    total = costs_total(costs)
    if not _money(buy_price) or not _money(sell_price) or total is None:
        return None
    return int(sell_price) - int(buy_price) - total


# --- 商品の状態（補完しない） ---------------------------------------------------
NEW_UNOPENED, NEW, UNUSED, USED, DISPLAY, REFURBISHED, COND_UNKNOWN = (
    "new_unopened", "new", "unused", "used", "display", "refurbished", "unknown")
# 新品の買取価格と比べてよい購入側の状態
BUYBACK_COMPARABLE = {NEW_UNOPENED, NEW}


def normalize_condition(v) -> str:
    """状態の文字列を区別して正規化する。読めなければ unknown（新品に補完しない）。"""
    t = str(v or "").strip().lower()
    if not t:
        return COND_UNKNOWN
    if "unopened" in t or "未開封" in t:
        return NEW_UNOPENED
    if "refurb" in t or "整備済" in t or "認定" in t:
        return REFURBISHED
    if "display" in t or "展示" in t:
        return DISPLAY
    if "unused" in t or "未使用" in t:
        return UNUSED
    if t.startswith("used") or "中古" in t:
        return USED
    if t.startswith("new") or "新品" in t:
        return NEW
    return COND_UNKNOWN


def channel_id(row) -> str:
    """在庫履歴の行の販売経路ID（キー official:<商品>:<src_...> の末尾）。"""
    key = str((row or {}).get("key") or "")
    return key.split(":")[-1] if key.count(":") >= 2 else ""


def resolve_buy_condition(row, registry: dict | None) -> tuple[str, str]:
    """購入側の状態と、その根拠。(状態, 根拠)。

    1. 行そのものに状態が書かれていればそれ（根拠 row）
    2. 無ければ、状態を確認済みの販売経路の登録（根拠 URL つき）に載っているときだけ、その状態
    3. どちらも無ければ unknown。新品未開封を補完しない
    registry: {channel_id: {"condition", "evidence_url", "verified_at"}}
    """
    if not isinstance(row, dict):
        return COND_UNKNOWN, ""
    c = normalize_condition(row.get("condition"))
    if c != COND_UNKNOWN:
        return c, "row"
    e = (registry or {}).get(channel_id(row))
    if isinstance(e, dict) and e.get("evidence_url") and e.get("verified_at"):
        rc = normalize_condition(e.get("condition"))
        if rc != COND_UNKNOWN:
            return rc, f"channel_registry:{e['evidence_url']}"
    return COND_UNKNOWN, ""


def row_domain(row) -> str:
    from urllib.parse import urlparse
    u = (row or {}).get("source_url") or (row or {}).get("url") or ""
    return (urlparse(str(u)).hostname or "").lower()


def _is_closed_row(row, closed_domains) -> bool:
    """この行の販売経路で終了が確認されているか（状態が終了、または終了の根拠と同じドメイン）。"""
    d = row_domain(row)
    return str((row or {}).get("state")) in ("SALE_ENDED", "LOTTERY_CLOSED") or (bool(d) and d in set(closed_domains or ()))


def pick_buy_row(stock_rows: list, now: datetime, hours: float, closed_domains=()):
    """購入側の行を1件選ぶ。戻り値: (行, 現在購入可能か)。

    現在購入可能 = 在庫あり・価格が正・在庫の確認時刻と価格の観測時刻が、どちらも hours 以内。
    その行が複数あれば最安値。無ければ「いちばん近い状態の行」を1件だけ返す（価格や日時を別の行から借りない）。
    """
    # 同じ販売経路で販売終了・抽選終了が確認されているものは、古い IN_STOCK があっても採用しない
    all_rows = [r for r in stock_rows if isinstance(r, dict)]
    rows = [r for r in all_rows if not _is_closed_row(r, closed_domains)]
    now_ok = [r for r in rows if str(r.get("state")) == "IN_STOCK" and _money(r.get("price"))
              and is_fresh(r.get("last_checked_at"), now, hours)
              and is_fresh(r.get("price_observed_at"), now, hours)]
    if now_ok:
        return min(now_ok, key=lambda r: _money(r["price"])), True
    rows = rows or all_rows            # 表示用。閉じた経路の行は「現在購入可能」には数えない（上で除外済み）
    priced = [r for r in rows if _money(r.get("price"))]
    pool = priced or rows
    if not pool:
        return None, False
    # 在庫ありの最安値 → それ以外は確認が新しい順
    in_stock = [r for r in pool if str(r.get("state")) == "IN_STOCK"]
    if in_stock:
        return min(in_stock, key=lambda r: _money(r.get("price")) or 10 ** 12), False
    return max(pool, key=lambda r: str(r.get("last_checked_at") or "")), False


def pick_sell_row(valid_rows: list, now: datetime, hours: float):
    """買取側の行を1件選ぶ（valid_rows は売値として使える観測）。戻り値: (行, hours 以内か)。

    hours 以内の行があればその最高値。無ければ古い行の最高値を1件（理論上の計算・理由の表示用）。
    価格と店と日時は同じ行から取る。
    """
    rows = [r for r in valid_rows if _money(r.get("price"))]
    fresh = [r for r in rows if is_fresh(r.get("observed_at"), now, hours)]
    if fresh:
        return max(fresh, key=lambda r: _money(r["price"])), True
    if rows:
        return max(rows, key=lambda r: _money(r["price"])), False
    return None, False


def buy_view(row, model_number: str = "", condition: str = COND_UNKNOWN, condition_basis: str = "") -> dict:
    if not row:
        return {}
    return {"price": _money(row.get("price")), "store": row.get("store") or row.get("source_type") or "",
            "product_id": row.get("product_id") or "", "model_number": model_number,
            "condition": condition, "condition_basis": condition_basis, "channel": channel_id(row), "stock_state": row.get("state") or "UNKNOWN",
            "price_observed_at": row.get("price_observed_at") or "", "stock_checked_at": row.get("last_checked_at") or "",
            "source_url": row.get("source_url") or row.get("url") or ""}


def sell_view(row, model_number: str = "") -> dict:
    if not row:
        return {}
    return {"price": _money(row.get("price")), "store": row.get("source_name") or "",
            "product_id": row.get("product_id") or "", "model_number": model_number,
            "condition": row.get("condition") or "", "observed_at": row.get("observed_at") or "",
            "source_url": row.get("item_url") or row.get("source_url") or ""}


def classify(*, buy_row, buy_now: bool, sell_row, sell_fresh: bool, availability: str, retail_ended: bool,
             costs: dict, now: datetime, hours: float, theory: dict | None = None,
             condition_registry: dict | None = None, closed_domains=()) -> dict:
    """1商品の区分を決める。入力はすべて「選ばれた1行」の値（行をまたいで混ぜない）。

    availability は actionability の値（無ければ ""）。retail_ended は公式の販売終了の確認。
    終了（E）は、選ばれた購入側の販売経路で終了が確認されたときだけ。別の経路の通常販売までは無効にしない。
    購入側の状態は補完しない（resolve_buy_condition）。新品の買取と比べられない状態・不明は C・B にしない。
    theory は理論上の利益（A）。{"buy_price", "sell_row"} を渡すと、購入側が公式定価・売値が有効な買取行で別に計算する。
    """
    reasons = []
    cond, cond_basis = resolve_buy_condition(buy_row, condition_registry)
    buy = buy_view(buy_row, condition=cond, condition_basis=cond_basis)
    net_now = compute_net(buy.get("price"), (sell_row or {}).get("price"), costs) if buy_row and sell_row else None
    state = str(buy.get("stock_state") or "UNKNOWN")
    closure = availability in CLOSED or retail_ended
    scoped = (buy_row is None) or _is_closed_row(buy_row, closed_domains) or state in ("LOTTERY", "SALE_ENDED")
    if closure and not scoped:
        reasons.append("closure_on_other_channel_ignored")
    cond_ok = cond in BUYBACK_COMPARABLE

    if (closure and scoped) or state == "SALE_ENDED":
        cls = "E"
        reasons.append(availability.lower() if availability in CLOSED else "sale_ended")
    elif buy_row and _money(buy.get("price")) and not cond_ok:
        cls = "D"
        reasons.append("buy_condition_unknown" if cond == COND_UNKNOWN else f"buy_condition_mismatch:{cond}")
        if not sell_row:
            reasons.append("no_valid_sell_price")
    elif buy_now and sell_row and sell_fresh and costs_total(costs) is not None:
        cls = "C"
    elif sell_row and sell_fresh and buy_row and _money(buy.get("price")) and (
            availability in CONDITIONAL_OPEN or (not availability and state in ("PREORDER", "UPCOMING"))
            or state == "OUT_OF_STOCK"):
        cls = "B"
        reasons.append("conditional_" + (availability.lower() or state.lower()))
    else:
        cls = "D"
        if not buy_row or not _money(buy.get("price")):
            reasons.append("no_buy_price")
        elif state == "UNKNOWN":
            reasons.append("stock_unknown")
        elif state == "IN_STOCK" and not buy_now:
            reasons.append("stock_or_price_stale")
        elif state == "LOTTERY":
            reasons.append("lottery_status_unknown")
        if not sell_row:
            reasons.append("no_valid_sell_price")
        elif not sell_fresh:
            reasons.append("sell_price_stale")
        reasons += ["cost_unknown:" + k for k in unknown_costs(costs)]

    cstat = cost_status(costs)
    th = None
    if theory:
        tnet = compute_net(theory.get("buy_price"), (theory.get("sell_row") or {}).get("price"), costs)
        th = {"net_profit": tnet, "state": net_state(tnet), "buy_price": theory.get("buy_price"),
              "sell": sell_view(theory.get("sell_row")), "buy_basis": theory.get("buy_basis", "")}
    return {"class": cls, "reasons": list(dict.fromkeys(reasons)), "buy": buy,
            "sell": sell_view(sell_row), "costs": costs, "cost_status": cstat,
            "net_profit": net_now, "net_state": net_state(net_now),
            "net_profit_verified": net_now if cstat == "all_verified" else None,
            "theoretical": th, "points_reference": None}


def summarize_hierarchy(items: list) -> dict:
    """①〜⑩（カテゴリ1つ分）。各 item は classify の結果に必要な印をつけたもの。

    ⑤ = ③ かつ ④、⑥ ⊆ ⑤、⑦ ⊆ ⑥、⑧ ⊆ ⑦、⑨ ⊆ ⑧ になるよう、すべて前の集合を絞って作る。
    """
    s3 = [i for i in items if i["buy_now"]]
    s4 = [i for i in items if i["sell_fresh"] and i.get("sell")]
    s5 = [i for i in s3 if i["sell_fresh"] and i.get("sell")]
    s6 = [i for i in s5 if i["net_profit"] is not None]
    s7 = [i for i in s6 if i["net_profit"] > 0]
    s8 = [i for i in s7 if i["net_profit"] >= 10000]
    s9 = [i for i in s8 if i["net_profit"] >= 30000]
    v6 = [i for i in s6 if i.get("cost_status") == "all_verified"]
    e6 = [i for i in s6 if i.get("cost_status") == "estimate_included"]
    th = [i for i in items if i.get("theoretical") and i["theoretical"]["net_profit"] is not None]
    cond = [i for i in items if i["class"] == "B" and i["net_profit"] is not None]
    return {
        "monitored": len(items),
        "fresh_acquired": sum(1 for i in items if i["fresh_any"]),
        "buy_now": len(s3), "valid_new_buyback": len(s4), "buy_and_sell": len(s5),
        "net_computable": len(s6), "net_positive": len(s7),
        # 経費の確認状況で分ける（標準の見積額を含む利益と、全費用が根拠つきの利益は別集計）
        "net_computable_estimate_costs": len(e6), "net_positive_estimate_costs": sum(1 for i in e6 if i["net_profit"] > 0),
        "net_computable_verified_costs": len(v6), "net_positive_verified_costs": sum(1 for i in v6 if i["net_profit"] > 0), "net_ge_10000": len(s8), "net_ge_30000": len(s9),
        "multi_independent_buyback": sum(1 for i in items if i["independent_sources"] >= 2),
        "class_counts": {k: sum(1 for i in items if i["class"] == k) for k in "CBED"},
        "theoretical_computable": len(th),
        "theoretical_positive": sum(1 for i in th if i["theoretical"]["net_profit"] > 0),
        "theoretical_ge_10000": sum(1 for i in th if i["theoretical"]["net_profit"] >= 10000),
        "theoretical_ge_30000": sum(1 for i in th if i["theoretical"]["net_profit"] >= 30000),
        "conditional_computable": len(cond),
        "conditional_positive": sum(1 for i in cond if i["net_profit"] > 0),
    }
