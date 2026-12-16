# -*- coding: utf-8 -*-
"""在庫の三値判定（in_stock / out_of_stock / preorder / backorder / unknown）と、状態ごとの有効期限。

changedetection.io（Apache-2.0）の考え方（schema.org の availability を表で読む・メタデータの在庫ありを売り切れ表示で
上書きする・フィルタ失敗の連続回数）を参考に、このプロジェクトの方針（不明を在庫なしにしない）に合わせて自作した。コードは転載していない。
既存の normalize_stock 系は変えない。新しい取得処理がこの関数を使う想定の部品。

- 構造化データ（availability）を完全一致の表で読む。矛盾・未知の値は unknown
- 画面の短い要素（ボタン・在庫欄。80文字以下）の語を次に見る。ページ全文は見ない（関連商品の「売り切れ」で全体を False にしない）
- 構造化データと画面が食い違えば unknown（片方が「購入できる」、もう一方が「売り切れ」）
- 取得失敗・非200・要素なしは unknown
- 販売経路（OnlineOnly / InStoreOnly）と在庫状態は別項目。経路だけでは在庫を確定しない
- カートのボタンだけでは在庫を確定しない（構造化データの InStock か明示の在庫表示が要る）。disabled・非表示のボタンは根拠にしない
- 対象商品（型番・容量・色・版）と観測の商品が一致しないとき、確認できないときは unknown
- 在庫履歴と現在有効な在庫状態は分ける（current_availability は最新の観測だけを見る）
"""
from __future__ import annotations

from datetime import datetime, timedelta

IN_STOCK, OUT_OF_STOCK, PREORDER, BACKORDER, UNKNOWN = "in_stock", "out_of_stock", "preorder", "backorder", "unknown"

# OnlineOnly / InStoreOnly は販売経路の情報で在庫ではない（_SCHEMA_CHANNEL）。LimitedAvailability は条件の確認が要るので
# 構造化データだけでは確定せず、画面の明示の在庫表示と一致したときだけ在庫あり（_LIMITED）
_LIMITED = "limitedavailability"
_SCHEMA_CHANNEL = {"onlineonly": "online_only", "instoreonly": "in_store_only"}
_SCHEMA = {
    "instock": IN_STOCK,
    "outofstock": OUT_OF_STOCK, "soldout": OUT_OF_STOCK, "discontinued": OUT_OF_STOCK,
    "preorder": PREORDER, "presale": PREORDER, "backorder": BACKORDER,
}
# 短い要素の語（完全一致・先頭一致のみ）。「予約する」は購入できる在庫ありではなく preorder
_SHORT_OUT = ("在庫切れ", "売り切れ", "売切れ", "品切れ", "在庫なし", "販売終了", "SOLD OUT", "Sold out")
_SHORT_IN = ("在庫あり", "在庫有り", "In stock", "In Stock")               # 明示の在庫表示
_BUTTON_CART = ("カートに入れる", "買い物かごに入れる", "今すぐ購入", "Add to cart", "Add to Cart")   # ボタンは弱い根拠
_BUTTON_UNAVAILABLE = ("購入できません", "現在お取り扱いできません", "お取り扱いできません")
_SHORT_PRE = ("予約する", "予約受付中", "予約注文")
_SHORT_BACK = ("お取り寄せ", "入荷待ち", "取り寄せ")
MAX_SHORT = 80


def _norm(value) -> str:
    return str(value or "").lower().replace("https://schema.org/", "").replace("http://schema.org/", "").replace(" ", "")


def schema_channel(value) -> str:
    """構造化データの販売経路（online_only / in_store_only / ""）。在庫状態ではない。"""
    return _SCHEMA_CHANNEL.get(_norm(value), "")


def _schema_state(value) -> str:
    v = _norm(value)
    return UNKNOWN if v == _LIMITED else _SCHEMA.get(v, UNKNOWN)


def _short_state(texts) -> tuple[str, bool]:
    """短い要素の文言から (状態, 画面内の矛盾か)。複数の食い違う状態があれば (unknown, True)。"""
    found = set()
    for t in texts or []:
        t = (t or "").strip()
        if not t or len(t) > MAX_SHORT:
            continue
        for words, st in ((_SHORT_OUT, OUT_OF_STOCK), (_SHORT_IN, IN_STOCK), (_SHORT_PRE, PREORDER), (_SHORT_BACK, BACKORDER)):
            if any(t == w or t.startswith(w) for w in words):
                found.add(st)
    if len(found) > 1:
        return UNKNOWN, True
    return (found.pop() if found else UNKNOWN), False


def _button_signal(buttons) -> tuple[bool, bool]:
    """ボタン（{"text","disabled","hidden"}）から (有効なカートボタンがある, 購入不可の表示がある)。disabled・非表示は根拠にしない。"""
    cart = unavailable = False
    for b in buttons or []:
        text = (b.get("text") if isinstance(b, dict) else str(b or "")).strip()
        if not text or len(text) > MAX_SHORT:
            continue
        inactive = bool(isinstance(b, dict) and (b.get("disabled") or b.get("hidden")))
        if any(text.startswith(w) for w in _BUTTON_UNAVAILABLE):
            unavailable = True
        elif any(text.startswith(w) for w in _BUTTON_CART) and not inactive:
            cart = True
    return cart, unavailable


def match_product(target: dict | None, observed: dict | None) -> tuple[bool, str]:
    """対象商品（model / capacity / color / edition）と観測の商品の一致。観測側に無い項目は確認できないので不一致扱い。"""
    if not target:
        return True, ""
    for key, want in target.items():
        if not want:
            continue
        got = (observed or {}).get(key)
        if not got:
            return False, f"product_unverified:{key}"
        if str(got).strip().lower() != str(want).strip().lower():
            return False, f"product_mismatch:{key}"
    return True, ""


def classify_detail(*, schema_availability=None, short_texts=None, buttons=None, http_status: int | None = 200,
                    fetch_ok: bool = True, target: dict | None = None, observed: dict | None = None) -> dict:
    """{"state","reason","channel"}。失敗・非200・根拠なし・矛盾・商品不一致は unknown（在庫なしにしない）。"""
    channel = schema_channel(schema_availability)
    def out(state, reason):
        return {"state": state, "reason": reason, "channel": channel}
    if not fetch_ok or http_status != 200:
        return out(UNKNOWN, "fetch_failed_or_non_200")
    ok, why = match_product(target, observed)
    if not ok:
        return out(UNKNOWN, why)
    s = _schema_state(schema_availability) if schema_availability else UNKNOWN
    t, visible_conflict = _short_state(short_texts)
    cart, unavailable = _button_signal(buttons)
    if visible_conflict:
        return out(UNKNOWN, "conflict_visible")          # 画面内の矛盾。構造化データだけで在庫ありに戻さない
    if unavailable:
        t = OUT_OF_STOCK if t in (UNKNOWN, OUT_OF_STOCK) else t
    if t == IN_STOCK and unavailable:
        return out(UNKNOWN, "conflict_visible")
    if s != UNKNOWN and t != UNKNOWN and s != t:
        return out(UNKNOWN, "conflict_schema_vs_visible")
    if _norm(schema_availability) == _LIMITED and t != IN_STOCK:
        return out(UNKNOWN, "limited_availability_needs_condition")
    if _norm(schema_availability) == _LIMITED and t == IN_STOCK:
        return out(IN_STOCK, "limited_confirmed_by_visible")
    state = s if s != UNKNOWN else t
    if state == UNKNOWN:
        if cart:
            return out(UNKNOWN, "cart_button_only")        # カートのボタンだけでは在庫を確定しない
        return out(UNKNOWN, "no_evidence")
    if state == IN_STOCK and unavailable:
        return out(UNKNOWN, "conflict_visible")
    return out(state, "schema" if s != UNKNOWN else "visible_short_text")


def classify_availability(*, schema_availability=None, short_texts=None, http_status: int | None = 200,
                          fetch_ok: bool = True, buttons=None, target=None, observed=None) -> tuple[str, str]:
    """(状態, 理由)。classify_detail の状態と理由だけを返す互換の窓口。"""
    d = classify_detail(schema_availability=schema_availability, short_texts=short_texts, buttons=buttons,
                        http_status=http_status, fetch_ok=fetch_ok, target=target, observed=observed)
    return d["state"], d["reason"]


# 状態ごとの有効期限（時間）。期限を過ぎた観測は表示・判定で unknown に降格する（古い IN_STOCK を現在の在庫としない）
TTL_HOURS = {IN_STOCK: 3.0, OUT_OF_STOCK: 24.0, PREORDER: 24.0, BACKORDER: 24.0, UNKNOWN: 0.0}


def effective_state(state: str, observed_at: datetime | None, now: datetime, ttl_hours: dict | None = None) -> str:
    ttl = (ttl_hours or TTL_HOURS).get(state, 0.0)
    if observed_at is None or ttl <= 0 or now - observed_at > timedelta(hours=ttl) or observed_at > now + timedelta(minutes=5):
        return UNKNOWN
    return state


def current_availability(observations, now: datetime, ttl_hours: dict | None = None) -> str:
    """履歴（{"state","observed_at"} の列）から現在有効な状態。最新の観測だけを見る。
    最新が unknown・取得失敗なら unknown（過去の在庫ありに戻さない）。期限切れも unknown。"""
    valid = [o for o in observations or [] if o.get("observed_at") is not None and o["observed_at"] <= now + timedelta(minutes=5)]
    if not valid:
        return UNKNOWN
    latest = max(valid, key=lambda o: o["observed_at"])
    return effective_state(latest.get("state", UNKNOWN), latest["observed_at"], now, ttl_hours)


class Debouncer:
    """確定状態と「候補状態＋連続回数」を分ける。同じ候補が n 回、max_gap 以内の間隔で連続したら確定する。
    unknown・失敗は確定を保つが、候補の連続は切る（IN_STOCK → unknown → 長期間 → IN_STOCK を連続とは数えない）。
    確定状態も confirmed_at から TTL を過ぎれば current() で unknown になる。"""

    def __init__(self, n: int = 2, max_gap: timedelta = timedelta(hours=1)):
        self.n, self.max_gap = n, max_gap
        self.confirmed, self.confirmed_at = UNKNOWN, None
        self._cand, self._streak, self._cand_at = None, 0, None

    def observe(self, state: str, at: datetime | None = None) -> str:
        if state == UNKNOWN:
            self._cand, self._streak, self._cand_at = None, 0, None
            return self.confirmed
        if state == self.confirmed:
            self._cand, self._streak, self._cand_at = None, 0, None
            self.confirmed_at = at or self.confirmed_at
            return self.confirmed
        stale = self._cand_at is not None and at is not None and at - self._cand_at > self.max_gap
        if state == self._cand and not stale:
            self._streak += 1
        else:
            self._cand, self._streak = state, 1
        self._cand_at = at
        if self._streak >= self.n:
            self.confirmed, self.confirmed_at = state, at
            self._cand, self._streak, self._cand_at = None, 0, None
        return self.confirmed

    def current(self, now: datetime) -> str:
        """現在有効な確定状態。時刻の無い確定は信用しない。"""
        return effective_state(self.confirmed, self.confirmed_at, now)
