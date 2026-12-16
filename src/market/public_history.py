"""公開の在庫履歴を、いまの公開許可で作り直す。

前回の公開履歴（exports/stock_history/latest.json）には、前回の許可で入れた販売店の行・価格・URL・再入荷の
イベントが残っている。今回の観測だけを許可判定しても、許可が失効した取得元の過去の行が公開され続けてしまう。
そこで、読み込んだ履歴のすべての行（entries）とイベント（events）を、現在の台帳で評価し直す。

- 販売店の行（source_type == retail_store）だけが対象。公式・TCG の行は別の経路なので触らない
- 保存許可・在庫の公開許可のどちらかが無い、台帳に無い、店舗が特定できない行・イベントは捨てる（公開側から消すだけで、
  非公開の内部履歴には触らない）
- 残す行も、価格・送料は個別価格の公開許可があるときだけ、URL は URL の公開許可があるときだけにする
- 取得が失敗した・観測が0件の実行でも、この評価し直しは必ず行う（許可の失効は取得の成否と無関係）
"""

from __future__ import annotations

from datetime import datetime

from src.market import publication_guard as pg

RETAIL = "retail_store"
# 在庫の履歴そのものの項目（在庫の公開許可があるときだけ）
LIFECYCLE_FIELDS = ("state", "previous_state", "last_definite_state", "last_checked_at", "restocked_at",
                    "first_seen_in_stock_at")
EVENT_FIELDS = ("key", "kind", "previous_state", "new_state", "transition_at", "product_id", "product_name",
                "store", "source", "store_id")


def _entry_public(entry: dict, ledger, now: datetime) -> dict | None:
    sid = str(entry.get("store_id") or "")
    if not sid or not pg.can_publish_stock(ledger, sid, now):
        return None                                   # 在庫の公開許可が無い履歴は出さない（価格だけの許可でも出さない）
    row = pg.public_row(entry, ledger, sid, now)
    if row is None:
        return None
    out = dict(row)
    for k in LIFECYCLE_FIELDS:
        if k in entry:
            out[k] = entry[k]
    out["store_id"], out["source_type"] = sid, RETAIL
    return out


def reevaluate(history: dict, ledger, now: datetime) -> dict:
    """履歴（dict）を現在の公開許可で作り直して返す（元の dict は変えない）。"""
    entries = history.get("entries") or {}
    kept: dict = {}
    store_of: dict = {}
    for key, e in entries.items():
        if e.get("source_type") != RETAIL:
            kept[key] = e
            continue
        store_of[key] = str(e.get("store_id") or "")
        out = _entry_public(e, ledger, now)
        if out is not None:
            kept[key] = out
    events = []
    for ev in history.get("events") or []:
        if ev.get("source") != RETAIL:
            events.append(ev)
            continue
        sid = str(ev.get("store_id") or store_of.get(ev.get("key")) or "")
        if sid and ev.get("key") in kept and pg.can_publish_stock(ledger, sid, now):
            events.append({k: ev[k] for k in EVENT_FIELDS if k in ev})
    out_h = dict(history)
    out_h["entries"], out_h["events"] = kept, events
    return out_h
