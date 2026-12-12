"""イオシス買取 買取価格コレクター（CSV更新用）。

URL変遷:
  旧: https://k-tai-iosys.com/pricelist/  ← 3件のプレースホルダのみ。使用不可
  新: https://k-tai-iosys.com/pricelist/smartphone/iphone/  ← iPhone全機種一覧 ✅
      https://k-tai-iosys.com/pricelist/game/hard/          ← ゲーム機本体一覧 ✅

HTML構造: <span class="s-price">157,000円</span> (未使用品価格)

取得方式: requests（静的HTML、JS不要）
注意: 商品名の表記は "iPhone17 Pro" (スペースなし) であることを確認済み。
"""
import re
from typing import Optional
from src.collectors.buyback_base_csv import BaseCsvBuybackCollector

# 確実に存在するカテゴリページ（URLスラッグ推測禁止）
# 2026-05-25 調査確認済み
PRODUCT_URLS = {
    "iphone17pro256":  "https://k-tai-iosys.com/pricelist/smartphone/iphone/",
    "iphone17pro512":  "https://k-tai-iosys.com/pricelist/smartphone/iphone/",
    "iphone17pm256":   "https://k-tai-iosys.com/pricelist/smartphone/iphone/",
    "iphone17pm512":   "https://k-tai-iosys.com/pricelist/smartphone/iphone/",
    "switch2":         "https://k-tai-iosys.com/pricelist/game/hard/",
    "switch2_mk":      "https://k-tai-iosys.com/pricelist/game/hard/",
    "ps5_pro":         "https://k-tai-iosys.com/pricelist/game/hard/",
}

# ── iPhone の行（構造を読む）──────────────────────────────────────────────────
# 現行のページ（2026-12-12 に確認）は <tr> 1行が「<販売元>版SIMフリー iPhone17 Pro[ MAX] <容量> 未使用品買取価格 N円
# 中古買取価格 N円 ～ N円」。Pro と MAX の間・機種名と容量の間に改行や空白が入る行がある（旧実装はこれで Pro MAX を
# 除外できず、SoftBank 版・海外版の低い価格を拾っていた）。
IPHONE_SPECS = {                      # alias → (機種, 容量)
    "iphone17pro256": ("PRO", "256GB"),
    "iphone17pro512": ("PRO", "512GB"),
    "iphone17pm256":  ("PROMAX", "256GB"),
    "iphone17pm512":  ("PROMAX", "512GB"),
}
# 国内で通常に流通する SIM フリーの版（同じ価格の版）。SoftBank 版・海外版は別の相場なので採用しない
IPHONE_VARIANT_PRIORITY = ("国内版", "docomo版", "au版", "Rakuten版")
NOT_NEW_UNOPENED = ("付属品", "箱のみ", "ジャンク", "ケース", "フィルム", "中古品のみ", "本体のみ")
_IPHONE_ROW = re.compile(
    r"^(?P<variant>[^\s]+?版)\s*SIMフリー\s*iPhone\s*17\s*(?P<model>Pro\s*MAX|Pro)\s*(?P<cap>\d+\s*(?:GB|TB))\s*"
    r"未使用品買取価格\s*(?P<new>[\d,]+)円(?:\s*中古買取価格\s*(?P<used_hi>[\d,]+)円(?:\s*～\s*(?P<used_lo>[\d,]+)円)?)?",
    re.IGNORECASE)

# 根拠の記録（2026-12-12 に取得した現行ページの全72組で確認）:
#  - 国内版・docomo版・au版・Rakuten版の未使用品買取価格は、同じ機種・容量で同額（42組）
#  - SoftBank版は、全72組で国内版のちょうど 80%（未使用品も中古も）。変更前後の差がちょうど25%（166,000 / 132,800 = 1.25）
#    になるのはこのため。ページには理由の説明（「上限」「最大」「条件」などの記載）が無く、版ごとに固定の率で掲示される価格に見える。
#    理由が取れないので、SoftBank版の価格は採用しない（利益計算に入れない）
#  - 価格欄は「未使用品買取価格 N円」の1つの金額（点の値）で、「上限」の表記は無い。中古は「N円 ～ N円」の範囲
#  - ページの注意書きに、故障・不具合は買取不可または大幅減額とある（査定前の掲示価格）。買い替えキャンペーン（2000円アップ）は
#    別のリンクで、価格欄には含まれていない


def parse_iphone_rows(html: str) -> list[dict]:
    """イオシスの iPhone 一覧から、iPhone 17 Pro / Pro Max の未使用品買取価格の行を構造で読む。"""
    from bs4 import BeautifulSoup
    out = []
    for tr in BeautifulSoup(html, "html.parser").find_all("tr"):
        text = " ".join(tr.get_text(" ", strip=True).split())
        m = _IPHONE_ROW.match(text)
        if not m:
            continue
        out.append({"variant": m.group("variant"),
                    "model": re.sub(r"\s+", "", m.group("model")).upper(),
                    "capacity": re.sub(r"\s+", "", m.group("cap")).upper(),
                    "new_unopened": int(m.group("new").replace(",", "")),
                    "used_high": int(m.group("used_hi").replace(",", "")) if m.group("used_hi") else None,
                    "used_low": int(m.group("used_lo").replace(",", "")) if m.group("used_lo") else None,
                    "excluded": [w for w in NOT_NEW_UNOPENED if w in text], "text": text})
    return out


def select_iphone_price(rows: list[dict], model: str, capacity: str) -> Optional[dict]:
    """機種（Pro / Pro Max）・容量が一致し、国内の SIM フリーの版で、付属品などでない行の未使用品買取価格を選ぶ。

    国内の SIM フリーの版（国内版・docomo版・au版・Rakuten版）は同額のはず。
    - 採用対象の価格が食い違う（版どうし、または同じ版の重複行どうし）: 根拠が取れないので採用しない（None）
    - 異なる版が2つ以上あり、同額: corroborated=True（信頼度 high）
    - 1つの版だけ（同じ版の重複行だけを含む）: 採用するが corroborated=False（信頼度 mid）。行数では数えない
    価格はイオシス1社の査定前の掲示価格（他店・他の根拠での裏付けではない）。
    """
    ok = [r for r in rows if r["model"] == model and r["capacity"] == capacity and not r["excluded"]
          and r["variant"] in IPHONE_VARIANT_PRIORITY and 10000 <= r["new_unopened"] <= 5_000_000]
    if not ok or len({r["new_unopened"] for r in ok}) > 1:
        return None
    variants = sorted({r["variant"] for r in ok}, key=IPHONE_VARIANT_PRIORITY.index)
    first = next(r for r in ok if r["variant"] == variants[0])
    return {**first, "corroborated": len(variants) >= 2, "variants_agreeing": variants}


# ── ゲーム機の行（型番で読む）─────────────────────────────────────────────────
# 商品行の型番と「未使用品買取価格」を確認できた行だけを採用する（隣の商品の価格・中古だけの行・旧型番の行は取らない）。
# Switch 2 本体（日本語・国内専用）= BEE-S-KB6CA、マリオカートワールドセット = BEE-S-KB6PA。
# PS5 Pro は商品マスターの現行型番 CFI-7100B01 の行だけ。イオシスに載る旧型番 CFI-7000B01 は現行に紐づけない
# （旧型番を商品マスターに新設する作業は別。ページに CFI-7100B01 が無ければ未取得）。
GAME_SPECS = {
    "switch2":    {"code": "BEE-S-KB6CA", "forbid": ("BEE-S-KB6PA", "マリオカート")},
    "switch2_mk": {"code": "BEE-S-KB6PA", "forbid": ()},
    "ps5_pro":    {"code": "CFI-7100B01", "forbid": ("CFI-7000",)},
}
_GAME_NEW = re.compile(r"未使用品買取価格\s*(?P<new>[\d,]+)円")
_GAME_NAME_END = re.compile(r"未使用品買取価格|中古買取価格|申込み")

# 取得失敗の理由（ゲーム機）:
#   product_not_listed … 対象型番の適格な商品行が無い（旧型番しか無い場合・別の商品の行しか無い場合を含む）
#   price_not_found    … 対象型番は掲載されているが、未使用品の価格が読めない（価格欄の欠落・解析不能・中古だけ・金額の矛盾）
GAME_NOT_LISTED = "product_not_listed"
GAME_PRICE_UNREADABLE = "price_not_found"


def parse_game_rows(html: str) -> list[dict]:
    """ゲーム機の一覧の <tr> を読む。new は「未使用品買取価格 N円」（無ければ None。中古価格は new にしない）。"""
    from bs4 import BeautifulSoup
    out = []
    for tr in BeautifulSoup(html, "html.parser").find_all("tr"):
        text = " ".join(tr.get_text(" ", strip=True).split())
        m = _GAME_NEW.search(text)
        end = _GAME_NAME_END.search(text)
        out.append({"name": text[:end.start()].strip() if end else text, "new_unopened": int(m.group("new").replace(",", "")) if m else None,
                    "has_used": "中古買取価格" in text, "text": text})
    return out


def _code_re(code: str):
    return re.compile(r"(?<![A-Za-z0-9-])" + re.escape(code) + r"(?![A-Za-z0-9])")


def select_game_price(html_or_rows, alias: str) -> tuple[Optional[dict], str]:
    """(採用する行 or None, 理由)。理由は "ok" / GAME_NOT_LISTED / GAME_PRICE_UNREADABLE。

    対象型番の適格な行（型番があり、別の商品の印・付属品の語が無い行）の未使用品買取価格だけを採用する。中古価格しかない行・
    価格欄が無い行・金額が範囲外の行からは採らず、適格な行どうしで価格が食い違うときも採らない。
    """
    spec = GAME_SPECS.get(alias)
    if not spec:
        return None, GAME_NOT_LISTED
    code = _code_re(spec["code"])
    rows = html_or_rows if isinstance(html_or_rows, list) else parse_game_rows(html_or_rows)
    eligible = [r for r in rows if code.search(r["name"]) and not any(f in r["name"] for f in spec["forbid"])
                and not any(w in r["name"] for w in NOT_NEW_UNOPENED)]
    if not eligible:
        if not isinstance(html_or_rows, list):
            # 行の構造が無いページ（平文）に対象型番が書かれているときは、掲載はあるが読めない（掲載なしではない）
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html_or_rows, "html.parser")
            for tr in soup.find_all("tr"):
                tr.decompose()
            if code.search(" ".join(soup.get_text(" ", strip=True).split())):
                return None, GAME_PRICE_UNREADABLE
        return None, GAME_NOT_LISTED
    prices = [r["new_unopened"] for r in eligible]
    if any(p is None or not (10000 <= p <= 5_000_000) for p in prices) or len(set(prices)) > 1:
        return None, GAME_PRICE_UNREADABLE          # 価格欄の欠落・中古だけ・範囲外・矛盾
    return eligible[0], "ok"


class IosysCsvCollector(BaseCsvBuybackCollector):
    SHOP_ID   = "iosys"
    SHOP_NAME = "イオシス"
    BASE_URL  = "https://k-tai-iosys.com/"
    REQUIRES_JS = False

    def _build_url(self, product_alias: str, product_name: str) -> str:
        return PRODUCT_URLS.get(product_alias, "")

    def _parse_price(self, html: str, product_alias: str, product_name: str) -> Optional[int]:
        if product_alias in IPHONE_SPECS:
            # iPhone は構造を読んだ行だけから選ぶ（ゆるいテキスト検索には戻らない。Pro / Pro Max・容量・版の取り違えを防ぐ）
            model, cap = IPHONE_SPECS[product_alias]
            row = select_iphone_price(parse_iphone_rows(html), model, cap)
            if not row:
                return None
            self.last_confidence = "high" if row["corroborated"] else "mid"   # 異なる版が2つ以上同額なら high、1つの版だけなら mid
            return row["new_unopened"]
        if product_alias in GAME_SPECS:
            row, why = select_game_price(html, product_alias)
            if row:
                self.last_confidence = "high"
                return row["new_unopened"]
            self.last_failure_reason = why            # product_not_listed（掲載なし）か price_not_found（掲載はあるが価格が読めない）
            return None
        return None  # URLスラッグ推測禁止のため汎用extract_priceも使わない
