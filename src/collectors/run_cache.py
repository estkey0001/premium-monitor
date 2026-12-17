# -*- coding: utf-8 -*-
"""同じ実行の中で、同じ URL の取得結果（本文）を再利用するための非公開のキャッシュ。

recheck_official と collect_retail_stock が同じ公式ページを別々に取りに行かないようにする（二重アクセスの防止）。
- 置き場は .private/run_cache/（gitignore 済み。公開リポジトリに入れない）。生 HTML なので公開してはいけない
- 取得に成功した本文だけを保存する。失敗（403・429・robots 禁止）は保存しない（再利用して「取れた」ことにしない）
- 保存・再利用とも、公開許可台帳（data/publication_ledger.json）で、その URL の取得元に保存（storage_allowed）・取得・内部利用の許可が（3つとも）
  あるときだけ。台帳に載らない・未承認・期限切れの取得元の本文は、保存せず、再利用もしない（許可の失効後は既存のキャッシュも使わない）
- 古いキャッシュは使わない（max_age_sec。既定は30分＝同じ定時実行の中だけ）。取得時刻も返す
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_MAX_AGE_SEC = 1800
# 保存した取得時刻と今の時計のずれの許容。これを超える未来は採らず、許容内でも「今」に丸める
# （「実際より新しい取得時刻」が返らない。呼び出し元＝公式の再確認・販売店の取得のどちらも、この共通処理を通る）
CLOCK_SKEW_SEC = 300


def valid_epoch(v) -> bool:
    """取得時刻として読める値か（有限の正の数。bool・NaN・無限大・0以下・文字列は不可）。"""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def _dir() -> Path:
    return Path(os.environ.get("RUN_CACHE_DIR") or ROOT / ".private" / "run_cache")


def _path(url: str) -> Path:
    return _dir() / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")


def _permitted(url: str, ledger, need_store: bool) -> bool:
    """URL の取得元（公式ドメインが一致する台帳の取得元）が、必要な許可をすべて持つか。一致する取得元が複数なら、全部が許可しているときだけ。"""
    from datetime import datetime

    from src.market import publication_guard as pg
    from src.tcg.models import JST
    led = pg.load_ledger() if ledger == "load" else ledger
    ids = pg.sources_for_url(led, url)
    if not ids:
        return False
    now = datetime.now(JST)                       # 許可は実際の現在時刻で確かめる（引数の now はキャッシュの鮮度の計算だけに使う）
    check = pg.can_store if need_store else pg.can_use_internally
    return all(check(led, i, now) for i in ids)


def put(url: str, body: str, now: float | None = None, ledger="load") -> bool:
    """本文を保存する。保存の許可が無い取得元は保存しない（False）。"""
    now = now if now is not None else time.time()
    if not body or not valid_epoch(now) or now > time.time() + CLOCK_SKEW_SEC or not _permitted(url, ledger, True):
        return False                                    # 不正・未来（許容超え）の取得時刻は保存しない
    p = _path(url)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"url": url, "fetched_at": min(now, time.time()), "body": body},
                            ensure_ascii=False), encoding="utf-8")
    return True


def get(url: str, max_age_sec: float = DEFAULT_MAX_AGE_SEC, now: float | None = None, ledger="load"):
    """(本文, 取得時刻の epoch 秒)。無い・古い・壊れている・許可が失効しているときは (None, None)。"""
    if not _permitted(url, ledger, True):          # 再利用にも、保存の許可が要る（保存の許可だけが失効したキャッシュも使わない）
        return None, None
    try:
        d = json.loads(_path(url).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    at = d.get("fetched_at")
    if d.get("url") != url or not valid_epoch(at) or not d.get("body"):
        return None, None
    cur = now if now is not None else time.time()
    if not valid_epoch(cur) or at > cur + CLOCK_SKEW_SEC or cur - at > max_age_sec:
        return None, None
    return d["body"], min(at, cur)                      # 許容内の未来でも「いま」より新しい取得時刻は返さない
