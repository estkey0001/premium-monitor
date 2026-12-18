# -*- coding: utf-8 -*-
"""価格・在庫だけを確認する軽量な処理の判定部分（ネットワークに出ない。純粋な関数）。

Daily LP Update（約2時間・1日1回）を何度も回さず、許可された取得元の販売ページだけを短い間隔で確認するための部品。
在庫の有効期間（IN_STOCK は3時間）は延ばさない。取得件数を増やすのは「取得の頻度」と「取得元の追加」であって、期限の延長ではない。

購入側の状態を、次の5つに分けて扱う（混ぜない）:
  buy_now            現在購入できる（IN_STOCK で、最後の確認が有効期間内）
  seen_in_stock_24h  過去24時間に在庫を確認した（いまは有効期間を過ぎた。購入できるとは言わない）
  restocked          在庫が復活した（直近の確認が IN_STOCK で、その前の確定状態が OUT_OF_STOCK。復活の時刻が24時間以内）
  reservation        予約・抽選の受付中（購入できる在庫ではない）
  out_of_stock / unknown
通知は配信しない。通知の候補には notify=False を付け、同じ内容の候補を繰り返さない（重複防止の台帳）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from src.market import availability_classifier as ac

IN_STOCK, OUT_OF_STOCK, RESERVATION, UNKNOWN = "IN_STOCK", "OUT_OF_STOCK", "RESERVATION", "UNKNOWN"
KINDS = ("buy_now", "seen_in_stock_24h", "restocked", "reservation", "out_of_stock", "unknown")
SEEN_WINDOW_H = 24.0
DEDUPE_COOLDOWN_H = 12.0
MIN_INTERVAL_MIN = 30.0                        # 同じ販売店への確認の最短間隔（polite の取得元ごとの間隔とは別に、実行をまたいで守る）
IN_STOCK_TTL_H = ac.TTL_HOURS[ac.IN_STOCK]     # 延長しない（availability_classifier と同じ値）


def _dt(v):
    try:
        d = datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else None


def buy_state(entry: dict, now: datetime) -> dict:
    """在庫履歴の1行（販売店×商品）の購入側の状態。{kind, checked_at, valid_until, state}。時刻が読めない・未来は unknown。"""
    st = str(entry.get("state") or UNKNOWN)
    at = _dt(entry.get("last_checked_at"))
    out = {"kind": "unknown", "state": st, "checked_at": at.isoformat(timespec="seconds") if at else None, "valid_until": None}
    if at is None or at > now + timedelta(minutes=5):
        return out
    age = now - at
    if st == IN_STOCK:
        out["valid_until"] = (at + timedelta(hours=IN_STOCK_TTL_H)).isoformat(timespec="seconds")
        if age <= timedelta(hours=IN_STOCK_TTL_H):
            rs = _dt(entry.get("restocked_at"))
            out["kind"] = "restocked" if rs and rs == at and age <= timedelta(hours=SEEN_WINDOW_H) else "buy_now"
            if out["kind"] == "restocked":
                out["also_buy_now"] = True              # 復活した直後は、現在購入できる状態でもある
        elif age <= timedelta(hours=SEEN_WINDOW_H):
            out["kind"] = "seen_in_stock_24h"            # 有効期間は過ぎている。購入できるとは言わない
        return out
    if st == RESERVATION and age <= timedelta(hours=24):
        out["kind"], out["valid_until"] = "reservation", (at + timedelta(hours=24)).isoformat(timespec="seconds")
    elif st == OUT_OF_STOCK and age <= timedelta(hours=24):
        out["kind"], out["valid_until"] = "out_of_stock", (at + timedelta(hours=24)).isoformat(timespec="seconds")
    return out


def snapshot(entries) -> dict:
    """比較用の最小の記録（key → 状態・価格・確認時刻）。"""
    snap = {}
    for e in entries:
        if isinstance(e, dict) and e.get("key"):
            snap[e["key"]] = {"store_id": e.get("store_id"), "product_id": e.get("product_id"), "state": e.get("state"), "price": e.get("price") if isinstance(e.get("price"), int) else None,
                              "checked_at": e.get("last_checked_at")}
    return snap


def diff(prev: dict, cur: dict) -> list:
    """前回との差。価格の変化・在庫復活・売り切れ・新しく現れた行。前回が無ければ new だけ（変化とは言わない）。"""
    out = []
    for k, c in cur.items():
        p = prev.get(k)
        if p is None:
            out.append({"key": k, "kind": "new", "state": c["state"], "price": c["price"]})
            continue
        if c["checked_at"] == p.get("checked_at"):
            continue                                       # 新しい確認ではない（同じ取得結果を2回目の確認として数えない）
        if p.get("state") == OUT_OF_STOCK and c["state"] == IN_STOCK:
            out.append({"key": k, "kind": "restock", "price": c["price"]})
        elif p.get("state") == IN_STOCK and c["state"] == OUT_OF_STOCK:
            out.append({"key": k, "kind": "sold_out", "price": p.get("price")})
        if p.get("price") is not None and c["price"] is not None and p["price"] != c["price"]:
            out.append({"key": k, "kind": "price_change", "from": p["price"], "to": c["price"], "delta": c["price"] - p["price"]})
    return out


def _signature(cand: dict) -> str:
    b = cand.get("buy") or {}
    if cand.get("uses_unstorable"):                         # 保存を許可されていない取得元の価格に由来する値（利益額・買取価格）を、状態に残る文字列へ入れない
        return f"{cand.get('product_id')}|{b.get('source_url') or b.get('url')}|unstorable"
    return f"{cand.get('product_id')}|{b.get('source_url') or b.get('url')}|{b.get('price')}|{cand.get('net_profit')}"


def dedupe(ledger: dict, cands: list, now: datetime, cooldown_h: float = DEDUPE_COOLDOWN_H) -> tuple[list, dict]:
    """同じ内容（商品・購入先・購入価格・純利益）の候補は、cooldown_h の間は再び出さない。(新しく生成した候補, 更新した「生成した記録」の台帳)。
    台帳は「候補を生成した」記録であって「配信した」記録ではない（配信はしない。delivered は常に False）。台帳の値は {generated_at, store_id}。"""
    led = dict(ledger or {})
    fresh = []
    for c in cands:
        sig = _signature(c)
        v = led.get(sig)
        last = _dt(v.get("generated_at") if isinstance(v, dict) else v)
        if last is not None and now - last < timedelta(hours=cooldown_h):
            continue
        led[sig] = {"generated_at": now.isoformat(timespec="seconds"), "store_id": (c.get("buy") or {}).get("channel") or ""}
        fresh.append({**c, "generated": True, "notify": False, "delivered": False})
    cutoff = now - timedelta(hours=cooldown_h * 4)
    return fresh, {k: v for k, v in led.items() if (_dt(v.get("generated_at") if isinstance(v, dict) else v) or now) >= cutoff}


def due(attempts: dict, store_id: str, now: datetime, min_interval_min: float = MIN_INTERVAL_MIN) -> bool:
    """その販売店を今回確認してよいか（前回の試行から最短間隔を空ける。実行をまたいで守る）。"""
    last = _dt((attempts or {}).get(store_id))
    return last is None or now - last >= timedelta(minutes=min_interval_min)


class Pacer:
    """同じ取得元への取得の間隔（polite の MIN_INTERVAL・取得元の rate_limit）を、時計と待ちを注入して守る（テストでは実際に待たない）。
    実取得では polite_wait も同じ間隔を守るので、ここで待った後はそちらで二重に待たない。"""

    def __init__(self, fetch, source_of, sleep, monotonic, interval_sec_of=None):
        from src.collectors import polite
        self.fetch, self.source_of, self.sleep, self.monotonic = fetch, source_of, sleep, monotonic
        self.interval_of = interval_sec_of or (lambda s: max(polite.MIN_INTERVAL_SEC, (polite.source_rate_limit_sec(s) or 0) if s else 0))
        self.last: dict = {}
        self.waits: list = []

    def __call__(self, url: str):
        s = self.source_of(url)
        t = self.monotonic()
        if s in self.last:
            need = self.interval_of(s) - (t - self.last[s])
            if need > 0:
                self.sleep(need)
                self.waits.append((s, round(need, 3)))
        try:
            return self.fetch(url)
        finally:
            self.last[s] = self.monotonic()


class StopOnFailures:
    """取得元ごとの連続失敗で、この実行の中の取得をやめる（polite.ShopCutoff を使う）。403・429・robots 禁止は即停止。"""

    def __init__(self, fetch, source_of):
        from src.collectors.polite import ShopCutoff
        self.fetch, self.source_of, self.cut = fetch, source_of, ShopCutoff()

    def __call__(self, url: str):
        s = self.source_of(url)
        if self.cut.is_cut(s):
            return None, "stopped_after_failures"
        body, why = self.fetch(url)
        self.cut.record(s, body is not None, why)
        return body, why
