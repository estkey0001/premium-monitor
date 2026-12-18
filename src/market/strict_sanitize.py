# -*- coding: utf-8 -*-
"""厳格モード（台帳で価格・在庫の公開が承認された取得元が 0 件）の、価格を出さない出力の作り方。

方針: 「禁止された情報を後から正規表現で除去して、残りを公開する」だけに頼らない。**構造ごとに、公開してよい要素だけを再構成する**。
  HTML   タグ・属性・本文・コメント・埋め込み JSON・インライン JS を、HTML パーサーで分解して再構成する。
         ・本文 / コメント / style: 価格の表記（¥・円・カンマ区切り・全角・HTML 実体参照）を「—」にする
         ・属性: 価格を意味する属性名（data-price・data-yen など）は値ごと空にする。ほかの属性（title・aria-label・alt・meta の content など）は価格の表記を「—」にする
         ・<script type=application/json|ld+json>: JSON として読み、価格を意味するキーの項目を外し、文字列の価格の表記を「—」にする。読めなければ中身を空にする
         ・インライン JS: 価格を意味する値（price: 123456 など）や価格の表記を含むものは、中身を空にする（初期状態の JSON など）。含まなければそのまま
  JSON   価格・利益・差額などを意味するキーは、値が数値・数字の文字列・入れ子のどれでも外す。ほかの文字列に含まれる価格の表記は「—」にする
  JS・SVG・CSS（別ファイル）  価格の表記・価格を意味する値を含むものは、出力に含めない
  MD・TXT・XML  価格の表記を「—」にする
検査は別の経路（leaks）で、同じ判定を出力に対してもう一度行う。
"""
from __future__ import annotations

import html as _html
import json
import re
import unicodedata
from html.parser import HTMLParser

HIDDEN = "—"
# 価格の表記: ¥・￥・円・JPY / カンマ区切りの金額 / 数字だけの金額は、価格を意味するキー・語の近くにあるときだけ（年号・件数・ID を消さない）
PRICE_NOTATION = re.compile(r"[¥￥]\s?\d[\d,]*|\d[\d,]*\s?円|\d[\d,]*\s?(?:yen|jpy)\b|\bjpy\s?\d[\d,]*|\d{1,3}(?:,\d{3})+", re.I)
KEY_WORDS = r"price|yen|jpy|profit|gap|margin|cost|net_?profit|spread|shipping|buyback|sell(?:ing)?|amount|median|average|avg|価格|利益|差額|買取|販売|金額|円|仕入"
KEY_RE = re.compile(KEY_WORDS, re.I)
# JS / テキスト内の「キー: 数字」（クォートなし・シングルクォート・= も含む）
KEYED_NUMBER = re.compile(rf"(?:{KEY_WORDS})[\w\-]*[\"']?\s*[:=]\s*[\"']?\s*[¥￥]?\s*\d[\d,]*", re.I)
# 数字だけの値（5 桁以上）を伏せない属性名・キー（時刻・ID・件数・並び順など、価格ではないことが名前から分かるもの）
SAFE_NAME = re.compile(r"^(?:href|src|srcset|id|class|for|name|rel|type|lang|charset|datetime|colspan|rowspan|width|height|style|role|tabindex|action|target|loading|content-type)$|"
                       r"(?:^|[-_])(?:id|ids|ts|time|date|at|end|start|until|expire|expires|expiry|count|index|len|size|rank|order|seq|version|epoch|stamp|year|num)(?:$|[-_])", re.I)
BARE_NUMBER = re.compile(r"(?<![\d.])\d{5,}(?![\d.])")


def mask_bare_numbers(name: str, value: str) -> tuple[str, int]:
    """名前から価格でないと分からない値以外の、5 桁以上の数字だけの部分を伏せる（属性・JSON の文字列。判定できない数字は出さない側に倒す）。"""
    if SAFE_NAME.search(name or "") or not value:
        return value, 0
    t = _norm(value)
    new, n = BARE_NUMBER.subn(HIDDEN, t)
    return (new, n) if n else (value, 0)


PRICE_ATTR = re.compile(rf"(?:{KEY_WORDS})", re.I)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def has_price(text: str) -> bool:
    t = _norm(_html.unescape(text or ""))
    return bool(PRICE_NOTATION.search(t) or KEYED_NUMBER.search(t))


def mask_text(text: str) -> tuple[str, int]:
    """文字列の価格の表記を「—」にする。全角・HTML 実体参照（&yen; など）も、正規化してから判定する。価格が無ければ元のまま。"""
    if not text:
        return text, 0
    t = _norm(_html.unescape(text))
    new, n = PRICE_NOTATION.subn(HIDDEN, t)
    new, m = KEYED_NUMBER.subn(lambda mm: re.sub(r"[¥￥]?\s*\d[\d,]*$", HIDDEN, mm.group(0)), new)
    return (new, n + m) if (n + m) else (text, 0)


def strip_json(x, stats: dict):
    """JSON の価格を外す。価格を意味するキーは、値の型を問わず外す（数値・数字の文字列・入れ子・配列）。ほかの文字列は価格の表記を「—」にする。"""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if KEY_RE.search(str(k)) and not isinstance(v, bool) and v not in (None, "") and _has_digits(v):
                stats["price_keys_removed"] = stats.get("price_keys_removed", 0) + 1
                continue
            nv = strip_json(v, stats)
            if isinstance(nv, str):
                nv, n2 = mask_bare_numbers(str(k), nv)
                if n2:
                    stats["strings_masked"] = stats.get("strings_masked", 0) + n2
            out[k] = nv
        return out
    if isinstance(x, list):
        return [strip_json(v, stats) for v in x]
    if isinstance(x, str):
        new, n = mask_text(x)
        if n:
            stats["strings_masked"] = stats.get("strings_masked", 0) + n
        return new
    return x


def _strip_dict_strings(k, v, stats):
    return v


def _has_digits(v) -> bool:
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        return bool(re.search(r"\d", _norm(v)))
    if isinstance(v, (list, dict)):
        return bool(re.search(r"\d", json.dumps(v, ensure_ascii=False)))
    return False



class Ctx:
    """価格の公開が許可された取得元の判定。labels: {正規化した取得元の名前 → 価格の公開が許可されているか}。policy: public_gate.Policy（JSON の判定用）。
    None（または labels が空）なら、本文の価格はすべて伏せる。"""

    def __init__(self, labels: dict | None = None, policy=None):
        self.labels = {k: v for k, v in (labels or {}).items() if len(k) >= 2 and not k.replace(".", "").isdigit()}
        self.policy = policy

    def found(self, text: str) -> tuple:
        """(見つかった取得元の名前の集合, すべて価格公開が許可されているか)。1 つも見つからなければ ({}, False)。"""
        t = _norm(text).lower()
        hits = set()
        for k in self.labels:
            i = t.find(k)
            while i != -1:
                j = i + len(k)
                if not ((k[0].isascii() and k[0].isalnum() and i > 0 and t[i - 1].isascii() and t[i - 1].isalnum())
                        or (k[-1].isascii() and k[-1].isalnum() and j < len(t) and t[j].isascii() and t[j].isalnum())):
                    hits.add(k)
                    break
                i = t.find(k, j)
        return hits, bool(hits) and all(self.labels[k] for k in hits)

    def attr_ok(self, label) -> bool:
        return bool(self.labels.get(_norm(label).lower(), False))


TIGHT = {"tr", "li", "article", "dd", "dt", "p", "section", "details", "div"}
TIGHT_MAX = 240
ROWS = {"tr", "li", "article", "dd", "dt", "p", "section", "details", "div", "tbody", "table", "ul", "ol", "dl", "main", "body"}
VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "param", "track"}


class _Rebuild(HTMLParser):
    def __init__(self, stats: dict, ctx: "Ctx | None" = None):
        super().__init__(convert_charrefs=True)
        self.out: list = []
        self.stats = stats
        self.ctx = ctx or Ctx()
        self._raw: str | None = None         # script / style の中
        self._script_attrs: dict = {}
        self.stack = [{"tag": "#root", "ds": None, "text": [], "pend": []}]

    def _bump(self, k, n=1):
        self.stats[k] = self.stats.get(k, 0) + n

    def _ds(self):
        return self.stack[-1]["ds"]

    def _row_entry(self):
        for e in reversed(self.stack):
            if e["tag"] in ROWS or e["tag"] == "#root":
                return e
        return self.stack[0]

    # --- タグ ---
    def _attrs_text(self, tag, attrs, ds):
        parts, changed = [], False
        for k, v in attrs:
            if v is None:
                parts.append(k)
                continue
            nv = v
            if ds is True and k != "data-source":
                parts.append(f'{k}="{_html.escape(nv, quote=True)}"')             # 価格公開が許可された取得元の記録の中の属性
                continue
            if PRICE_ATTR.search(k) and re.search(r"\d", _norm(v)):
                nv, changed = "", True                              # 価格を意味する属性名（data-price など）は値ごと空にする
                self._bump("price_attrs_blanked")
            else:
                m, n = mask_text(v)
                if n:
                    nv, changed = m, True
                    self._bump("attr_prices_masked", n)
                m2, n2 = mask_bare_numbers(k, nv)
                if n2:
                    nv, changed = m2, True
                    self._bump("attr_numbers_masked", n2)
            parts.append(f'{k}="{_html.escape(nv, quote=True)}"')
        return parts, changed

    def _entry_for(self, tag, attrs):
        ds = self._ds()
        for k, v in attrs:
            if k == "data-source" and v:
                ds = self.ctx.attr_ok(v)                              # 要素が取得元を明示している: その取得元の許可に従う（子孫へ引き継ぐ）
        return {"tag": tag, "ds": ds, "text": [], "pend": []}

    def handle_starttag(self, tag, attrs):
        ent = self._entry_for(tag, attrs)
        parts, changed = self._attrs_text(tag, attrs, ent["ds"])
        self.out.append(f"<{tag}" + ("".join(" " + p for p in parts)) + ">")
        if tag not in VOID:
            self.stack.append(ent)
        if tag in ("script", "style"):
            self._raw, self._script_attrs = tag, dict(attrs)
            self._buf: list = []

    def handle_startendtag(self, tag, attrs):
        ent = self._entry_for(tag, attrs)
        parts, changed = self._attrs_text(tag, attrs, ent["ds"])
        self.out.append(f"<{tag}" + ("".join(" " + p for p in parts)) + " />")

    def _close_entry(self):
        e = self.stack.pop()
        parent = self.stack[-1]
        txt = " ".join(e["text"])
        if e["pend"]:
            tight = e["tag"] in TIGHT and len(_norm(txt)) <= TIGHT_MAX              # 取得元と価格が同じ小さな要素にあるときだけ結びつける（広い要素は結びつけない）
            found, ok = self.ctx.found(txt) if tight else (set(), False)
            if found:
                for idx, orig, masked in e["pend"]:
                    self.out[idx] = orig if ok else masked           # 取得元の名前を含む最小の要素: その許可に従う
                    if ok:
                        self._bump("prices_kept_attributed")
            else:
                parent["pend"].extend(e["pend"])                    # 取得元が分からない: 外側の要素で判定する（最後まで分からなければ伏せる）
        parent["text"].append(txt)

    def handle_endtag(self, tag):
        if self._raw == tag:
            self.out.append(self._flush_raw())
            self._raw = None
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i]["tag"] == tag:
                while len(self.stack) > i:
                    self._close_entry()
                break
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._raw:
            self._buf.append(data)
            return
        top = self.stack[-1]
        top["text"].append(data)
        new, n = mask_text(data)
        if not n:
            self.out.append(_html.escape(data, quote=False))
            return
        self._bump("text_prices_masked", n)
        orig, masked = _html.escape(data, quote=False), _html.escape(new, quote=False)
        if top["ds"] is True:
            self.out.append(orig)
        elif top["ds"] is False:
            self.out.append(masked)
        else:
            self.out.append(masked)                                 # 既定は伏せる。行の判定で許可が確認できたら戻す
            self._row_entry()["pend"].append((len(self.out) - 1, orig, masked))

    def handle_comment(self, data):
        new, n = mask_text(data)
        if n:
            self._bump("comment_prices_masked", n)
        self.out.append(f"<!--{new}-->")

    def handle_decl(self, decl):
        self.out.append(f"<!{decl}>")

    def handle_pi(self, data):
        self.out.append(f"<?{data}>")

    def unknown_decl(self, data):
        self.out.append(f"<![{data}]>")

    def _flush_raw(self) -> str:
        body = "".join(self._buf)
        typ = str(self._script_attrs.get("type") or "").lower()
        if self._raw == "style":
            new, n = mask_text(body)
            if n:
                self._bump("style_prices_masked", n)
            return new
        if "json" in typ:                                          # application/json・ld+json・importmap など
            try:
                obj = json.loads(body)
            except ValueError:
                self._bump("json_scripts_emptied")
                return ""
            st: dict = {}
            if self.ctx.policy is not None:
                from src.market import public_gate as _pg
                new = _pg.redact_json(obj, self.ctx.policy, st)       # 取得元ごとの許可で判定（取得元が特定できない価格は外す）
            else:
                new = strip_json(obj, st)
            for k, v in st.items():
                if not k.startswith("_"):
                    self._bump("json_" + k, v)
            return json.dumps(new, ensure_ascii=False).replace("</", "<\\/")
        if code_has_price(body):                                   # インライン JS（初期状態・データの埋め込みなど）: 価格を含むものは中身を空にする
            self._bump("inline_scripts_emptied")
            return "/* removed: price data */"
        return body

    def close(self):
        super().close()
        while len(self.stack) > 1:
            self._close_entry()


def sanitize_html(text: str, stats: dict, ctx: "Ctx | None" = None) -> str:
    p = _Rebuild(stats, ctx)
    p.feed(text)
    p.close()
    return "".join(p.out)


def sanitize_text(text: str, stats: dict, ctx: "Ctx | None" = None) -> str:
    """行ごと: 価格を含む行は、価格公開が許可された取得元の名前だけを含むときに限り残す。それ以外は伏せる。"""
    ctx = ctx or Ctx()
    out = []
    for ln in text.splitlines(keepends=True):
        new, n = mask_text(ln)
        if n:
            found, ok = ctx.found(ln)
            if ok:
                out.append(ln)
                continue
            stats["text_prices_masked"] = stats.get("text_prices_masked", 0) + n
        out.append(new)
    return "".join(out)


def code_has_price(text: str) -> bool:
    """コード（JS・SVG・CSS）に価格がありうるか。キー付きの数字・価格の表記に加え、キーの無い 5 桁以上の数字（変数への代入など）も、取得元を特定できないので価格とみなす。"""
    t = _norm(text)
    return has_price(text) or bool(BARE_NUMBER.search(re.sub(r"#[0-9a-fA-F]{6,8}\b|0x[0-9a-fA-F]+|\bu\+[0-9a-f]+", "", t)))


def leaks_in_html(text: str) -> list:
    """出力した HTML の、価格が残っている場所（独立した検査。再構成とは別にパースして調べる）。"""
    found = []

    class _Chk(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.cur = None
            self.typ = ""

        def handle_starttag(self, tag, attrs):
            for k, v in attrs:
                if v and ((PRICE_ATTR.search(k) and re.search(r"\d", _norm(v))) or has_price(v) or mask_bare_numbers(k, v)[1]):
                    found.append(f"attr:{tag}[{k}]")
            if tag in ("script", "style"):
                self.cur, self.typ = tag, str(dict(attrs).get("type") or "").lower()
                self.buf = []

        def handle_endtag(self, tag):
            if self.cur == tag:
                body = "".join(self.buf)
                if "json" in self.typ:
                    try:
                        for hit in _json_price_keys(json.loads(body)):
                            found.append("json:" + hit)
                    except ValueError:
                        if body.strip():
                            found.append("json:unreadable")
                    if has_price(body):
                        found.append("json:notation")
                elif has_price(body):
                    found.append(f"{self.cur}:price")
                self.cur = None

        def handle_data(self, data):
            if self.cur:
                self.buf.append(data)
            elif has_price(data):
                found.append("text")

        def handle_comment(self, data):
            if has_price(data):
                found.append("comment")

    c = _Chk()
    c.feed(text)
    c.close()
    return found


def _scalar_or_scalar_list(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float, str)):
        return True
    return isinstance(v, list) and bool(v) and all(isinstance(e, (int, float, str)) and not isinstance(e, bool) for e in v)


def _json_price_keys(x, path="") -> list:
    out = []
    if isinstance(x, dict):
        for k, v in x.items():
            if KEY_RE.search(str(k)) and _scalar_or_scalar_list(v) and v not in (None, "") and _has_digits(v):     # 入れ子の記録は子を個別に検査する（件数を持つ要約を価格と誤認しない）
                out.append(f"{path}/{k}")
            out += _json_price_keys(v, f"{path}/{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            out += _json_price_keys(v, f"{path}[{i}]")
    return out


def leaks_in_json(obj) -> list:
    out = _json_price_keys(obj)
    if has_price(json.dumps(obj, ensure_ascii=False)):
        out.append("notation")
    return out


_BOUNDARY = re.compile(r"<(?:tr|li|p|div|article|dd|dt|section|details|h[1-6])\b|\n")


def leaks_unattributed(text: str, ctx: "Ctx") -> list:
    """独立検査（再構成とは別の経路）: 価格の表記・キー付きの数字の前後に、価格公開が許可された取得元の名前（または data-source）が無いものを返す。
    取得元の名前が近くにあっても、許可のない取得元の名前が混じっていれば漏れとみなす。"""
    raw = _html.unescape(text)
    t = _norm(raw)
    low = t.lower()
    bad = []
    for m in list(PRICE_NOTATION.finditer(t)) + list(KEYED_NUMBER.finditer(t)):
        pm = list(_BOUNDARY.finditer(low, 0, m.start()))
        a = pm[-1].start() if pm else 0
        nm = _BOUNDARY.search(low, m.end())
        b = nm.start() if nm else len(low)
        found, ok = ctx.found(low[a:b])
        if found and ok:
            continue
        pre = low[max(0, m.start() - 1500):m.start()]
        ds = re.findall(r'data-source="([^"]*)"', pre)
        if ds and ctx.attr_ok(ds[-1]):
            continue
        bad.append(t[max(0, m.start() - 12):m.end() + 4])
    return bad
