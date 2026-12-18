# -*- coding: utf-8 -*-
"""公開用の出力の関門（内部の計算用データと公開用データを分離する）。

内部の正本（exports/・docs/・data/ の元のファイル）は書き換えない。公開してよい形のコピーを別のディレクトリ（出力先）に作り、
その中身を、現在の公開許可台帳に基づいて項目単位で判定する。判定は生成の最後（公開の直前）に行い、過去の履歴の行も同じ基準で評価し直す
（許可が失効した取得元の過去の行は、いま公開できない）。

許可は独立に判定する: 取得・内部利用・保存・個別価格の公開・在庫（商品情報）の公開・URL の公開・集計の公開。
公式サイトというだけでは公開許可とみなさない（台帳で承認された取得元だけ）。台帳が無い・取得元が未登録・未承認・期限切れは、すべて非公開。

処理（構造のあるデータ）:
  JSON: 取得元の名前（source・shop など）を持つ価格・在庫・URL を含む行は、取得元を台帳の source_id に解決して判定する。
        解決できない取得元は非公開（既定は拒否）。価格の公開が許可されない行は、行ごと外す（派生値＝利益・差額などが同じ記録にあるため）。
        在庫の公開だけが許可されている行は、価格に関する項目を外して残す。URL は URL の公開許可があるときだけ。
処理（本文）:
  HTML・Markdown・テキスト・CSV: 非公開の取得元の名前またはドメインを含み、かつ価格らしい数字を含む最小の要素（tr・li・行など）を外す。
        外せない（大きすぎる要素・script の中・構造が不明）ものが残るファイルは、出力に含めない（fail closed）。
限界（正直に）: 取得元の名前を持たない集計値（例: 「最高買取価格」だけの数字）は、成果物の検査では見つけられない。生成側で
  aggregate_publish_allowed を確認して作る必要がある（この関門の外）。
"""
from __future__ import annotations

import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from src.market import publication_guard as pg
from src.market import strict_sanitize as ss

SOURCE_KEYS = ("source", "source_name", "source_id", "store", "store_id", "store_name", "shop", "shop_name", "retailer", "seller", "operator",
               "buyback_shop", "market", "site", "vendor", "buyer")
_PRICE_KEY = re.compile(r"price|yen|jpy|円|profit|gap|margin|cost|net_|spread|shipping|buyback|sell|価格|利益|差額|amount|median|average|avg|ratio|rate\b|_rate|"
                        r"(?:^|_)(?:max|min|best|highest|lowest|top|floor|ceiling|limit)(?:_|$)|率|最高|最安|上限|中央値|平均", re.I)
STOCK_KEYS = {"state", "stock_state", "stock_checked_at", "last_checked_at", "stock_evidence", "in_stock", "availability", "stock", "purchase_limit", "membership_required"}


def _is_pv(k, v) -> bool:
    """価格系のキーで、数値または数字を含む文字列（価格・利益・率・最高値など）。"""
    if not _PRICE_KEY.search(str(k)) or isinstance(v, bool):
        return False
    if isinstance(v, list):                                   # 価格の配列（[130000, 128000] など）。要素がすべて数値・数字を含む文字列のとき
        return bool(v) and all(_is_pv(k, e) for e in v)
    return isinstance(v, (int, float)) or (isinstance(v, str) and bool(re.search(r"\d", unicodedata.normalize("NFKC", v))))
_URLISH = re.compile(r"^https?://", re.I)
PRICE_TEXT = re.compile(r"[¥￥]\s?\d[\d,]{2,}|\d[\d,]{3,}\s?円|\"price\"\s*:\s*\d{3,}|\d{1,3}(?:,\d{3})+")
TEXT_SUFFIXES = {".html", ".htm", ".md", ".txt", ".xml", ".js", ".svg", ".css"}
# 公開してよいファイルを明示する（許可リスト方式。ここに無い拡張子・場所は、拡張子が未知でもコピーしない）
PUBLIC_SUFFIXES = {".html", ".htm", ".css", ".js", ".json", ".md", ".txt", ".xml", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".webmanifest"}
PUBLIC_TOP_DIRS = {"docs", "exports"}        # data/ は内部の台帳・CSV・DB の置き場なので、既定では公開対象にしない
_DENY_NAME = re.compile(r"(secret|credential|passw|token|apikey|api_key|private|\.env|cache|raw_html|rawhtml|backup|\.bak|\.orig|\.old|\.tmp|\.swp|~$)", re.I)


def classify_path(rel: Path) -> tuple:
    """(公開してよいか, 理由)。許可リスト方式: 公開対象の場所と拡張子に合うものだけ。DB・バックアップ・圧縮・CSV・YAML・認証情報・キャッシュ・生 HTML は拒否。"""
    parts = rel.parts
    if not parts or parts[0] not in PUBLIC_TOP_DIRS:
        return False, "公開対象の場所ではない（docs/・exports/ だけ）"
    if any(p in SKIP_DIRS for p in parts) or any(p.startswith(".") and p not in (".nojekyll",) for p in parts):
        return False, "隠しファイル・内部ディレクトリ"
    if _DENY_NAME.search("/".join(parts)):
        return False, "非公開・キャッシュ・バックアップ・認証情報を示す名前"
    if rel.suffix.lower() not in PUBLIC_SUFFIXES and rel.name != ".nojekyll":
        return False, f"公開してよい拡張子ではない（{rel.suffix or '拡張子なし'}）"
    return True, ""
SKIP_DIRS = {".git", ".private", "node_modules", "__pycache__"}
REMOVABLE = {"tr", "li", "article", "p", "dd", "dt", "div", "section", "tbody", "details", "td", "a", "span"}
BIG = 6000            # これより大きい要素は、外すと他の情報まで消えるので外さない（残れば fail closed）


def _norm(s) -> str:
    return unicodedata.normalize("NFKC", str(s or "")).strip().lower()


def host_of(url) -> str:
    try:
        h = (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


class Policy:
    """現在の台帳に基づく判定。aliases: {表示名・識別子の正規化 → ledger の source_id}。解決できない名前は None（非公開）。"""

    def __init__(self, ledger, now: datetime, aliases: dict | None = None, domains: dict | None = None):
        try:
            ledger = ledger if ledger is not None and not pg._handoff().validate_ledger(ledger) else None      # 破損した台帳は「台帳なし」（すべて非公開）
        except Exception:
            ledger = None
        self.ledger, self.now = ledger, now
        self.aliases = {_norm(k): v for k, v in (aliases or {}).items()}
        for e in (ledger or {}).get("sources", []) if isinstance(ledger, dict) else []:
            if e.get("source_id"):
                self.aliases.setdefault(_norm(e["source_id"]), e["source_id"])
        self.domains = {_norm(k): v for k, v in (domains or {}).items()}
        self.markers: set = set()          # 非公開の取得元の名前（build_public が設定する）。辞書のキーが取得元名のとき、その値を判定する

    def source_id(self, label) -> str | None:
        return self.aliases.get(_norm(label))

    def perms(self, label) -> dict:
        sid = self.source_id(label)
        if not sid:
            return {"source_id": None, "price": False, "stock": False, "store": False}
        return {"source_id": sid, "price": pg.can_publish_price(self.ledger, sid, self.now) and pg.can_store(self.ledger, sid, self.now),
                "stock": pg.can_publish_stock(self.ledger, sid, self.now), "store": pg.can_store(self.ledger, sid, self.now)}

    def url_ok(self, label, url) -> bool:
        sid = self.source_id(label)
        return bool(sid) and pg.url_publishable(self.ledger, sid, str(url), self.now)

    def agg_ok(self, labels, kind) -> bool:
        """集計値を公開してよいか。集計に使った構成元の全部が、識別でき（空・None・数値・辞書などを含まない）、台帳に解決でき、集計の公開・保存・その種類（kind）を許可している。
        2 つ以上の別の取得元（同一店舗の別名は 1 つ）が必要。正常な構成元だけを抜き出して判定することはしない。"""
        if not isinstance(labels, list) or len(labels) < 2 or not isinstance(kind, str) or not kind:
            return False
        if any(not isinstance(x, str) or not x.strip() for x in labels):
            return False                                                   # 識別できない構成元が 1 つでもあれば、集計の根拠を追跡できない
        sids = [self.source_id(x) for x in labels]
        if any(not sid for sid in sids) or len(set(sids)) < 2:
            return False
        h = pg._handoff()
        for sid in set(sids):
            if not pg.can_store(self.ledger, sid, self.now) or not h.permission(self.ledger, sid, "aggregate_publish_allowed", self.now)[0]:
                return False
            e = next((x for x in (self.ledger or {}).get("sources", []) if isinstance(x, dict) and x.get("source_id") == sid), {})
            if kind not in (e.get("aggregate_kinds") or []):
                return False
        return True

    def publishable_labels(self) -> set:
        return {a for a, sid in self.aliases.items() if self.perms(a)["price"] or self.perms(a)["stock"]}


def load_aliases(root: Path) -> tuple[dict, dict]:
    """(表示名 → source_id, ドメイン → source_id)。config/sources.yaml・buyback_shop_links.yaml・source_aliases.yaml から作る。"""
    import yaml
    aliases, domains = {}, {}

    def rd(p):
        try:
            return yaml.safe_load((root / p).read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, yaml.YAMLError):
            return {}
    for s in rd("config/sources.yaml").get("sources") or []:
        if s.get("id"):
            aliases[s["id"]] = s["id"]
            if s.get("name"):
                aliases[s["name"]] = s["id"]
            if s.get("base_url"):
                domains[host_of(s["base_url"])] = s["id"]
    for key, v in rd("config/buyback_shop_links.yaml").items():
        if isinstance(v, dict):
            sid = "src_" + str(key)
            aliases.setdefault(str(key), sid)
            if v.get("name"):
                aliases.setdefault(v["name"], sid)
            for u in [v.get("top_url")] + list((v.get("category_urls") or {}).values()):
                if u:
                    domains.setdefault(host_of(u), sid)
    for k, v in (rd("config/source_aliases.yaml").get("aliases") or {}).items():
        aliases[k] = v
    return aliases, domains


# ---- JSON ----------------------------------------------------------------------------------------------------------------
def _labels(d: dict) -> list:
    return [(k, v) for k, v in d.items() if k in SOURCE_KEYS and isinstance(v, str) and v.strip()]


def _has_price(x) -> bool:
    if isinstance(x, dict):
        return any(_is_pv(k, v) or _has_price(v) for k, v in x.items())
    if isinstance(x, list):
        return any(_has_price(v) for v in x)
    return False


def _has_urlish(x) -> bool:
    if isinstance(x, dict):
        return any((isinstance(v, str) and _URLISH.match(v)) or _has_urlish(v) for v in x.values())
    if isinstance(x, list):
        return any(_has_urlish(v) for v in x)
    return isinstance(x, str) and bool(_URLISH.match(x))


def _decide(d: dict, policy: Policy):
    """dict が取得元の行なら (keep: bool, strip_price: bool, strip_url: bool, label)。行でなければ None。"""
    labs = _labels(d)
    if not labs:
        return None
    bearing = any(_is_pv(k, v) for k, v in d.items()) or any(
        isinstance(v, (list, dict)) and _has_price(v) for v in d.values()) or any(isinstance(v, str) and _URLISH.match(v) for v in d.values())
    if not bearing:
        return None                                         # 取得元の名前だけで、価格・URL を持たない（公開してよい）
    k0, label = labs[0]
    p = policy.perms(label)
    if p["price"]:
        # 価格だけの許可は在庫を出さない（在庫は別の許可）。在庫の許可もあれば在庫は残る
        return (True, False, not policy.url_ok(label, next((v for v in d.values() if isinstance(v, str) and _URLISH.match(v)), "")), label, not p["stock"])
    if p["stock"]:
        return (True, True, True, label, False)
    return (False, True, True, label, False)


def redact_json(obj, policy: Policy, stats: dict):
    """行ごとに判定して、公開してよい形にする。リストの要素・辞書の値のうち、非公開の取得元の価格を含む記録は外す。
    取得元を特定できない価格系の値（利益・率・最高値・中央値・ランキング・履歴など）は、集計として構成元と許可を追跡できるものを除き、すべて外す。"""
    if isinstance(obj, list):
        out = []
        stats["_in_list"] = stats.get("_in_list", 0) + 1
        for e in obj:
            r = _redact_node(e, policy, stats, None)
            if r is not _DROP:
                out.append(r)
        stats["_in_list"] -= 1
        return out
    r = _redact_node(obj, policy, stats, None)
    return {} if r is _DROP else r


_DROP = object()


def _contains_forbidden(x, policy: Policy) -> bool:
    if isinstance(x, dict):
        dec = _decide(x, policy)
        if dec is not None and not dec[0]:
            return True
        return any(_contains_forbidden(v, policy) for v in x.values())
    if isinstance(x, list):
        return any(_contains_forbidden(v, policy) for v in x)
    return False


def _agg_info(x: dict):
    """集計として出す記録（aggregate_kind・構成元 sources・値を持つ項目 aggregate_fields を持つ）。(kind, labels, fields) または None。
    構成元の要素が文字列でないものは None のまま渡す（識別できない構成元として、公開判定で拒否する）。値の項目を明示しない記録は集計として扱わない。"""
    kind = x.get("aggregate_kind")
    src = x.get("sources")
    fields = x.get("aggregate_fields")
    if not isinstance(kind, str) or not isinstance(src, list) or not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
        return None
    labels = [v if isinstance(v, str) else None for v in src]
    return kind, labels, set(fields)


def _redact_node(x, policy: Policy, stats: dict, inh):
    """inh: 親から引き継ぐ取得元の許可（None=取得元が特定できない。True=価格の公開が許可された取得元の記録の中。False=許可のない取得元の記録の中）。"""
    if isinstance(x, dict):
        dec = _decide(x, policy)
        price_ok = inh
        if dec is not None:
            keep, strip_price, strip_url, label, strip_stock = dec
            if not keep:
                stats["rows_dropped"] = stats.get("rows_dropped", 0) + 1
                return _DROP
            price_ok = not strip_price
            y = {}
            for k, v in x.items():
                if strip_price and (_is_pv(k, v) or (isinstance(v, (list, dict)) and _has_price(v))):
                    stats["fields_stripped"] = stats.get("fields_stripped", 0) + 1
                    continue
                if strip_stock and k in STOCK_KEYS:
                    stats["fields_stripped"] = stats.get("fields_stripped", 0) + 1
                    continue
                if strip_url and isinstance(v, str) and _URLISH.match(v):
                    stats["fields_stripped"] = stats.get("fields_stripped", 0) + 1
                    continue
                y[k] = v
            x = y
        else:
            labs = _labels(x)
            if labs:                                                      # 取得元の名前だけで価格・URL を持たない記録: 中の価格は、その取得元の許可に従う
                price_ok = policy.perms(labs[0][1])["price"]
            elif price_ok is not True:
                agg = _agg_info(x)
                if agg is not None and policy.agg_ok(agg[1], agg[0]):
                    price_ok = None                                       # 集計の値の項目だけを残す。同じ記録の中の無関係な個別価格は、取得元不明として外す
                    y = {}
                    for k, v in x.items():
                        if _is_pv(k, v) and k not in agg[2]:
                            stats["unattributed_stripped"] = stats.get("unattributed_stripped", 0) + 1
                            continue
                        y[k] = v
                    x = y
                else:
                    price_ok = None if price_ok is None else False
                    y = {}
                    hidden = agg[2] if agg is not None else ({"value", "aggregate_value"} if "aggregate_kind" in x else set())     # 集計の値の項目は、価格系のキー名でなくても外す
                    for k, v in x.items():
                        if _is_pv(k, v) or k in hidden:                        # 入れ子の記録は、それぞれ（取得元の名前を持てば自分の許可で）判定する
                            stats["unattributed_stripped"] = stats.get("unattributed_stripped", 0) + 1
                            continue
                        y[k] = v
                    x = y
        out, lost_record, lost_any = {}, False, False
        for k, v in x.items():
            if isinstance(k, str) and _norm(k) in policy.markers and (_has_price(v) or _has_urlish(v)):
                stats["rows_dropped"] = stats.get("rows_dropped", 0) + 1       # 取得元の名前がキーの記録（{"店名": {価格...}}）
                lost_record = lost_any = True
                continue
            if isinstance(v, list):
                items = []
                stats["_in_list"] = stats.get("_in_list", 0) + 1
                for e in v:
                    r = _redact_node(e, policy, stats, price_ok)
                    if r is _DROP:
                        lost_any = True
                        continue
                    items.append(r)
                stats["_in_list"] -= 1
                out[k] = items
            elif isinstance(v, dict):
                r = _redact_node(v, policy, stats, price_ok)
                if r is _DROP:
                    lost_record = lost_any = True
                    continue
                out[k] = r
            elif isinstance(v, str) and price_ok is not True:
                from src.market import strict_sanitize as _ss
                nv, n = _ss.mask_text(v)                                     # 取得元が特定できない文字列の価格表記（「¥1,000」など）
                if n:
                    stats["strings_masked"] = stats.get("strings_masked", 0) + n
                out[k] = nv
            else:
                out[k] = v
        if lost_any:
            # 派生値: 非公開の記録を含んでいた親は、価格系の数値（利益・差額・最高値など）も外す。単独の子の記録（best_buyback など）を失った親は、
            # その子から導いた値を持つ記録なので、リストの要素なら記録ごと外す（呼び出し側が _DROP を見て外す）
            for k in [k for k, v in out.items() if _is_pv(k, v)]:
                del out[k]
                stats["fields_stripped"] = stats.get("fields_stripped", 0) + 1
            if lost_record and stats.get("_in_list", 0) > 0:
                stats["rows_dropped"] = stats.get("rows_dropped", 0) + 1
                return _DROP
        return out
    return x


class _Hit:
    __slots__ = ("s", "e")

    def __init__(self, s, e):
        self.s, self.e = s, e

    def start(self):
        return self.s

    def end(self):
        return self.e


class _Markers:
    """非公開の取得元の検出（大文字小文字を区別しない固定文字列。正規表現の選択肢の列挙は遅いので str.find を使う）。
    soft = 取得元の名前（近くに価格らしい数字があるときだけ問題にする）／hard = ドメイン・取得元の識別子・禁止された URL（あるだけで外す）。"""

    def __init__(self, soft, hard=()):
        # 数字だけ・1 文字の語は検出に使わない（誤検出が多い）
        ok = lambda m: len(m) >= 2 and not m.replace(".", "").isdigit()  # noqa: E731
        self.hard = sorted({m.lower() for m in hard if ok(m)}, key=len, reverse=True)
        self.ms = sorted({m.lower() for m in soft if ok(m)} - set(self.hard), key=len, reverse=True)

    @staticmethod
    def _find(text: str, ms: list):
        low = text.lower() if len(text) == len(text.lower()) else text
        hits = []
        for m in ms:
            i = low.find(m)
            ascii_l, ascii_r = m[0].isascii() and m[0].isalnum(), m[-1].isascii() and m[-1].isalnum()
            while i != -1:
                j = i + len(m)
                # 英数字の語は、前後が英数字でないときだけ（geo が geometry に、mito が camito に当たらない）
                if not ((ascii_l and i > 0 and low[i - 1].isascii() and low[i - 1].isalnum())
                        or (ascii_r and j < len(low) and low[j].isascii() and low[j].isalnum())):
                    hits.append(_Hit(i, j))
                i = low.find(m, j)
        hits.sort(key=lambda h: h.s)
        return hits

    def finditer(self, text: str):
        return iter(self._find(text, self.ms))

    def hard_hits(self, text: str) -> list:
        return self._find(text, self.hard)

    def search(self, text: str) -> bool:
        return bool(self._find(text, self.ms)) or bool(self._find(text, self.hard))


def _marker_regex(markers: list, hard=()):
    ms = [m for m in markers if len(m) >= 2]
    return _Markers(ms, hard) if (ms or hard) else None


# ---- 本文（HTML・Markdown・テキスト・CSV）-------------------------------------------------------------------------------------
_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)\b[^>]*?(/?)>|<!--.*?-->", re.S)
_VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "param", "track"}


def _spans(text: str) -> list:
    """要素の範囲 (tag, 開始, 終了)。正規表現で走査する（HTMLParser より速い）。script・style の中身は読み飛ばす。閉じていない要素は親の終了まで。"""
    stack, spans, pos = [], [], 0
    while True:
        m = _TAG.search(text, pos)
        if not m:
            break
        pos = m.end()
        if not m.group(2):
            continue                                            # コメント
        close, tag, selfclose = m.group(1), m.group(2).lower(), m.group(3)
        if tag in ("script", "style") and not close:
            e = re.search(r"</%s\s*>" % tag, text[pos:], re.I)
            end = pos + e.end() if e else len(text)
            spans.append((tag, m.start(), end))
            pos = end
            continue
        if tag in _VOID or selfclose:
            continue
        if not close:
            stack.append((tag, m.start()))
        else:
            for i in range(len(stack) - 1, -1, -1):
                if stack[i][0] == tag:
                    for t, st in stack[i + 1:]:
                        spans.append((t, st, m.start()))        # 閉じ忘れの子要素
                    spans.append((tag, stack[i][1], m.end()))
                    del stack[i:]
                    break
    for t, st in stack:
        spans.append((t, st, len(text)))
    return spans


def _has_in(pos: list, s: int, e: int) -> bool:
    import bisect
    i = bisect.bisect_left(pos, s)
    return i < len(pos) and pos[i] < e


def _redact_html(text: str, rx, stats: dict, policy=None) -> tuple[str, int]:
    """要素を外した結果、外側の要素が条件（大きさ・価格との同居）を満たすようになることがあるので、変化がなくなるまで繰り返す（冪等にする）。"""
    unremovable = 0
    for _ in range(8):
        new, unremovable = _redact_html_once(text, rx, stats, policy)
        if new == text:
            break
        text = new
    return text, unremovable


_CODE_BLOCK = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.S | re.I)


def _mask_prices_near(text: str, positions: list, stats: dict, window: int = 300) -> str:
    """positions の前後 window 文字にある価格らしい数字を、同じ長さの「•」に置き換える（位置が動かない）。script・style の中は触らない（コードを壊さない）。"""
    code = [(m.start(), m.end()) for m in _CODE_BLOCK.finditer(text)]
    spans = []
    for p0 in positions:
        a, b = max(0, p0 - window), p0 + window
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out, last, n = [], 0, 0
    for a, b in spans:
        for m in PRICE_TEXT.finditer(text, a, min(b, len(text))):
            if any(c0 <= m.start() < c1 for c0, c1 in code) or m.start() < last:
                continue
            out.append(text[last:m.start()])
            out.append("".join("•" if ch.isdigit() else ch for ch in m.group(0)))
            last = m.end()
            n += 1
    out.append(text[last:])
    stats["prices_masked"] = stats.get("prices_masked", 0) + n
    return "".join(out)


_TAG_OR_CODE = re.compile(r"(<(script|style)\b[^>]*>.*?</\2>|<!--.*?-->|<[^>]+>)", re.S | re.I)
PRICE_HIDDEN = "—"


def mask_text_prices(html: str, stats: dict) -> str:
    """厳格モード（台帳で価格を公開できる取得元が 1 つも無い）: 本文の価格らしい数字をすべて「—」にする（タグ・属性・script・style は触らない）。
    取得元の名前と結びつかない価格（公式価格・加工した利益など）も出さない。公式サイトというだけでは公開許可とみなさない。"""
    out, last, n = [], 0, 0
    for m in _TAG_OR_CODE.finditer(html):
        seg = html[last:m.start()]
        new, k = PRICE_TEXT.subn(PRICE_HIDDEN, seg)
        out.append(new)
        out.append(m.group(0))
        n += k
        last = m.end()
    new, k = PRICE_TEXT.subn(PRICE_HIDDEN, html[last:])
    out.append(new)
    stats["prices_hidden_strict"] = stats.get("prices_hidden_strict", 0) + n + k
    return "".join(out)


def strip_price_numbers(x, stats: dict):
    """厳格モードの JSON: 価格・利益・差額などを表す数値の項目を外す（構造は残す）。"""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if _PRICE_KEY.search(str(k)) and isinstance(v, (int, float)) and not isinstance(v, bool):
                stats["numbers_stripped_strict"] = stats.get("numbers_stripped_strict", 0) + 1
                continue
            out[k] = strip_price_numbers(v, stats)
        return out
    if isinstance(x, list):
        return [strip_price_numbers(v, stats) for v in x]
    return x


def _scrub(x, rx, stats: dict):
    """構造のあるデータの文字列のうち、非公開の取得元のドメイン・識別子を含むもの、取得元の名前と価格が同居するものを空文字にする（キーは残す）。"""
    if rx is None:
        return x
    if isinstance(x, str):
        if rx.hard_hits(x) or (list(rx.finditer(x)) and PRICE_TEXT.search(x)):
            stats["strings_blanked"] = stats.get("strings_blanked", 0) + 1
            return ""
        return x
    if isinstance(x, dict):
        return {k: _scrub(v, rx, stats) for k, v in x.items()}
    if isinstance(x, list):
        return [_scrub(v, rx, stats) for v in x]
    return x


_SCRIPT_JSON = re.compile(r"(<script\b[^>]*type\s*=\s*[\"']application/(?:ld\+)?json[\"'][^>]*>)(.*?)(</script>)", re.S | re.I)


def _redact_json_scripts(text: str, policy, rx, stats: dict) -> str:
    """HTML に埋め込まれた JSON（<script type=application/json>）を、JSON として判定し直す（行ごと・文字列ごと）。読めない JSON は触らない。"""
    def fix(m):
        body = m.group(2)
        try:
            obj = json.loads(body)
        except ValueError:
            return m.group(0)
        st: dict = {}
        new = _scrub(redact_json(obj, policy, st), rx, st)
        for k, v in st.items():
            stats[k] = stats.get(k, 0) + v
        if not st:
            return m.group(0)
        return m.group(1) + json.dumps(new, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + m.group(3)
    return _SCRIPT_JSON.sub(fix, text)


def _redact_html_once(text: str, rx, stats: dict, policy=None) -> tuple[str, int]:
    """禁止の値を含む最小の要素を外す。
      hard（ドメイン・識別子）: それを含む最小の外せる要素（BIG 以下）。
      soft（取得元の名前）: それと価格らしい数字を両方含む最小の外せる要素（BIG 以下）。価格を含む外せる要素が無ければ（本文だけの段落など）そのまま。
    外せない検出（条件を満たす要素が大きすぎる・外せる要素に入っていない hard）の数を返す（出力に含めない判断に使う）。"""
    if rx is None:
        return text, 0
    import bisect
    if policy is not None:
        text = _redact_json_scripts(text, policy, rx, stats)
    # 構造のあるデータとして判定済みの JSON 埋め込み（<script type=application/json>）の中身は、価格と取得元名の近さでは見ない（同じ長さの空白に置き換えて位置を保つ）
    det = _SCRIPT_JSON.sub(lambda m: m.group(1) + " " * len(m.group(2)) + m.group(3), text)
    price_pos = [m.start() for m in PRICE_TEXT.finditer(det)]
    soft = sorted(m.start() for m in rx.finditer(det))
    hard = sorted(h.s for h in rx.hard_hits(text))
    if not soft and not hard:
        return text, 0
    spans = sorted((x for x in _spans(text) if x[0] in REMOVABLE), key=lambda x: x[2] - x[1])
    kept, unremovable, to_mask = [], 0, []
    for tag, s, e in spans:
        size = e - s
        if not soft and not hard:
            break
        has_price = _has_in(price_pos, s, e)
        for pos_list, need_price in ((hard, False), (soft, True)):
            i, j = bisect.bisect_left(pos_list, s), bisect.bisect_left(pos_list, e)
            if i >= j or (need_price and not has_price):
                continue
            if size <= BIG:
                kept.append((s, e))
            elif need_price:
                to_mask.extend(pos_list[i:j])                        # 大きすぎて外せない: 近くの価格の数字だけを伏せ字にする（要素は残す）
            else:
                unremovable += j - i                                 # 外せないドメイン・識別子
            del pos_list[i:j]
    unremovable += len(hard)                                         # 外せる要素に入っていない hard（本文の直下など）
    if to_mask:
        text = _mask_prices_near(text, sorted(set(to_mask)), stats)
    kept = sorted(set(kept))
    kept = [c for c in kept if not any(o != c and o[0] <= c[0] and c[1] <= o[1] for o in kept)]       # 外側が内側を含むなら外側だけ
    out, last = [], 0
    for s, e in kept:
        if s < last:
            continue
        out.append(text[last:s])
        last = e
    out.append(text[last:])
    stats["elements_removed"] = stats.get("elements_removed", 0) + len(kept)
    return "".join(out), unremovable


def _residual_json(obj, rx) -> int:
    """構造のあるデータの中に残る禁止の値: 文字列にドメイン・識別子（hard）がある、または取得元の名前（soft）と価格らしい数字が同じ文字列にある。"""
    n, stack = 0, [obj]
    while stack:
        x = stack.pop()
        if isinstance(x, str):
            if rx.hard_hits(x) or (list(rx.finditer(x)) and PRICE_TEXT.search(x)):
                n += 1
        elif isinstance(x, dict):
            for k, v in x.items():
                if isinstance(k, str) and (rx.hard_hits(k) or (list(rx.finditer(k)) and _has_price(v))):
                    n += 1
                stack.append(v)
        elif isinstance(x, list):
            stack.extend(x)
    return n


def residual_of(text: str, suffix: str, rx) -> int:
    """出力ファイルに残る禁止の値の数（検査用）。HTML は外せる要素で消せない検出、JSON は構造の中の検出、行ごとのテキストは 1 行に取得元の名前と価格。"""
    if rx is None:
        return 0
    if suffix == ".json":
        try:
            return _residual_json(json.loads(text), rx)
        except ValueError:
            return 1
    if suffix in (".html", ".htm", ".xml"):
        new, unremovable = _redact_html(text, rx, {})
        return unremovable + (1 if new != text else 0)
    return sum(1 for ln in text.splitlines() if rx.hard_hits(ln) or (list(rx.finditer(ln)) and PRICE_TEXT.search(ln)))


def _redact_lines(text: str, rx, stats: dict) -> tuple[str, int]:
    out, removed = [], 0
    for ln in text.splitlines(keepends=True):
        if rx.hard_hits(ln) or (list(rx.finditer(ln)) and PRICE_TEXT.search(ln)):
            removed += 1
            continue
        out.append(ln)
    stats["lines_removed"] = stats.get("lines_removed", 0) + removed
    new = "".join(out)
    return new, 0


# ---- 全体 ---------------------------------------------------------------------------------------------------------------
def collect_markers(root: Path, policy: Policy) -> list:
    """非公開の取得元の名前（soft。本文の検査に使う）。台帳で価格・在庫を公開できる取得元は含めない。"""
    pub = {policy.source_id(a) for a in policy.publishable_labels()}
    pub_labels = policy.publishable_labels()
    ms = set()
    for a, sid in policy.aliases.items():
        if sid not in pub and not a.startswith("src_"):
            ms.add(a)
    # 構造のあるデータに現れる取得元の名前（台帳に解決できないものも、非公開として検査する）
    for f in list((root / "exports").rglob("*.json"))[:4000] if (root / "exports").exists() else []:
        try:
            walk = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        stack = [walk]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                for k, v in _labels(x):
                    if _norm(v) not in pub_labels and len(v) >= 2:
                        ms.add(_norm(v))
                stack.extend(x.values())
            elif isinstance(x, list):
                stack.extend(x)
    return sorted(ms)


def collect_hard_markers(policy: Policy) -> list:
    """非公開の取得元のドメインと識別子（hard。あるだけで外す）。"""
    pub = {policy.source_id(a) for a in policy.publishable_labels()}
    hm = {d for d, sid in policy.domains.items() if sid not in pub and d}
    hm |= {a for a, sid in policy.aliases.items() if sid not in pub and a.startswith("src_")}
    return sorted(hm)


def build_public(root: Path, out_dir: Path, policy: Policy, *, dirs=("docs", "exports", "data"), extra_markers=(), hard_markers=()) -> dict:
    """root の公開対象（dirs）から、公開してよい形のコピーを out_dir に作る。元のファイルは書き換えない。
    報告: {files: [{path, action(copied|redacted|excluded), detail}], totals}。"""
    markers = collect_markers(root, policy) + [m for m in extra_markers]
    hard = collect_hard_markers(policy) + [m for m in hard_markers]
    policy.markers = {_norm(m) for m in markers}
    rx = _marker_regex(markers, hard)
    strict = not policy.publishable_labels()       # 価格・在庫を公開できる取得元が 1 つも無い（構造のあるデータの価格系の項目をすべて外す）。
    # 1 つでもあるときも、取得元を特定できない価格は外す（許可は取得元ごと・種類ごとに独立。他店・取得元不明に波及しない）
    ctx = ss.Ctx({_norm(a): bool(policy.perms(a)["price"]) for a in policy.aliases if len(a) >= 2}, policy)
    files, totals = [], {"copied": 0, "redacted": 0, "excluded": 0}
    for d in dirs:
        base = root / d
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() and not f.is_symlink():
                continue
            rel = f.relative_to(root)
            dest = out_dir / rel
            stats, action, detail = {}, "copied", ""
            suf = f.suffix.lower()
            ok, why = classify_path(rel)
            if f.is_symlink():
                ok, why = False, "シンボリックリンク（リポジトリの外を読まない）"
            if not ok:
                totals["excluded"] += 1
                files.append({"path": str(rel), "action": "excluded", "detail": why})
                continue
            try:
                if suf == ".json":
                    obj = json.loads(f.read_text(encoding="utf-8"))
                    new = redact_json(obj, policy, stats)
                    new = _scrub(new, rx, stats)
                    text = json.dumps(new, ensure_ascii=False, indent=1) + "\n"
                    resid = _residual_json(new, rx) if rx else 0
                    if resid:
                        action, detail = "excluded", f"構造の外に取得元と価格が残る（{resid}）"
                    elif stats:
                        action = "redacted"
                    if action != "excluded":
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(text if stats else f.read_text(encoding="utf-8"), encoding="utf-8")
                elif suf in TEXT_SUFFIXES:
                    text = f.read_text(encoding="utf-8")
                    src_text = text
                    if rx is None:
                        new, resid = text, 0
                    elif suf in (".html", ".htm", ".xml"):
                        if strict:
                            text = ss.sanitize_html(text, stats, ctx) if suf != ".xml" else ss.sanitize_text(text, stats, ctx)   # 承認なし: 先に価格を伏せる
                        new, resid = _redact_html(text, rx, stats, policy)                                                     # 非公開の取得元の行を外す
                        if not strict:
                            new = ss.sanitize_html(new, stats, ctx) if suf != ".xml" else ss.sanitize_text(new, stats, ctx)    # 取得元を特定できる価格だけ残す
                    elif suf in (".js", ".svg", ".css"):
                        new, resid = text, residual_of(text, suf, rx)            # コードは加工しない（検出があれば出力に含めない）
                    else:
                        new, resid = _redact_lines(text, rx, stats)
                        resid = 0                        # 該当する行は外した（行をまたぐ文脈は扱わない）
                        new = ss.sanitize_text(new, stats, ctx)
                    if rx is None and suf in (".html", ".htm"):
                        new = ss.sanitize_html(text, stats, ctx)
                    elif rx is None and suf in (".md", ".txt", ".xml"):
                        new = ss.sanitize_text(text, stats, ctx)
                    if suf in (".js", ".svg", ".css") and ss.code_has_price(text):
                        raise ValueError("価格を含むコード（取得元を特定できないので出力しない）")
                    if resid:
                        action, detail = "excluded", f"取得元と価格が外せない形で残る（{resid}）"
                    else:
                        action = "redacted" if new != src_text else "copied"
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(new, encoding="utf-8")
                else:                                                           # 画像・フォント（許可リストの拡張子）。中身は読まない
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dest)
            except (OSError, ValueError, UnicodeDecodeError) as e:
                action, detail = "excluded", (str(e) if isinstance(e, ValueError) and "価格" in str(e) else f"読めない（{type(e).__name__}）")
            totals[action] += 1
            files.append({"path": str(rel), "action": action, "detail": detail, **{k: v for k, v in stats.items() if v}})
    return {"files": files, "totals": totals, "markers": len(markers), "hard_markers": len(hard)}


def scan_leaks(out_dir: Path, canaries: list) -> list:
    """出力先のすべてのファイルに、禁止された値（固有の金額・商品名・URL・識別子）が含まれていないかを検査する。見つかった (path, canary) を返す。"""
    hits = []
    for f in sorted(Path(out_dir).rglob("*")):
        if not f.is_file():
            continue
        try:
            t = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for c in canaries:
            if c in t:
                hits.append((str(f.relative_to(out_dir)), c))
    return hits


def _json_body_bad(body: str, ctx) -> bool:
    try:
        return _json_unattr(json.loads(body), ctx)
    except ValueError:
        return bool(body.strip())


def _json_unattr(obj, ctx) -> bool:
    """JSON の独立検査: 価格系のキーが、取得元の名前も集計の構成元も持たない記録に残っていないか。"""
    from src.market import strict_sanitize as _ss

    def walk(x, attributed):
        if isinstance(x, dict):
            labs = _labels(x)
            att = attributed or any(ctx.attr_ok(v) for _, v in labs) or (isinstance(x.get("aggregate_kind"), str) and isinstance(x.get("sources"), list)
                                                                           and ctx.policy.agg_ok(_agg_info(x)[1], x["aggregate_kind"]))
            for k, v in x.items():
                if _is_pv(k, v) and not att:
                    return True
                if walk(v, att):
                    return True
        elif isinstance(x, list):
            return any(walk(v, attributed) for v in x)
        return False
    return walk(obj, False)


def verify_output(out_dir: Path, root: Path, policy: Policy) -> list:
    """作った出力を、もう一度独立に検査する: 許可リストに合わないファイル、禁止の値が残るファイル。戻り値は問題の一覧（空なら合格）。"""
    ms, hm = collect_markers(root, policy), collect_hard_markers(policy)
    rx = _marker_regex(ms, hm)
    bad = []
    for f in sorted(out_dir.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(out_dir)
        if rel.name == ".public_gate_output":
            continue
        ok, why = classify_path(rel)
        if not ok or f.is_symlink():
            bad.append((str(rel), why or "symlink"))
            continue
        if f.suffix.lower() in TEXT_SUFFIXES | {".json"}:
            try:
                n = residual_of(f.read_text(encoding="utf-8"), f.suffix.lower(), rx)
            except (OSError, UnicodeDecodeError):
                n = 1
            if n:
                bad.append((str(rel), f"禁止の値が残る（{n}）"))
        if f.suffix.lower() in TEXT_SUFFIXES | {".json"}:      # 再構成とは別の経路で、取得元を特定できない価格が残っていないかを検査する
            try:
                t = f.read_text(encoding="utf-8")
                sfx = f.suffix.lower()
                ctx = ss.Ctx({_norm(a): bool(policy.perms(a)["price"]) for a in policy.aliases if len(a) >= 2}, policy)
                if not policy.publishable_labels():
                    leaks = ss.leaks_in_html(t) if sfx in (".html", ".htm") else ss.leaks_in_json(json.loads(t)) if sfx == ".json" else ["price"] if ss.has_price(t) else []
                else:
                    leaks = (["unattributed"] * len(ss.leaks_unattributed(_SCRIPT_JSON.sub(lambda m: m.group(1) + m.group(3), t), ctx))
                             + ["json_unattributed" for m in _SCRIPT_JSON.finditer(t) if _json_body_bad(m.group(2), ctx)]) if sfx != ".json" else (
                        ["unattributed"] * len(ss.leaks_unattributed(json.dumps(json.loads(t), ensure_ascii=False), ctx)) if _json_unattr(json.loads(t), ctx) else [])
            except (OSError, UnicodeDecodeError, ValueError):
                leaks = ["unreadable"]
            if leaks:
                bad.append((str(rel), f"価格が残る（厳格モード: {','.join(sorted(set(leaks))[:4])}）"))
    return bad
