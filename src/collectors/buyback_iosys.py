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

# 商品特定用キーワード（実際のページ表示テキストに合わせた表記）
# 実際のtr行例: "au版SIMフリー iPhone17 Pro\n256GB 未使用品買取価格 157,000円 ..."
# ← "iPhone17 Pro" (iPhone と17の間にスペースなし) であることを確認
SEARCH_KEYWORDS = {
    "iphone17pro256":  ["iPhone17 Pro 256", "iPhone17 Pro\n256", "iPhone17Pro 256"],
    "iphone17pro512":  ["iPhone17 Pro 512", "iPhone17 Pro\n512"],
    # iosys のページ表記は "Pro MAX"（全大文字）であることを確認済み
    "iphone17pm256":   ["iPhone17 Pro MAX 256", "iPhone17 Pro Max 256", "iPhone17 Pro MAX\n256"],
    "iphone17pm512":   ["iPhone17 Pro MAX 512", "iPhone17 Pro Max 512", "iPhone17 Pro MAX\n512"],
    "switch2":         ["Switch 2 日本語・国内専用", "Nintendo Switch 2\n", "Switch 2\n"],
    "switch2_mk":      ["マリオカートワールドセット", "BEE-S-KB6PA"],
    "ps5_pro":         ["CFI-7000B01", "PlayStation5 Pro", "PlayStation 5 Pro", "PS5 Pro"],
}

# 容量キーワード（スマートフォン対象行を絞り込む）
CAPACITY_KEYWORDS = {
    "iphone17pro256": "256",
    "iphone17pro512": "512",
    "iphone17pm256":  "256",
    "iphone17pm512":  "512",
    "switch2":        "",
    "switch2_mk":     "",
    "ps5_pro":        "",
}

# iPhone の Pro と Pro Max を区別するための除外キーワード
# "iPhone17 Pro 256" は "iPhone17 Pro Max 256" にもマッチしてしまうため
# Pro Max 行では "Max" が含まれるので、Pro 専用行を取りたい場合は "Max" を除外する
EXCLUDE_KEYWORDS = {
    # Pro行からPro MAX行を除外（iosys表記は "Pro MAX" 全大文字）
    "iphone17pro256": ["Pro MAX", "Pro Max"],
    "iphone17pro512": ["Pro MAX", "Pro Max"],
    "iphone17pm256":  [],   # Pro MAX なので除外不要
    "iphone17pm512":  [],
    # 本体の行にマリオカートのセット・多言語版を混ぜない（セットの行にも「Switch 2 日本語・国内専用」が含まれる）
    "switch2":        ["マリオカート", "セット", "BEE-S-KB6PA"],
    "switch2_mk":     [],
    "ps5_pro":        [],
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

    国内の SIM フリーの版（国内版・docomo版・au版・Rakuten版）は同額のはず。版どうしで金額が食い違うときは、どれが正しいか
    根拠が取れないので採用しない（None）。1つの版しか読めないときは採用するが、裏付けが無いので "corroborated" は False
    （信頼度を mid にして、確認済みの価格としては扱わない）。
    """
    ok = [r for r in rows if r["model"] == model and r["capacity"] == capacity and not r["excluded"]
          and r["variant"] in IPHONE_VARIANT_PRIORITY and 10000 <= r["new_unopened"] <= 5_000_000]
    if not ok or len({r["new_unopened"] for r in ok}) > 1:
        return None
    ok.sort(key=lambda r: IPHONE_VARIANT_PRIORITY.index(r["variant"]))
    return {**ok[0], "corroborated": len(ok) >= 2, "variants_agreeing": [r["variant"] for r in ok]}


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
            self.last_confidence = "high" if row["corroborated"] else "mid"   # 複数の版が同額なら high、1つだけなら mid
            return row["new_unopened"]
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        cap = CAPACITY_KEYWORDS.get(product_alias, "")
        keywords = SEARCH_KEYWORDS.get(product_alias, [])
        excludes = EXCLUDE_KEYWORDS.get(product_alias, [])

        # ── Step1: <tr> ベース検索 — s-price クラスから取得 ──
        for tr in soup.find_all("tr"):
            row_text = tr.get_text(" ", strip=True)

            # キーワードのいずれかを含む行か確認
            if not any(kw in row_text for kw in keywords):
                continue
            # 除外キーワードが含まれていたらスキップ（Pro vs Pro Max 区別）
            if any(ex in row_text for ex in excludes):
                continue
            # 容量フィルター（256/512）
            if cap and cap not in row_text:
                continue

            # 未使用品価格クラス s-price を優先取得
            s_price = tr.find("span", class_="s-price")
            if s_price:
                m = re.search(r'([\d,]+)円', s_price.get_text(strip=True))
                if m:
                    try:
                        price = int(m.group(1).replace(",", ""))
                        if 10000 <= price <= 5_000_000:
                            return price
                    except ValueError:
                        pass

            # s-price が見つからない場合: spanタグ内の価格を全探索
            for span in tr.find_all("span"):
                span_text = span.get_text(strip=True)
                m = re.search(r'([\d,]+)円', span_text)
                if m:
                    try:
                        price = int(m.group(1).replace(",", ""))
                        if 10000 <= price <= 5_000_000:
                            return price
                    except ValueError:
                        pass

            # さらにフォールバック: 未使用品買取価格のパターンをテキストから抽出
            m_up = re.search(r'未使用品買取価格\s*([\d,]+)円', row_text)
            if m_up:
                try:
                    price = int(m_up.group(1).replace(",", ""))
                    if 10000 <= price <= 5_000_000:
                        return price
                except ValueError:
                    pass

        # ── Step2: テキスト全体にキーワード近傍パターン（ゲーム機系など） ──
        text_full = soup.get_text(" ", strip=True)
        for kw in keywords:
            idx = text_full.find(kw)
            if idx < 0:
                continue
            if any(ex in text_full[idx:idx + 200] for ex in excludes):
                continue
            block = text_full[idx:idx + 300]
            if cap and cap not in block:
                continue
            # 未使用品買取価格 を優先
            for near_pat in [
                r'未使用品買取価格\s*([\d,]+)円',
                r'([\d,]+)円',
            ]:
                m = re.search(near_pat, block)
                if m:
                    try:
                        price = int(m.group(1).replace(",", ""))
                        if 10000 <= price <= 5_000_000:
                            return price
                    except ValueError:
                        pass

        return None  # URLスラッグ推測禁止のため汎用extract_priceも使わない
