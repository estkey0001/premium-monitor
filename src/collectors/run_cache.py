# -*- coding: utf-8 -*-
"""同じ実行の中で、同じ URL の取得結果（本文）を再利用するための非公開のキャッシュ。

recheck_official と collect_retail_stock が同じ公式ページを別々に取りに行かないようにする（二重アクセスの防止）。
- 置き場は .private/run_cache/（gitignore 済み。公開リポジトリに入れない）。生 HTML なので公開してはいけない
- 取得に成功した本文だけを保存する。失敗（403・429・robots 禁止）は保存しない（再利用して「取れた」ことにしない）
- 古いキャッシュは使わない（max_age_sec。既定は30分＝同じ定時実行の中だけ）。取得時刻も返す
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_MAX_AGE_SEC = 1800


def _dir() -> Path:
    return Path(os.environ.get("RUN_CACHE_DIR") or ROOT / ".private" / "run_cache")


def _path(url: str) -> Path:
    return _dir() / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")


def put(url: str, body: str, now: float | None = None) -> None:
    if not body:
        return
    p = _path(url)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"url": url, "fetched_at": now if now is not None else time.time(), "body": body},
                            ensure_ascii=False), encoding="utf-8")


def get(url: str, max_age_sec: float = DEFAULT_MAX_AGE_SEC, now: float | None = None):
    """(本文, 取得時刻の epoch 秒)。無い・古い・壊れているときは (None, None)。"""
    try:
        d = json.loads(_path(url).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    at = d.get("fetched_at")
    if d.get("url") != url or not isinstance(at, (int, float)) or not d.get("body"):
        return None, None
    if (now if now is not None else time.time()) - at > max_age_sec or at > (now or time.time()) + 300:
        return None, None
    return d["body"], at
