# -*- coding: utf-8 -*-
"""在庫の三値判定（in_stock / out_of_stock / preorder / backorder / unknown）と、状態ごとの有効期限。

changedetection.io（Apache-2.0）の考え方（schema.org の availability を表で読む・メタデータの在庫ありを売り切れ表示で
上書きする・フィルタ失敗の連続回数）を参考に、このプロジェクトの方針（不明を在庫なしにしない）に合わせて自作した。コードは転載していない。
既存の normalize_stock 系は変えない。新しい取得処理がこの関数を使う想定の部品。

- 構造化データ（availability）を完全一致の表で読む。矛盾・未知の値は unknown
- 画面の短い要素（ボタン・在庫欄。80文字以下）の語を次に見る。ページ全文は見ない（関連商品の「売り切れ」で全体を False にしない）
- 構造化データと画面が食い違えば unknown（片方が「購入できる」、もう一方が「売り切れ」）
- 取得失敗・非200・要素なしは unknown
"""
from __future__ import annotations

from datetime import datetime, timedelta

IN_STOCK, OUT_OF_STOCK, PREORDER, BACKORDER, UNKNOWN = "in_stock", "out_of_stock", "preorder", "backorder", "unknown"

_SCHEMA = {
    "instock": IN_STOCK, "limitedavailability": IN_STOCK, "onlineonly": IN_STOCK, "instoreonly": IN_STOCK,
    "outofstock": OUT_OF_STOCK, "soldout": OUT_OF_STOCK, "discontinued": OUT_OF_STOCK,
    "preorder": PREORDER, "presale": PREORDER, "backorder": BACKORDER,
}
# 短い要素の語（完全一致・先頭一致のみ）。「予約する」は購入できる在庫ありではなく preorder
_SHORT_OUT = ("在庫切れ", "売り切れ", "売切れ", "品切れ", "在庫なし", "販売終了", "SOLD OUT", "Sold out")
_SHORT_IN = ("カートに入れる", "買い物かごに入れる", "在庫あり", "今すぐ購入", "Add to cart", "Add to Cart")
_SHORT_PRE = ("予約する", "予約受付中", "予約注文")
_SHORT_BACK = ("お取り寄せ", "入荷待ち", "取り寄せ")
MAX_SHORT = 80


def _schema_state(value) -> str:
    v = str(value or "").lower().replace("https://schema.org/", "").replace("http://schema.org/", "").replace(" ", "")
    return _SCHEMA.get(v, UNKNOWN)


def _short_state(texts) -> str:
    """短い要素の文言から1つの状態。複数の食い違う状態があれば unknown。"""
    found = set()
    for t in texts or []:
        t = (t or "").strip()
        if not t or len(t) > MAX_SHORT:
            continue
        for words, st in ((_SHORT_OUT, OUT_OF_STOCK), (_SHORT_IN, IN_STOCK), (_SHORT_PRE, PREORDER), (_SHORT_BACK, BACKORDER)):
            if any(t == w or t.startswith(w) for w in words):
                found.add(st)
    return found.pop() if len(found) == 1 else UNKNOWN


def classify_availability(*, schema_availability=None, short_texts=None, http_status: int | None = 200,
                          fetch_ok: bool = True) -> tuple[str, str]:
    """(状態, 理由)。失敗・非200・根拠なし・矛盾は unknown（在庫なしにしない）。"""
    if not fetch_ok or http_status != 200:
        return UNKNOWN, "fetch_failed_or_non_200"
    s = _schema_state(schema_availability) if schema_availability else UNKNOWN
    t = _short_state(short_texts)
    if s == UNKNOWN and t == UNKNOWN:
        return UNKNOWN, "no_evidence"
    if s != UNKNOWN and t != UNKNOWN and s != t:
        return UNKNOWN, "conflict_schema_vs_visible"
    return (s if s != UNKNOWN else t), ("schema" if s != UNKNOWN else "visible_short_text")


# 状態ごとの有効期限（時間）。期限を過ぎた観測は表示・判定で unknown に降格する（古い IN_STOCK を現在の在庫としない）
TTL_HOURS = {IN_STOCK: 3.0, OUT_OF_STOCK: 24.0, PREORDER: 24.0, BACKORDER: 24.0, UNKNOWN: 0.0}


def effective_state(state: str, observed_at: datetime | None, now: datetime, ttl_hours: dict | None = None) -> str:
    ttl = (ttl_hours or TTL_HOURS).get(state, 0.0)
    if observed_at is None or ttl <= 0 or now - observed_at > timedelta(hours=ttl) or observed_at > now + timedelta(minutes=5):
        return UNKNOWN
    return state


class Debouncer:
    """確定状態と「候補状態＋連続回数」を分ける。同じ候補が n 回連続したら確定する。unknown・失敗は回数を据え置く。"""

    def __init__(self, n: int = 2):
        self.n, self.confirmed, self._cand, self._streak = n, UNKNOWN, None, 0

    def observe(self, state: str) -> str:
        if state == UNKNOWN:
            return self.confirmed                      # 不明は確定にも候補の連続にも数えない
        if state == self.confirmed:
            self._cand, self._streak = None, 0
            return self.confirmed
        if state == self._cand:
            self._streak += 1
        else:
            self._cand, self._streak = state, 1
        if self._streak >= self.n:
            self.confirmed, self._cand, self._streak = state, None, 0
        return self.confirmed
