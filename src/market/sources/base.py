# -*- coding: utf-8 -*-
"""情報源アダプターの共通部分。

守ること:
- 取得は公開許可台帳（publication_guard）で承認された取得元だけ。台帳が無い・未登録・未承認・期限切れは、通信せずに拒否する（既定は拒否）。
- 取得は polite.py の作法を通す（robots.txt・同じドメインの間隔・正直な User-Agent）。ブラウザを名乗らない。ブロックの後に別の手段で取り直さない。
- 401・403・429 を「在庫切れ」「価格 0 円」「データなし」にしない（`SourceBlocked` で止める）。
- 認証情報（API キー）は環境変数からだけ読む。ログ・出力・保存・例外に値を出さない。
- AI は台帳を承認しない。承認は人が根拠 URL の規約を確認して行う。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Callable, Optional

from src.market import publication_guard as pg


class SourceNotApproved(RuntimeError):
    """台帳が、この取得元の取得を許可していない（通信していない）。"""


class SourceBlocked(RuntimeError):
    """401・403・429・robots の拒否など。データなしとは区別して止める。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class MissingCredential(RuntimeError):
    """必要な環境変数が無い（値は出さない。名前だけ）。"""


def require_env(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise MissingCredential(f"環境変数 {name} が未設定")
    return v


def approved(ledger, source_id: str, now: Optional[datetime] = None) -> bool:
    return pg.can_fetch(ledger, source_id, now) and pg.can_use_internally(ledger, source_id, now)


def guarded_get(url: str, *, source_id: str, ledger, now: Optional[datetime], http_get: Callable, headers: Optional[dict] = None,
                robots_check: Optional[Callable[[str], str]] = None, wait: Optional[Callable[[str, str], float]] = None):
    """承認 → robots → 間隔 → 取得、の順。http_get(url, headers) は (status, body) を返す。status が 200 以外は例外にする。"""
    if not approved(ledger, source_id, now):
        raise SourceNotApproved(f"{source_id}: 台帳が取得を許可していない")
    if robots_check is None or wait is None:
        from src.collectors import polite
        robots_check = robots_check or polite.robots_block_reason
        wait = wait or polite.polite_wait
    why = robots_check(url)
    if why:
        raise SourceBlocked(why)
    wait(url, source_id)
    status, body = http_get(url, headers or {})
    if status in (401, 403):
        raise SourceBlocked(f"http_{status}")
    if status == 429:
        raise SourceBlocked("rate_limited_429")
    if status != 200:
        raise SourceBlocked(f"http_{status}")
    return body
