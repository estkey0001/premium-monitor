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


# --- 販売経路の状態の登録の検証 ---------------------------------------------------
REGISTRY_MAX_AGE_DAYS = 90          # 確認日からの既定の有効期限（登録側の valid_days がこれより短ければそちら）
CONFIRM_METHODS = ("human", "programmatic_verified")   # 人による確認／公式の機械可読な一次情報のプログラム確認（区別して記録）


def _parse_dt(v):
    from datetime import timezone as _tz
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=_tz(timedelta(hours=9)))


def _domain_ok(host: str, domains) -> bool:
    return bool(host) and any(host == d or host.endswith("." + d) for d in (str(x).lower().lstrip(".") for x in domains or []))


def validate_registry_entry(e, row, now: datetime | None, product: dict | None = None) -> tuple[bool, str]:
    """販売経路の状態の登録を採用してよいか。(可否, 不採用の理由)。

    確認日が読めて未来でなく期限内／承認済み／確認方法が人 or 一次情報のプログラム確認（AI の調査を human_confirmed にしない）／
    根拠URLが https で公式ドメイン／行の販売経路が公式ドメイン／対象商品または対象カテゴリが範囲内／
    同じ販売店の中古・整備済み品を含まない（new_only）。
    ドメイン全体が新品専用でなくてもよい: 適用URLパス（applicable_paths）に載り、除外URLパス（excluded_paths。整備品・中古・
    アウトレット）に載らない行だけに効く。商品ID・SKU（product_ids / skus）は範囲に含まれる行だけ。
    登録の項目: seller / domains / applicable_paths / excluded_paths / scope(product_ids・categories・skus) / new_basis /
    unopened_basis / evidence_url / verified_at / confirmation / valid_days / status。
    新品（new）と新品未開封（unopened_basis に根拠URLがあるときだけ）を混同しない。
    """
    from urllib.parse import urlparse
    if not isinstance(e, dict):
        return False, "no_entry"
    if str(e.get("status") or "") != "approved":
        return False, "not_approved"
    conf = e.get("confirmation") if isinstance(e.get("confirmation"), dict) else {}
    method = conf.get("method")
    if method not in CONFIRM_METHODS:
        return False, "confirmation_method_unknown"
    if bool(conf.get("human_confirmed")) != (method == "human"):
        return False, "human_confirmed_inconsistent"       # プログラム・AI の確認を人の確認として記録しない
    verified = _parse_dt(e.get("verified_at"))
    if verified is None:
        return False, "verified_at_unparseable"
    now = now or datetime.now(verified.tzinfo)
    if verified > now + timedelta(minutes=5):
        return False, "verified_at_in_future"
    try:
        age_limit = min(float(e.get("valid_days") or REGISTRY_MAX_AGE_DAYS), REGISTRY_MAX_AGE_DAYS)
    except (TypeError, ValueError):
        return False, "valid_days_invalid"
    if now - verified > timedelta(days=age_limit):
        return False, "verification_expired"
    domains = e.get("domains") or []
    ev = urlparse(str(e.get("evidence_url") or ""))
    if ev.scheme != "https" or not _domain_ok((ev.hostname or "").lower(), domains):
        return False, "evidence_url_invalid"
    if not _domain_ok(row_domain(row), domains):
        return False, "channel_domain_mismatch"
    scope = e.get("scope") if isinstance(e.get("scope"), dict) else {}
    pid, cat = (product or {}).get("product_id") or (row or {}).get("product_id"), (product or {}).get("category")
    in_scope = (pid and pid in (scope.get("product_ids") or [])) or (cat and cat in (scope.get("categories") or []))
    if not in_scope:
        return False, "out_of_scope"
    if e.get("new_only") is not True:
        return False, "may_include_used_or_refurbished"
    from urllib.parse import urlparse as _up
    path = _up(str((row or {}).get("source_url") or (row or {}).get("url") or "")).path or "/"
    if any(path.startswith(x) for x in e.get("excluded_paths") or []):
        return False, "excluded_path"                       # 同じドメインの整備品・中古・アウトレットの経路
    applicable = e.get("applicable_paths")
    if applicable is not None and not any(path.startswith(x) for x in applicable):
        return False, "path_not_applicable"
    skus = scope.get("skus")
    if skus and str((row or {}).get("observed_model_number") or (row or {}).get("sku") or "") not in skus:
        return False, "sku_out_of_scope"
    return True, ""


def resolve_buy_condition(row, registry: dict | None, now: datetime | None = None, product: dict | None = None) -> tuple[str, str]:
    """購入側の状態と、その根拠。(状態, 根拠)。

    1. 行そのものに状態が書かれていればそれ（根拠 row）
    2. 無ければ、validate_registry_entry を通った販売経路の登録だけ（根拠 URL つき）
    3. どちらも無ければ unknown。新品未開封を補完しない。登録を採用しなかった理由は根拠欄に "registry_rejected:<理由>"
    registry: {channel_id: エントリ}。factory_sealed が True の登録は新品未開封として返す。
    """
    if not isinstance(row, dict):
        return COND_UNKNOWN, ""
    c = normalize_condition(row.get("condition"))
    if c != COND_UNKNOWN:
        return c, "row"
    e = (registry or {}).get(channel_id(row))
    if e is None:
        return COND_UNKNOWN, ""
    ok, why = validate_registry_entry(e, row, now, product)
    if not ok:
        return COND_UNKNOWN, f"registry_rejected:{why}"
    rc = normalize_condition(e.get("condition"))
    if rc == COND_UNKNOWN:
        return COND_UNKNOWN, "registry_rejected:condition_unreadable"
    ub = e.get("unopened_basis")
    if rc == NEW and isinstance(ub, dict) and str(ub.get("evidence_url") or "").startswith("https://"):
        rc = NEW_UNOPENED                                     # 未開封の根拠（公式の出荷の説明）があるときだけ。新品と混同しない
    by = (e.get("confirmation") or {}).get("method")
    return rc, f"channel_registry:{by}:{e['evidence_url']}"


def buyback_condition_ok(cond: str, sell_row) -> tuple[bool, str]:
    """購入側の状態が、買取側の条件と照合できるか。(可否, 理由)。
    買取の条件が「新品未開封」（または不明）なら、購入側も未開封と確認できた状態だけ。新品（開封の有無が不明）は不可。
    買取の条件が「新品」と明記されていれば新品でよい。"""
    if cond == NEW_UNOPENED:
        return True, ""
    if cond == NEW:
        need = normalize_condition((sell_row or {}).get("condition"))
        if need == NEW:
            return True, ""
        return False, "new_not_proven_unopened"
    return False, ""


def row_domain(row) -> str:
    from urllib.parse import urlparse
    u = (row or {}).get("source_url") or (row or {}).get("url") or ""
    return (urlparse(str(u)).hostname or "").lower()


def _is_closed_row(row, closed_domains) -> bool:
    """この行の販売経路で終了が確認されているか（状態が終了、または終了の根拠と同じドメイン）。"""
    d = row_domain(row)
    return str((row or {}).get("state")) in ("SALE_ENDED", "LOTTERY_CLOSED") or (bool(d) and d in set(closed_domains or ()))


def pick_buy_row_detail(stock_rows: list, now: datetime, hours: float, closed_domains=(), *, target=None, registry=None,
                        product=None, stock_ttl_hours=None):
    """購入側の行を1件選ぶ。戻り値: (行, 現在購入可能か, 表示行が不適格な理由の一覧)。

    適格性の規則は purchase_eligibility.evaluate の1か所（在庫の期限と価格の期限は別・識別子の観測・状態・会員限定・
    価格異常・最新の取得の失敗）。適格な行から送料込みの総額が最小のものを選ぶ。不適格な最安値は除かれ、次に安い適格な行が選ばれる。
    適格な行が無ければ「いちばん近い状態の行」を表示用に1件だけ返す（現在購入可能ではない。価格や日時を別の行から借りない）。
    同じ販売経路で販売終了・抽選終了が確認されているものは、古い IN_STOCK があっても採用しない。
    """
    from src.market import purchase_eligibility as pe
    all_rows = [r for r in stock_rows if isinstance(r, dict)]
    rows = [r for r in all_rows if not _is_closed_row(r, closed_domains)]
    best, results = pe.choose(rows, now=now, price_hours=hours, stock_ttl_hours=stock_ttl_hours, target=target,
                              registry=registry, product=product, closed_domains=closed_domains)
    if best is not None:
        return best, True, []
    rows = rows or all_rows            # 表示用。閉じた経路の行は「現在購入可能」には数えない
    priced = [r for r in rows if _money(r.get("price"))]
    pool = priced or rows
    if not pool:
        return None, False, []
    in_stock = [r for r in pool if str(r.get("state")) == "IN_STOCK"]
    disp = (min(in_stock, key=lambda r: _money(r.get("price")) or 10 ** 12) if in_stock
            else max(pool, key=lambda r: str(r.get("last_checked_at") or "")))
    why = next((x["reasons"] for x in results if x["row"] is disp), [])
    return disp, False, why


def pick_buy_row(stock_rows: list, now: datetime, hours: float, closed_domains=(), **kw):
    """pick_buy_row_detail の (行, 現在購入可能か)。"""
    row, ok, _why = pick_buy_row_detail(stock_rows, now, hours, closed_domains, **kw)
    return row, ok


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
            "condition": condition, "condition_basis": condition_basis, "channel": channel_id(row), "store_id": str(row.get("store_id") or ""), "stock_state": row.get("state") or "UNKNOWN",
            "price_observed_at": row.get("price_observed_at") or "", "stock_checked_at": row.get("last_checked_at") or "",
            "source_url": row.get("source_url") or row.get("url") or ""}


def sell_view(row, model_number: str = "") -> dict:
    if not row:
        return {}
    return {"price": _money(row.get("price")), "store": row.get("source_name") or "",
            "product_id": row.get("product_id") or "", "model_number": model_number,
            "condition": row.get("condition") or "", "observed_at": row.get("observed_at") or "",
            "source_url": row.get("item_url") or row.get("source_url") or "",
            "source_id": row.get("source_id") or "", "price_type": row.get("canonical_price_type") or row.get("price_type") or "",
            "obs_key": __import__("src.market.observation_id", fromlist=["x"]).observation_key(row)}      # 同一観測の保証（逆引きが同じ観測かを機械的に確かめる）


def classify(*, buy_row, buy_now: bool, sell_row, sell_fresh: bool, availability: str, retail_ended: bool,
             costs: dict, now: datetime, hours: float, theory: dict | None = None,
             condition_registry: dict | None = None, closed_domains=(), product: dict | None = None) -> dict:
    """1商品の区分を決める。入力はすべて「選ばれた1行」の値（行をまたいで混ぜない）。

    availability は actionability の値（無ければ ""）。retail_ended は公式の販売終了の確認。
    終了（E）は、選ばれた購入側の販売経路で終了が確認されたときだけ。別の経路の通常販売までは無効にしない。
    購入側の状態は補完しない（resolve_buy_condition）。新品の買取と比べられない状態・不明は C・B にしない。
    theory は理論上の利益（A）。{"buy_price", "sell_row"} を渡すと、購入側が公式定価・売値が有効な買取行で別に計算する。
    """
    reasons = []
    cond, cond_basis = resolve_buy_condition(buy_row, condition_registry, now, product)
    buy = buy_view(buy_row, condition=cond, condition_basis=cond_basis)
    net_now = compute_net(buy.get("price"), (sell_row or {}).get("price"), costs) if buy_row and sell_row else None
    state = str(buy.get("stock_state") or "UNKNOWN")
    closure = availability in CLOSED or retail_ended
    scoped = (buy_row is None) or _is_closed_row(buy_row, closed_domains) or state in ("LOTTERY", "SALE_ENDED")
    if closure and not scoped:
        reasons.append("closure_on_other_channel_ignored")
    cond_ok, cond_why = buyback_condition_ok(cond, sell_row)

    if (closure and scoped) or state == "SALE_ENDED":
        cls = "E"
        reasons.append(availability.lower() if availability in CLOSED else "sale_ended")
    elif buy_row and _money(buy.get("price")) and not cond_ok:
        cls = "D"
        reasons.append(cond_why or ("buy_condition_unknown" if cond == COND_UNKNOWN else f"buy_condition_mismatch:{cond}"))
        if cond_basis.startswith("registry_rejected:"):
            reasons.append(cond_basis)
        if not sell_row:
            reasons.append("no_valid_sell_price")
    elif buy_now and _money((sell_row or {}).get("price")) and sell_fresh and costs_total(costs) is not None:
        cls = "C"
    elif _money((sell_row or {}).get("price")) and sell_fresh and buy_row and _money(buy.get("price")) and (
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
