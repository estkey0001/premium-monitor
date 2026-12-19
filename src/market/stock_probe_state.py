# -*- coding: utf-8 -*-
"""価格・在庫の軽量監視（scripts/stock_probe.py）の状態の保存（ネットワークに出ない。純粋な関数）。

プロセスをまたいで引き継ぐ状態（schema とバージョン付き。壊れた・未知のものは安全に初期化して理由を返す）:
  stores                店舗ごと: last_attempt_at（最終試行）/ consecutive_failures（連続失敗）/ next_allowed_at（次に取得してよい日時。失敗が続くと指数的に延びる）
  products              店舗×商品のキーごと: last_attempt_at / last_fetched_at（最後に取得できた日時）/ last_attempt_ok / last_failure_reason
  snapshot              前回との差を取るための最小の記録
  price_history / stock_history / restock_history   変化があったときだけ追記（上限あり）
  candidates_generated  通知候補を「生成した」記録（重複防止の台帳）。配信した記録ではない
  candidates_delivered  通知候補を「配信した」記録。この処理は配信しないので常に空
保存許可の失効: 台帳で保存・利用できない取得元の行は、読み込んだ後に使わず、次の保存で書き戻さない（prune）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

SCHEMA = "stock_probe_state"
VERSION = 2
MAX_LIST = 500
BACKOFF_CAP_MIN = 24 * 60          # 失敗が続いても、次の取得までの待ちはこれ以上に延ばさない（再開できなくならないように）
LISTS = ("price_history", "stock_history", "restock_history")


def empty() -> dict:
    return {"schema": SCHEMA, "version": VERSION, "updated_at": "", "stores": {}, "products": {}, "snapshot": {},
            "price_history": [], "stock_history": [], "restock_history": [],
            "candidates_generated": {}, "candidates_delivered": {}}


def normalize(state) -> tuple[dict, dict]:
    """(使える状態, {status: new|loaded|reset, reason})。空は新規。schema・バージョンが違う・形が壊れているものは初期化する。"""
    if not state:
        return empty(), {"status": "new", "reason": "no_previous_state"}
    if not isinstance(state, dict):
        return empty(), {"status": "reset", "reason": "state_not_an_object"}
    if state.get("schema") != SCHEMA:
        return empty(), {"status": "reset", "reason": "unknown_or_legacy_schema"}
    if state.get("version") != VERSION:
        return empty(), {"status": "reset", "reason": f"unsupported_version:{state.get('version')}"}
    base = empty()
    for k, default in base.items():
        v = state.get(k, default)
        if type(v) is not type(default):
            return empty(), {"status": "reset", "reason": f"malformed_field:{k}"}
        base[k] = v
    if state.get("candidates_delivered"):
        base["candidates_delivered"] = {}          # この処理は配信しない。配信済みの記録は作らない・引き継がない
    return base, {"status": "loaded", "reason": ""}


def load(path) -> tuple[dict, dict]:
    import json
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return empty(), {"status": "new", "reason": "no_state_file"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty(), {"status": "reset", "reason": "unreadable_or_corrupt_json"}
    return normalize(data)


def atomic_write(path, text: str) -> None:
    """一時ファイルに書いて fsync してから置き換える（書き込み途中・電源断のファイルを別プロセスが読まないように）。失敗しても元のファイルは壊れず、一時ファイルを残さない。"""
    import os
    import tempfile
    from pathlib import Path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(path, state: dict) -> None:
    import json
    atomic_write(path, json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True))


class LockBusy(RuntimeError):
    """別のプロセスが状態を更新中（待ち時間を過ぎた）。"""


def exclusive(path, timeout_s: float = 30.0):
    """状態ディレクトリの排他ロック（読む→判定→保存の全体を 1 つのプロセスだけが行う。別プロセスの更新を上書きしない）。
    使い方: with exclusive(dir/'.lock'): ...。ロックはプロセスの終了・異常終了で OS が解放する（残骸で永久に塞がらない）。"""
    import contextlib
    import fcntl
    import time
    from pathlib import Path

    @contextlib.contextmanager
    def _cm():
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a+") as f:
            end = time.monotonic() + timeout_s
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= end:
                        raise LockBusy(f"state_locked:{p.name}") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
    return _cm()


def _dt(v):
    try:
        d = datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else None


def store_of_key(key: str) -> str:
    """在庫履歴のキー retail:<product_id>:<store_id> の店舗。"""
    return str(key).rsplit(":", 1)[-1] if str(key).startswith("retail:") else ""


def prune(state: dict, history: dict, ledger, now: datetime) -> dict:
    """台帳で保存・利用できない取得元（台帳に無い・失効・内部利用不可）の行を、状態と履歴から外す（メモリ上だけ。ファイルは次の保存で書き換わる）。
    外した件数（種類 → 件数）を返す。"""
    from src.market import publication_guard as pg
    memo: dict = {}

    def ok(sid) -> bool:
        sid = str(sid or "")
        if sid not in memo:
            memo[sid] = bool(sid) and pg.can_store(ledger, sid, now)
        return memo[sid]
    out: dict = {}

    def bump(kind, n):
        if n:
            out[kind] = out.get(kind, 0) + n
    ents = history.get("entries") or {}
    keep = {k: e for k, e in ents.items() if ok(e.get("store_id") or store_of_key(k))}
    bump("history_entries", len(ents) - len(keep))
    history["entries"] = keep
    evs = history.get("events") or []
    kept_ev = [e for e in evs if ok(e.get("store_id") or store_of_key(e.get("key")))]
    bump("history_events", len(evs) - len(kept_ev))
    history["events"] = kept_ev
    for name in ("stores",):
        d = state[name]
        kept = {k: v for k, v in d.items() if ok(k)}
        bump(name, len(d) - len(kept))
        state[name] = kept
    for name in ("products", "snapshot"):
        d = state[name]
        kept = {k: v for k, v in d.items() if ok((v or {}).get("store_id") or store_of_key(k))}
        bump(name, len(d) - len(kept))
        state[name] = kept
    for name in LISTS:
        rows = state[name]
        kept = [r for r in rows if ok(r.get("store_id") or store_of_key(r.get("key")))]
        bump(name, len(rows) - len(kept))
        state[name] = kept
    cg = state["candidates_generated"]
    kept = {k: v for k, v in cg.items() if isinstance(v, dict) and ok(v.get("store_id"))}
    bump("candidates_generated", len(cg) - len(kept))
    state["candidates_generated"] = kept
    return out


def backoff_minutes(consecutive_failures: int, base_min: float) -> float:
    """失敗が続いたときの次の取得までの待ち（分）。base × 2^回数（上限 BACKOFF_CAP_MIN）。"""
    n = max(int(consecutive_failures), 1)
    return min(BACKOFF_CAP_MIN, base_min * (2 ** min(n, 12)))


def next_allowed(state: dict, store_id: str):
    return _dt((state["stores"].get(store_id) or {}).get("next_allowed_at"))


def record_store_attempt(state: dict, store_id: str, ok: bool, reason: str, now: datetime, base_min: float) -> None:
    s = state["stores"].setdefault(store_id, {"last_attempt_at": "", "consecutive_failures": 0, "next_allowed_at": "",
                                             "last_failure_reason": ""})
    s["last_attempt_at"] = now.isoformat(timespec="seconds")
    if ok:
        s.update(consecutive_failures=0, next_allowed_at="", last_failure_reason="")
        return
    s["consecutive_failures"] = int(s.get("consecutive_failures") or 0) + 1
    s["last_failure_reason"] = reason
    s["next_allowed_at"] = (now + timedelta(minutes=backoff_minutes(s["consecutive_failures"], base_min))).isoformat(timespec="seconds")


def record_product_attempt(state: dict, key: str, store_id: str, product_id: str, ok: bool, reason: str, now: datetime) -> None:
    p = state["products"].setdefault(key, {"store_id": store_id, "product_id": product_id, "last_attempt_at": "",
                                           "last_fetched_at": "", "last_attempt_ok": None, "last_failure_reason": ""})
    stamp = now.isoformat(timespec="seconds")
    p.update(store_id=store_id, product_id=product_id, last_attempt_at=stamp, last_attempt_ok=bool(ok),
             last_failure_reason="" if ok else (reason or "unknown_failure"))
    if ok:
        p["last_fetched_at"] = stamp


def record_events(state: dict, events: list, cur: dict) -> None:
    """前回との差から、価格・在庫・在庫復活の履歴に追記する（変化があったときだけ）。"""
    for ev in events:
        k = ev["key"]
        c = cur.get(k) or {}
        sid, at = c.get("store_id") or store_of_key(k), c.get("checked_at")
        base = {"key": k, "store_id": sid, "at": at}
        kind = ev["kind"]
        if kind == "new":
            state["stock_history"].append({**base, "state": ev.get("state"), "kind": "new"})
            if ev.get("price") is not None:
                state["price_history"].append({**base, "from": None, "to": ev["price"]})
        elif kind == "restock":
            state["stock_history"].append({**base, "state": "IN_STOCK", "kind": "restock"})
            state["restock_history"].append({**base, "price": ev.get("price")})
        elif kind == "sold_out":
            state["stock_history"].append({**base, "state": "OUT_OF_STOCK", "kind": "sold_out"})
        elif kind == "price_change":
            state["price_history"].append({**base, "from": ev["from"], "to": ev["to"]})
    for name in LISTS:
        state[name] = state[name][-MAX_LIST:]
