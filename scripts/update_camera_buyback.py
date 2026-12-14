#!/usr/bin/env python3
"""カメラ新品/未使用買取価格 取得コレクター（Task 2 / 次フェーズ）。

対象カメラ × カメラ買取店から「新品・未使用・未開封」の買取価格を毎日取得する。
取得できた店舗は auto_scraped として buyback_prices に保存（状態は価格の直前の表示から決める。新品同様=used_s）。
取得できない店舗は理由を記録し、manual_buyback_prices.csv の manual_today（手動確認）を
フォールバックとして温存する（このスクリプトは manual 行を削除しない）。

取得失敗理由（fetch_failed）:
  timeout / http_error / site_blocked / price_not_found / product_not_listed / not_supported

出力:
  exports/camera_buyback_status.json   （店舗×商品の成功/失敗・理由・成功率）

実行:
  python scripts/update_camera_buyback.py [--verbose] [--no-scrape]

注意:
  各買取店の新品/未使用買取見積は多くが JS フォーム・要ログインで、HTML から確定値を
  取得できないことが多い。その場合は本スクリプトが理由を記録し、manual_today を使う。
  実セレクタが用意でき次第、_parse_buyback_price() を店舗別に拡張する。
"""
import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
STATUS_PATH = ROOT / "exports" / "camera_buyback_status.json"

logger = logging.getLogger("update_camera_buyback")

# ── カメラ機種マスター（Camera Buyback Expansion）──
# 1機種= alias(=product_id の prod_ 抜き) / brand / name / retail(概算定価) /
#   variants(検索キーワード候補) / strict 一致ルール:
#     require_any  : 大文字・空白除去トークン（いずれか含む）
#     include_all  : 大文字・空白除去トークン（すべて含む）
#     include_raw_any: 生テキスト部分一致（いずれか含む。日本語語句用）
#     exclude      : 大文字・空白除去トークン（含んだら不一致）
#     exclude_raw  : 生テキスト部分一致（含んだら不一致）
CAMERA_MODELS = {
    # FUJIFILM
    "x100vi":   {"brand": "FUJIFILM", "name": "FUJIFILM X100VI", "retail": 280000,
                 "variants": ["X100VI", "X100 VI", "FUJIFILM X100VI"],
                 "require_any": ["X100VI"]},
    "gfx100rf": {"brand": "FUJIFILM", "name": "FUJIFILM GFX100RF", "retail": 750000,
                 "variants": ["GFX100RF", "GFX 100RF", "FUJIFILM GFX100RF"],
                 "require_any": ["GFX100RF"]},
    "xt5":      {"brand": "FUJIFILM", "name": "FUJIFILM X-T5", "retail": 280000,
                 "variants": ["X-T5", "FUJIFILM X-T5", "XT5"],
                 "require_any": ["X-T5", "XT5"]},
    # RICOH
    "gr3":      {"brand": "RICOH", "name": "RICOH GR III", "retail": 110000,
                 "variants": ["RICOH GR III", "GR III", "GR3"],
                 "require_any": ["GRIII", "GR3"], "exclude": ["IIIX", "3X", "HDF"],
                 "exclude_raw": ["Monochrome", "モノクローム"]},
    "gr3x":     {"brand": "RICOH", "name": "RICOH GR IIIx", "retail": 130000,
                 "variants": ["RICOH GR IIIx", "GR IIIx", "GR3x"],
                 "require_any": ["GRIIIX", "GR3X", "IIIX"], "exclude": ["HDF"]},
    "gr4":      {"brand": "RICOH", "name": "RICOH GR IV", "retail": 195000,
                 "variants": ["RICOH GR IV", "GR IV", "GR4"],
                 "require_any": ["GRIV", "GR4"], "exclude": ["HDF", "IIIX", "3X", "MONOCHROME"],
                 "exclude_raw": ["モノクローム", "モノクロ"]},
    "gr4_hdf":  {"brand": "RICOH", "name": "RICOH GR IV HDF", "retail": 200000,
                 "variants": ["RICOH GR IV HDF", "GR IV HDF", "GR4 HDF"],
                 "require_any": ["GRIV", "GR4"], "include_all": ["HDF"],
                 # Monochrome と互いに除外する（同じ検索結果のページの候補を使い回すので。Phase 13 レビュー L-7）
                 "exclude": ["MONOCHROME"], "exclude_raw": ["モノクローム", "モノクロ"]},
    "gr4_mono": {"brand": "RICOH", "name": "RICOH GR IV Monochrome", "retail": 210000,
                 "variants": ["RICOH GR IV Monochrome", "GR IV Monochrome", "GR4 モノクローム"],
                 "require_any": ["GRIV", "GR4"], "include_raw_any": ["Monochrome", "MONOCHROME", "モノクローム", "モノクロ"],
                 "exclude": ["HDF"]},
    # SONY
    # Sony は曖昧な α 表記（A7RV⊂A7RVI 等の連結誤一致）を避け、明確な ILCE/ILME 型番コードで判定。
    "a7rv":     {"brand": "SONY", "name": "SONY α7R V", "retail": 440000,
                 "variants": ["SONY α7R V", "α7R V ILCE-7RM5", "ILCE-7RM5"],
                 "require_any": ["ILCE7RM5"]},
    "a1ii":     {"brand": "SONY", "name": "SONY α1 II", "retail": 990000,
                 "variants": ["SONY α1 II", "α1 II ILCE-1M2", "ILCE-1M2"],
                 "require_any": ["ILCE1M2"]},
    "a7cr":     {"brand": "SONY", "name": "SONY α7CR", "retail": 330000,
                 "variants": ["SONY α7CR", "α7CR ILCE-7CR", "ILCE-7CR"],
                 "require_any": ["ILCE7CR"]},
    "fx3":      {"brand": "SONY", "name": "SONY FX3", "retail": 520000,
                 "variants": ["SONY FX3", "ILME-FX3"],
                 "require_any": ["ILMEFX3"], "exclude": ["ILMEFX3A"]},
    # CANON
    "r5ii":     {"brand": "CANON", "name": "Canon EOS R5 Mark II", "retail": 620000,
                 "variants": ["Canon EOS R5 Mark II", "EOS R5 Mark II", "R5 Mark II"],
                 "require_any": ["R5MARKII", "R5II", "R5M2"], "exclude": ["R5MARKIII", "R5III", "R5M3"]},
    "r6ii":     {"brand": "CANON", "name": "Canon EOS R6 Mark II", "retail": 390000,
                 "variants": ["Canon EOS R6 Mark II", "EOS R6 Mark II", "R6 Mark II"],
                 "require_any": ["R6MARKII", "R6II", "R6M2"], "exclude": ["R6MARKIII", "R6III", "R6M3"]},
    "r3":       {"brand": "CANON", "name": "Canon EOS R3", "retail": 830000,
                 "variants": ["Canon EOS R3", "EOS R3"],
                 "require_any": ["EOSR3"]},
    # NIKON
    "z8":       {"brand": "NIKON", "name": "Nikon Z8", "retail": 590000,
                 "variants": ["Nikon Z8", "Z8"],
                 "require_any": ["NIKONZ8", "Z8"], "exclude": ["Z80"]},
    "zf":       {"brand": "NIKON", "name": "Nikon Zf", "retail": 290000,
                 "variants": ["Nikon Zf", "Z f"],
                 "require_any": ["NIKONZF", "Z F"], "exclude": ["ZFC"],
                 "include_raw_any": ["Zf", "Ｚｆ", "NIKON"]},
    "z9":       {"brand": "NIKON", "name": "Nikon Z9", "retail": 700000,
                 "variants": ["Nikon Z9", "Z9"],
                 "require_any": ["NIKONZ9", "Z9"]},
    # LEICA
    "q3":       {"brand": "LEICA", "name": "Leica Q3", "retail": 880000,
                 "variants": ["Leica Q3", "LEICA Q3", "ライカ Q3"],
                 "require_any": ["LEICAQ3", "ライカQ3", "Q3"],
                 "exclude": ["Q30", "Q3X", "Q343"], "exclude_raw": ["モノクローム", "Monochrom"],
                 # 通常版（黒・日本向け）の商品コード。Leica 公式テクニカルデータ（pm-19539-JP、2023年5月版）:
                 # 「商品コード 黒: 19 080 EU/US/CN, 19 081 JP, 19 082 ROW」。メタリックグレー（19 21x）・
                 # 43・モノクローム・海外向け（19080/19082）は別 SKU
                 "require_code_any": ["19081"]},
    "m11":      {"brand": "LEICA", "name": "Leica M11", "retail": 1180000,
                 "variants": ["Leica M11", "LEICA M11"],
                 "require_any": ["LEICAM11", "M11"],
                 "exclude": ["M11P", "M11D", "M11MONOCHROM", "M11V"], "exclude_raw": ["モノクローム", "Monochrom"],
                 # 通常版の商品コードは公式資料で未確認（2026-10-02 時点で取得できず）。確認できるまで
                 # どの行とも結びつけない（推測したコードで価格を割り当てない）。空のリスト = UNVERIFIED
                 "require_code_any": []},
}

# 派生リスト（既存コードとの互換用）
CAMERA_ALIASES = list(CAMERA_MODELS.keys())
CAMERA_KEYWORDS = {a: (m.get("variants") or [m["name"]])[0] for a, m in CAMERA_MODELS.items()}
CAMERA_MODEL_KW = {a: (m.get("variants") or [m["name"]])[0] for a, m in CAMERA_MODELS.items()}
# フジヤ用：機種ごとの検索キーワード候補（最大3件で実行時間を抑制）
FUJIYA_KEYWORD_VARIANTS = {a: (m.get("variants") or [m["name"]])[:3] for a, m in CAMERA_MODELS.items()}

# 優先実装対象（Task 2: まず3店舗に絞る）
PRIORITY_SHOPS = {"src_mapcamera", "src_fujiya", "src_kitamura"}


# 全機種共通で「別の商品」とみなす表記（限定版・記念版・キット・発売前の予約品）。
# 監視対象はすべてボディ単体の通常版（config/products.yaml）なので、これらの価格は使わない。
# 2026-10-02: GR IV 30th Anniversary Edition Kit・GR III Street Edition・X100VI Limited Edition・
#             レンズキット（X-T5 / EOS R5 II / R6 II / Zf）を通常版として採用していた
GLOBAL_EXCLUDE_UPPER = ("EDITION", "LIMITED", "ANNIVERSARY", "SAFARI", "KIT", "キット",
                        "限定", "周年", "記念", "EU/US/CN", "海外",
                        # アクセサリー（本体ではない）
                        "グリップ", "ケース", "チャージャー", "ストラップ", "バッテリー", "フード")
GLOBAL_EXCLUDE_RAW = ("発売予定", "予約受付", "用 ")


def _strict_model_match(item_text: str, alias: str) -> bool:
    """商品名テキストが対象機種に厳密一致するか（データ駆動・全機種対応）。
    require_any / include_all / include_raw_any / exclude / exclude_raw で判定。
    限定版・キット・発売前の予約品（GLOBAL_EXCLUDE_*）は全機種で一致としない。
    """
    m = CAMERA_MODELS.get(alias)
    if not m:
        return False
    raw = item_text or ""
    # 価格・段の表記より前（商品名の部分）だけで判定する（「買取金額」などの語で誤判定しない）
    name_part = re.split(r"買取金額|基準査定額|新品同様|[¥￥]", raw, maxsplit=1)[0]
    up = name_part.upper().replace(" ", "").replace("　", "")
    if any(x in up for x in GLOBAL_EXCLUDE_UPPER) or any(x in name_part for x in GLOBAL_EXCLUDE_RAW):
        return False
    # 通常版の商品コードが決まっている機種は、コードが一致する行だけを使う
    if "require_code_any" in m:
        codes = m["require_code_any"]
        if not codes:
            return False          # 商品コードが未確認の機種（UNVERIFIED）は結びつけない
        if not any(re.search(rf"(?<!\d){c}(?!\d)", name_part) for c in codes):
            return False
    # Sony の「α」(ギリシャ文字/全角) を A に正規化してから判定
    t = (raw.replace("α", "A").replace("Α", "A").replace("ａ", "A")
         .upper().replace(" ", "").replace("　", "").replace("-", ""))
    # 除外条件（先に評価）
    for ex in m.get("exclude", []):
        if ex.upper().replace(" ", "").replace("-", "") in t:
            return False
    for exr in m.get("exclude_raw", []):
        if exr in raw:
            return False
    # require_any: いずれか必須
    req = [r.upper().replace(" ", "").replace("-", "") for r in m.get("require_any", [])]
    if req and not any(r in t for r in req):
        return False
    # include_all: すべて必須
    inc = [i.upper().replace(" ", "").replace("-", "") for i in m.get("include_all", [])]
    if inc and not all(i in t for i in inc):
        return False
    # include_raw_any: 生テキストでいずれか必須
    incr = m.get("include_raw_any", [])
    if incr and not any(i in raw for i in incr):
        return False
    return True


# 買取価格の直前の状態の表示 → 保存する状態（Phase 11）。
# フジヤの買取一覧は「新品同様 ￥190,000 良品 ￥189,000」のように中古の等級ごとの価格で、
# 「新品同様」は中古の最上位の等級（新品未開封ではない）。新品未開封として保存すると、
# 新品の仕入れと同じ状態の売値に見えてしまう。
_CONDITION_LABELS_TO_CODE = (
    ("新品同様", "used_s"),
    ("未開封", "new_unopened"),
    ("新品", "new_unopened"),
    ("美品", "used_a"),
    ("良品", "used_b"),
)


# 中古・未使用の等級の表示（これがあるのに価格の状態を読めないときは、新品と決めつけない）
_USED_HINT_RE = r"新品同様|未使用|美品|良品|並品|中古|難あり|ジャンク"


def _condition_for_price(matched_item: str, price: int, default: str = "new_unopened") -> str:
    """採用した価格のすぐ前に書かれた状態の表示から状態を決める。

    表示が読めないとき、文字列に中古・未使用の等級の表示があれば unknown（新品と決めつけない）。
    等級の表示も無ければ default のまま。
    """
    import re as _re
    if not matched_item or not price:
        return default
    m = _re.search(r"(新品同様|未開封|新品|美品|良品)\s*[￥¥]\s*" + _re.escape(f"{price:,}") + r"(?![\d,])",
                   matched_item)
    if m:
        return dict(_CONDITION_LABELS_TO_CODE)[m.group(1)]
    return "unknown" if _re.search(_USED_HINT_RE, matched_item) else default


def _pick_item_url(alias: str, item_link_candidates: list, base_url: str) -> tuple[Optional[str], bool]:
    """機種に厳密一致する商品個別ページURLを選ぶ。

    DOM から収集した item_link_candidates（[{text, href}]）のうち、機種一致した
    アンカーの href を商品URLとして返す。相対URLは base_url で絶対化する。

    Returns:
        (item_url, verified): 個別ページが見つかれば (絶対URL, True)。
                              見つからなければ (None, False)。
    """
    if not item_link_candidates:
        return None, False
    import urllib.parse as _up
    for c in item_link_candidates:
        text = (c or {}).get("text", "") or ""
        href = (c or {}).get("href", "") or ""
        if not href:
            continue
        if _strict_model_match(text, alias):
            try:
                abs_url = _up.urljoin(base_url, href)
            except Exception:
                abs_url = href
            # 検索ページ自身（list.aspx?keyword=...）は個別ページではないので除外
            if "list.aspx" in abs_url and "keyword=" in abs_url:
                continue
            if abs_url.startswith("http"):
                return abs_url, True
    return None, False


import re as _re_tier  # noqa: E402
# 富士屋等の段階表示「(段) 新品同様 ￥X 良品 ￥Y」から段ラベルと新品同様価格を抽出。
# 段ラベル例: 基準査定額 / 買取のみ10%UP / 下取は15%UP
_TIER_RE = _re_tier.compile(
    r"(買取金額|基準査定額|買取のみ\s?[0-9]+%UP|下取は?\s?[0-9]*%?UP|下取り?|トレードイン)"
    r"[^¥￥]{0,12}新品同様[^¥￥\d]{0,4}[¥￥]\s?([0-9]{1,3}(?:,[0-9]{3})+)"
)
# 現金買取の段のラベル（これ以外の段は下取・条件付きとして扱う）
_CASH_TIER_LABELS = ("買取金額", "基準査定額", "買取のみ")


def _select_cash_buyback_price(item_text: str):
    """段階表示テキストから「下取(トレードイン)を除いた現金買取の最高値」を返す。

    富士屋は 基準査定額 < 買取のみX%UP < 下取はX%UP の3段階を併記するため、
    最高値をそのまま採ると下取(trade-in)価格を買取価格として誤採用してしまう。
    下取段を除外し、基準査定額・買取のみ段の中から最高値（現金買取の最高額）を返す。
    段構造が無ければ None（呼び出し側で従来の候補価格にフォールバック）。
    """
    raw = item_text or ""
    tiers = _TIER_RE.findall(raw)
    if not tiers:
        return None
    cash = []
    for label, price in tiers:
        if not label.startswith(_CASH_TIER_LABELS):
            continue  # 下取(trade-in)・条件付きの段は現金買取ではないため除外
        try:
            cash.append(int(price.replace(",", "")))
        except ValueError:
            continue
    return max(cash) if cash else None


def classify_tier_text(item_text: str) -> str:
    """段階表示の有無と種類を返す: "CASH_TIERS"（現金買取の段あり）/ "TRADE_IN_ONLY"（下取・条件付きの段だけ）/
    "NO_TIERS"（段の表示なし）。"""
    tiers = _TIER_RE.findall(item_text or "")
    if not tiers:
        return "NO_TIERS"
    if any(label.startswith(_CASH_TIER_LABELS) for label, _ in tiers):
        return "CASH_TIERS"
    return "TRADE_IN_ONLY"


def _select_camera_buyback(candidates: list, alias: str) -> dict:
    """買取候補から機種厳密一致の価格を選び、採用/不採用の追跡情報を返す（Task 2）。
    戻り値 dict:
      price, confidence(high/None), matched_item, used_for_save(bool),
      all_price_candidates, rejected_candidates(rejection_reason付)
    strict model match + 買取文脈 + price>0 → high。
    strict 一致が無ければ採用しない（販売/別機種価格の誤採用を防ぐ）。
    """
    cands = [c for c in (candidates or []) if (c.get("price", 0) or 0) > 0]
    out = {"price": None, "confidence": None, "matched_item": "", "used_for_save": False,
           "all_price_candidates": [], "rejected_candidates": []}
    for c in cands:
        it = (c.get("item_text", "") or "")
        rec = {"price": c.get("price"), "item": it[:70], "near_buyback": bool(c.get("near_buyback"))}
        out["all_price_candidates"].append(rec)
        if not c.get("near_buyback"):
            out["rejected_candidates"].append({**rec, "rejection_reason": "not_buyback_context"})
        elif not _strict_model_match(it, alias):
            out["rejected_candidates"].append({**rec, "rejection_reason": "model_mismatch"})
    strict = [c for c in cands if c.get("near_buyback") and _strict_model_match(c.get("item_text", ""), alias)]
    # 段階表示（買取金額/基準査定額/買取のみ%UP/下取は%UP）がある候補は、現金買取の段の価格だけを使う。
    # 下取・条件付きの段しか読めない候補は採用しない（最高値で代用しない: 下取価格を現金買取にしないため）。
    priced = []
    for c in strict:
        item_text = c.get("item_text", "") or ""
        kind = classify_tier_text(item_text)
        if kind == "CASH_TIERS":
            cash_price = _select_cash_buyback_price(item_text)
            if cash_price:
                priced.append((cash_price, c, "BUYBACK_CASH", c.get("price") != cash_price))
            continue
        if kind == "TRADE_IN_ONLY":
            out["rejected_candidates"].append({"price": c.get("price"), "item": item_text[:70],
                                               "rejection_reason": "trade_in_or_conditional_only"})
            continue
        priced.append((c.get("price", 0), c, "BUYBACK_CASH", False))
    if priced:
        price, best, kind, excluded = max(priced, key=lambda t: t[0])
        item_text = best.get("item_text", "") or ""
        if excluded:
            out["tradein_tier_excluded"] = True
            out["raw_max_price"] = best.get("price")  # 参考: 段込みの最高値（下取段の可能性）
        # 状態: 段階表示（_TIER_RE）の現金の段は「新品同様」の価格なので中古（used_s）。
        # 段の無い候補は、切る前の文字列で価格の直前の表示から決める（140文字で切ると表示が落ちる）
        _cond = "used_s" if classify_tier_text(item_text) == "CASH_TIERS" else _condition_for_price(item_text, price)
        out.update(price=price, confidence="high", price_kind=kind,
                   matched_item=item_text[:140], used_for_save=True, condition=_cond)
    return out

def _all_candidates_are_other_models(sel: dict) -> bool:
    """買取の価格の候補が1つ以上あり、そのすべてが別の機種・版（model_mismatch）として退けられたか。

    検索結果に「GR III HDF」「Q3 43」のような別の版しか無いとき、価格は読めている（読み取りの失敗ではない）。
    探している機種は店に掲載が無い（product_not_listed）。price_not_found と混ぜると、店ごとの打ち切りの数に入り、
    ほかの機種の取得まで止めてしまう。採用できた価格が無く、買取の文脈の候補が全部別の機種のときだけ True。
    """
    if not sel or sel.get("used_for_save"):
        return False
    near = [c for c in sel.get("all_price_candidates") or [] if c.get("near_buyback")]
    if not near:
        return False
    rej = [c for c in sel.get("rejected_candidates") or [] if c.get("near_buyback")]
    return len(rej) >= len(near) and all(c.get("rejection_reason") == "model_mismatch" for c in rej)


def _pw_success_other_models(pw: dict, sel: dict) -> bool:
    """Playwright の取得に成功（レンダリング済みの html があり、理由が空）し、候補が全部別の機種・版か。

    遮断・429・robots（pw の reason が入る）と、販売価格だけのページ（買取の文脈なし）は呼び出し側で先に分類済み。
    ここでは「取れているのに探している機種が無い」だけを True にする。
    """
    return bool(pw and pw.get("html") and not pw.get("reason") and _all_candidates_are_other_models(sel))


# ── カメラのキタムラ（ネット中古の「買取り価格相場」）──────────────────────────────
# 表示は「買取り最高値」（上限の目安・状態ランクの指定なし・「正式な査定は状態確認後」）。通常の買取価格ではないので、
# 保存（DB）・利益計算・ランキング・通知には使わず、取得ログ（detail の reference_price）に参考値として残すだけ。
KITAMURA_PRICE_KIND = "buyback_max_reference"
KITAMURA_PRICE_NOTE = ("買取り最高値（上限の目安・状態ランク未指定）。通常の買取価格として保存せず、利益計算・ランキング・通知に使わない。"
                       "下取りの加算・キャンペーン額は含まない")
_KITAMURA_BRANDS = ("RICOH", "FUJIFILM", "CANON", "NIKON", "SONY", "LEICA", "PANASONIC", "OM SYSTEM")
_KITAMURA_PRICE_RE = re.compile(r"買取り最高値\s*】?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*円")
KITAMURA_NOT_FOUND_TEXT = "指定されたページが見つかりませんでした"
KITAMURA_NO_RESULTS_TEXT = "条件に該当する商品は見つかりませんでした"
# ページを読む JS（描画済みの DOM から、結果の一覧と画面の状態だけを取り出す）
_KITAMURA_PROBE_JS = r"""
() => {
  const txt = (document.body && document.body.innerText) || "";
  const items = [...document.querySelectorAll('.product-info')].map(el => ({
    name: ((el.querySelector('.product-name') || {}).innerText || "").trim(),
    category: ((el.querySelector('.product-category') || {}).innerText || "").trim(),
    price_text: ((el.querySelector('.product-price') || {}).innerText || "").trim(),
  }));
  let state = 'unknown';
  if (txt.includes('%(nf)s')) state = 'page_not_found';
  else if (items.length) state = 'results';
  else if (txt.includes('%(nr)s')) state = 'no_results';
  const m = txt.match(/[0-9]+件中[^\n]*/);
  return {state, items, total_text: m ? m[0] : "", url: location.href};
}
""" % {"nf": KITAMURA_NOT_FOUND_TEXT, "nr": KITAMURA_NO_RESULTS_TEXT}


def _kitamura_query(alias: str) -> str:
    """キタムラの検索語。キタムラの商品名はブランド名がカタカナ（リコー GR IIIx）なので、先頭の英字のブランド名を外す。"""
    q = CAMERA_MODEL_KW.get(alias, CAMERA_KEYWORDS.get(alias, alias))
    for b in _KITAMURA_BRANDS:
        if q.upper().startswith(b + " ") and len(q) > len(b) + 1:
            return q[len(b) + 1:]
    return q


def _kitamura_amount(price_text) -> Optional[int]:
    """価格欄の文字列 → 「買取り最高値」の金額。読めない（表記が違う・範囲外）ときは None。下取りの加算・販売価格は読まない。"""
    m = _KITAMURA_PRICE_RE.search(str(price_text or ""))
    if not m:
        return None
    try:
        amount = int(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return amount if 10_000 <= amount <= 1_500_000 else None


def _kitamura_rows(items: list) -> list:
    """描画済みの一覧の行 → [{name, amount}]。商品名がある行は全部残し、金額を読めない行は amount=None
    （金額を読めた行だけに絞ると、対象機種が載っているのに価格欄だけ読めないのを「未掲載」と取り違える）。"""
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if name:
            out.append({"name": name, "amount": _kitamura_amount(it.get("price_text"))})
    return out


def _kitamura_parse_items(items: list) -> list:
    """金額を読めた行だけ [{name, amount}]（候補の記録用。機種の掲載有無の判断には使わない）。"""
    return [r for r in _kitamura_rows(items) if r["amount"] is not None]


def _kitamura_classify(items: list, alias: str) -> dict:
    """結果の一覧から、この機種の参考値を決める。先に商品名で対象行を照合し、そのあとで金額を見る。
    戻り値 {"kind": reference|not_listed|ambiguous|target_unreadable|unreadable, ...}。

    - 対象行 = 機種が厳密に一致する行（限定版・キット・HDF など別の版は _strict_model_match が除外）。金額の読める・読めないは問わない
    - 行が1つも無い → unreadable（一覧の形が読めない）
    - 対象行が無い（他の機種・別の版しか載っていない）→ not_listed。打ち切りに数えない
    - 対象行はあるが、価格欄が読めない行が1つでもある → target_unreadable（price_not_found）。他機種の価格が読めても、
      読めた1件だけで金額が一致した扱いにしない
    - 対象行がすべて読めて、金額が2つ以上に分かれる（色・版を区別できない）→ ambiguous。最高値を機械的に採らない
    - 金額が1つに決まるときだけ reference（同じ金額の重複行は1つ）
    """
    rows = _kitamura_rows(items)
    if not rows:
        return {"kind": "unreadable", "matched": []}
    matched = [r for r in rows if _strict_model_match(r["name"], alias)]
    if not matched:
        return {"kind": "not_listed", "matched": [], "listed_names": [r["name"] for r in rows]}
    if any(r["amount"] is None for r in matched):
        return {"kind": "target_unreadable", "matched": matched,
                "unreadable_names": [r["name"] for r in matched if r["amount"] is None]}
    amounts = sorted({r["amount"] for r in matched})
    if len(amounts) > 1:
        return {"kind": "ambiguous", "matched": matched, "amounts": amounts}
    return {"kind": "reference", "matched": matched, "amount": amounts[0], "item": matched[0]["name"]}


# 共通の検索ルートの存在を確かめる対照の検索語（どの機種でもない一般の語。結果一覧か「検索結果0件」が出ればルートは存在する）
KITAMURA_ROUTE_CONTROL_QUERY = "カメラ"


def _kitamura_route_verdict(control: dict) -> str:
    """対照の検索の結果 → ルートの判定。missing = 対照の検索でもページ不存在（共通のルートが存在しない）／exists = 結果一覧か
    検索結果0件が表示された／unknown = 遮断・失敗などで確かめられなかった（店全体を止める根拠にしない）。"""
    control = control or {}
    if control.get("reason") == "page_not_found":
        return "missing"
    state = (control.get("kitamura") or {}).get("state")
    if not control.get("reason") and state in ("results", "no_results"):
        return "exists"
    return "unknown"


def _kitamura_state_reason(kit: dict) -> str:
    """描画済みのページの状態 → 失敗の理由（空なら結果あり）。ページ不存在はこの検索1件の事情（page_not_found。数えず、
    後続は止めない。ルート全体の不存在かは別の検索で確かめる）、検索結果0件は機種ごとの事情（product_not_listed。
    後続は止めない）、どれでもない表示は価格の読み取りの失敗。"""
    state = (kit or {}).get("state")
    if state == "page_not_found":
        return "page_not_found"
    if state == "no_results":
        return "product_not_listed"
    if state == "results":
        return ""
    return "price_not_found"


def _summarize_results(results: list) -> dict:
    """取得結果の集計。失敗の理由は「実際に取りに行った行」だけ数える（打ち切りで取りに行かなかった行は別に数える）。

    skipped_by_cutoff の行の reason には打ち切りの理由が入る。これを理由別に数えると、取得を試みていない18件が
    price_not_found の20件に混ざる（Run 49141473128 の実例: 試行2件・未試行18件）。
    """
    from collections import Counter
    reasons: Counter = Counter()
    skipped_total = 0
    skipped_by_shop: dict = {}
    attempted_by_shop: dict = {}
    for r in results:
        sid = r.get("shop_id")
        if r.get("skipped_by_cutoff"):
            skipped_total += 1
            skipped_by_shop[sid] = skipped_by_shop.get(sid, 0) + 1
            continue
        if r.get("status") == "SKIP" or r.get("reason") == "not_supported":
            continue
        attempted_by_shop[sid] = attempted_by_shop.get(sid, 0) + 1
        if r.get("status") == "FAILED" and r.get("reason"):
            reasons[r["reason"]] += 1
    return {"reasons": reasons, "skipped_by_cutoff": skipped_total,
            "skipped_by_shop": skipped_by_shop, "attempted_by_shop": attempted_by_shop,
            "attempted": sum(attempted_by_shop.values())}



# 対象買取店（shop_id, 表示名, 買取検索URLテンプレート {kw}=URLエンコード済キーワード）
CAMERA_SHOPS = [
    # マップカメラ 買取検索（新品/新品同様の買取価格が掲載される検索ページ）
    ("src_mapcamera", "マップカメラ",
     "https://www.mapcamera.com/search?keyword={kw}&sell=1"),
    # フジヤカメラ 買取（ネット販売・買取の検索）
    ("src_fujiya", "フジヤカメラ",
     "https://www.fujiya-camera.co.jp/shop/goods/search.aspx?search.x=0&keyword={kw}"),
    # カメラのキタムラ ネット中古の「買取り価格相場」（公式オンライン見積りの検索結果ページ。JS で描画される）。
    # 表示は「買取り最高値」（上限の目安）で、通常の買取価格ではない。取得ログの参考値としてだけ残す
    ("src_kitamura", "カメラのキタムラ",
     "https://www.net-chuko.com/ec/sell/item-list?query={kw}"),
    # 以下は補助（フォーム/JS のため取得困難・失敗理由を記録）
    ("src_sofmap", "ソフマップ", "https://www.sofmap.com/"),
    ("src_janpara", "じゃんぱら", "https://www.janpara.co.jp/sell/"),
    ("src_kaitori_shouten", "買取商店", "https://www.kaitorishouten-co.jp/"),
]

# オンライン見積もり非対応（HTML から新品買取が取れない）店舗 → not_supported
NOT_SUPPORTED = {"src_kaitori_shouten"}

# 店舗別 買取価格抽出パターン（新品/未使用の買取価格を優先的に拾う）
import re as _re_shop  # noqa: E402
_SHOP_PRICE_PATTERNS = {
    # マップカメラ: 「買取価格」「新品」近接の金額
    "src_mapcamera": [
        _re_shop.compile(r"(?:買取|新品|未使用)[^¥￥\d]{0,30}[¥￥]\s?([0-9]{2,3}(?:,[0-9]{3})+)"),
    ],
    "src_fujiya": [
        _re_shop.compile(r"(?:買取|新品|未使用)[^¥￥\d]{0,30}[¥￥]\s?([0-9]{2,3}(?:,[0-9]{3})+)"),
    ],
    "src_kitamura": [
        _re_shop.compile(r"(?:買取|新品|未使用)[^¥￥\d]{0,30}[¥￥]\s?([0-9]{2,3}(?:,[0-9]{3})+)"),
    ],
}


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


# フジヤのキーワード候補は、前回の実行で当たった候補を先に試し、多くても2つまでにする
# （同じドメインの間隔が90秒なので、候補を全部試すと CI が長くなる。Phase 12 レビュー M4）
FUJIYA_MAX_VARIANTS = 2


def _ordered_variants(alias: str, variants: list) -> list:
    prev = ""
    try:
        d = json.loads((ROOT / "exports" / "camera_buyback_status.json").read_text(encoding="utf-8"))
        for r in d.get("detail") or []:
            if r.get("shop_id") == "src_fujiya" and (r.get("product_alias") or r.get("alias")) == alias \
                    and r.get("status") == "OK" and r.get("best_keyword"):
                prev = r["best_keyword"]
    except (OSError, ValueError):
        prev = ""
    ordered = ([prev] if prev in variants else []) + [v for v in variants if v != prev]
    # 大文字・小文字・空白だけが違う候補は同じ検索になる（例: Leica M11 / LEICA M11。CI で同じ件数を確認）ので
    # 1つにする（Phase 13）
    seen, uniq = set(), []
    for v in ordered:
        k = " ".join(str(v).lower().split())
        if k not in seen:
            seen.add(k)
            uniq.append(v)
    return uniq[:FUJIYA_MAX_VARIANTS]


def _reuse_fujiya_page(alias: str, pages: list) -> Optional[tuple]:
    """この実行で取得済みのフジヤの買取検索のページに、この機種の厳密一致の買取価格があれば (検索語, 取得結果, 選定結果)。

    例: 「RICOH GR IV」の検索結果には GR IV HDF・GR IV Monochrome も載る。同じページの同じ候補から、機種の厳密一致
    （_select_camera_buyback。照合の条件は自分の検索のときと同じ）で選べれば、同じ店にもう一度取りに行かない（Phase 13）。
    選べなければ None（自分の検索語で取りに行く）。
    """
    for var, pw in pages:
        sel = _select_camera_buyback(pw.get("selector_candidates", []), alias)
        if sel.get("price"):
            return var, pw, sel
    return None


def _source_id_for_url(url: str) -> str:
    """URL から取得元の id（CAMERA_SHOPS の shop_id）。間隔の設定（sources.yaml）を引くために使う。"""
    from urllib.parse import urlparse
    host = urlparse(url).netloc
    for sid, _name, tmpl in CAMERA_SHOPS:
        if urlparse(tmpl).netloc == host:
            return sid
    return ""


def _fetch_html(url: str, timeout: int = 15) -> tuple[Optional[str], str]:
    """URL を取得して (html, reason) を返す。成功時 reason=''。

    Phase 12: robots.txt で禁止の URL は取得しない（robots_disallowed）。同じドメインの間隔
    （sources.yaml の rate_limit_sec・Crawl-delay・最低60秒）をあける。User-Agent は正直な名前。
    """
    from src.collectors import polite
    if not polite.robots_allowed(url):
        return None, polite.robots_block_reason(url)
    polite.polite_wait(url, _source_id_for_url(url))
    import urllib.error
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": polite.HONEST_UA,
            "Accept-Language": "ja,en;q=0.8",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status in (403, 429):
                return None, "site_blocked"
            if status == 404:
                return None, "product_not_listed"
            if status >= 500:
                return None, "service_unavailable"
            data = resp.read(400_000)
            html = data.decode("utf-8", errors="ignore")
            if any(k in html.lower() for k in ("captcha", "are you a robot", "cloudflare")):
                return None, "site_blocked"
            return html, ""
    except urllib.error.HTTPError as e:
        # urllib は 4xx・5xx で例外を投げる。403 はブロック、429 はアクセス制限として打ち切りに使う（監査 H2）
        if e.code == 404:
            return None, "product_not_listed"
        return None, ("site_blocked" if e.code == 403 else polite.status_reason(e.code))
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__.lower()
        if "timeout" in name:
            return None, "timeout"
        return None, "connection_error"


# 店舗別 検索フォーム/結果セレクタ（Playwright 用）
_PW_SHOP_CONFIG = {
    "src_fujiya": {
        # rendered DOM 解析で発見した「買取金額を調べる」買取専用ページ /shop/purchase/list.aspx を使用。
        # （/shop/goods/search.aspx は販売カタログ＝買取価格でないため不採用）
        "search_url": "https://www.fujiya-camera.co.jp/shop/purchase/list.aspx?keyword={mkw}&search=検索",
        "buyback_landing": "https://www.fujiya-camera.co.jp/shop/kaitori/pc/0c-kaitor/",
        "search_input": "input[name='keyword']",
        "result_wait": "[class*='kaitori'], [class*='price'], [class*='purchase'], table td",
        "strategy": "fujiya_buyback",
    },
    "src_kitamura": {
        # 公式オンライン見積りの検索結果ページ（2026-12-14 に確認。旧 /ec/sell/category/itemList は存在しないページだった）。
        # {mkw} はキタムラ用の検索語（_kitamura_query。ブランド名を外す）。結果（.product-info）か、明示的な表示
        # （検索結果0件・ページ不存在）が出るまで待つ。非公開の API は呼ばない（ページが描画した結果だけを読む）
        "search_url": "https://www.net-chuko.com/ec/sell/item-list?query={mkw}",
        "result_wait": (".product-info, :text(\"条件に該当する商品は見つかりませんでした\"), "
                        ":text(\"指定されたページが見つかりませんでした\")"),
        "strategy": "kitamura_render",
    },
    "src_mapcamera": {
        "search_url": "https://www.mapcamera.com/search?keyword={kw}",
        "search_input": "input[name*='keyword'], input[type='search']",
        "result_wait": "[class*='price'], .item, .goods",
        "strategy": "mapcamera_retry",
    },
}


# Playwright DOM内で価格候補を総当り探索する JS（selector brute force）
_PW_DOM_PROBE_JS = r"""
() => {
  const PRICE_RE = /[¥￥]?\s?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,7})\s*円?/;
  const SELECTORS = ["table td", ".price", ".kaitori", ".estimate",
                     "[class*='price']", "[id*='price']", "[class*='kaitori']",
                     "[class*='assess']", "[class*='satei']", ".goods", ".item"];
  const KW = ["買取", "査定", "査定額", "税込", "円", "¥"];
  const bodyText = (document.body ? (document.body.innerText||"") : "");
  // 該当件数 N件 を抽出（フジヤ等の検索結果件数）
  let hit_count = null;
  const hm = bodyText.match(/該当件数\s*([0-9,]+)\s*件/);
  if (hm) hit_count = parseInt(hm[1].replace(/,/g,''),10);
  else if (/該当件数\s*[―ー\-]\s*件/.test(bodyText)) hit_count = 0;
  const out = {readyState: document.readyState,
               iframe_count: document.querySelectorAll('iframe').length,
               shadow_dom: false, hit_count: hit_count,
               body_text_preview: bodyText.slice(0,500),
               matched_selectors: [], selector_candidates: [], best_price: null};
  // shadow DOM 検出
  try { out.shadow_dom = Array.from(document.querySelectorAll('*')).some(e => e.shadowRoot); } catch(e){}
  // 買取ページへのリンク候補を収集（買取/査定/下取/kaitori/purchase/trade-in）
  const blinks = [];
  try {
    for (const a of document.querySelectorAll('a[href]')) {
      const t = (a.textContent||"").trim();
      const href = a.getAttribute('href')||"";
      const hl = href.toLowerCase();
      if (/買取|査定|下取/.test(t) || /kaitori|purchase|satei|trade|sell|oneprice|one-price/.test(hl)) {
        blinks.push({text: t.slice(0,30), href: href});
      }
    }
  } catch(e){}
  out.buyback_link_candidates = blinks.slice(0,20);
  // 商品個別ページへのリンク候補（ブランド/型番を含むアンカー）を収集。
  // 店舗トップ/検索URLではなく、機種一致した商品詳細URLを買取リンクに使うため。
  const ilinks = [];
  try {
    const BRANDL = /FUJIFILM|RICOH|SONY|CANON|NIKON|LEICA|ソニー|キヤノン|ニコン|ライカ|富士フイルム|リコー|X100|GFX|X-?T5|GR\s?I|GRIII|ILCE|ILME|EOS|α7|α1|Z8|Z9|Q3|M11/i;
    for (const a of document.querySelectorAll('a[href]')) {
      const t = (a.textContent||"").replace(/\s+/g," ").trim();
      const href = a.getAttribute('href')||"";
      if (t.length >= 4 && BRANDL.test(t)) {
        ilinks.push({text: t.slice(0,120), href: href});
      }
    }
  } catch(e){}
  out.item_link_candidates = ilinks.slice(0,40);
  const cands = [];
  for (const sel of SELECTORS) {
    let els;
    try { els = document.querySelectorAll(sel); } catch(e){ continue; }
    let hit = 0;
    for (const el of els) {
      const t = (el.textContent||"").trim();
      const m = t.match(PRICE_RE);
      if (!m) continue;
      const v = parseInt(m[1].replace(/,/g,''),10);
      if (!(v>=10000 && v<=1500000)) continue;
      hit++;
      const nearKw = KW.some(k => t.includes(k));
      // 「買取/査定」の文脈か（要素or祖先テキスト）— 販売価格と区別するため判定。
      // フジヤ買取リストは class に「kitr」(=買取)、ラベルは「基準査定額/買取申し込み」。
      let ctx = t; let item_text = "";
      try {
        // 価格要素から親方向へ辿り、ブランド/型番トークンを含む最初の祖先を商品単位とみなす。
        // （フジヤ買取は商品名 __boxName01 と価格 __boxPrice01 が兄弟のため、共通の親まで上る）
        const BRAND = /FUJIFILM|RICOH|SONY|CANON|NIKON|LEICA|ソニー|キヤノン|ニコン|ライカ|富士フイルム|リコー|X100|GFX|X-?T5|GR\s?I|GR\s?V|GR\s?3|GRIII|A7|A1|FX3|EOS|R5|R6|R3|Z8|Z9|ZF|Q3|M11/i;
        let node = el;
        for (let lvl=0; lvl<7 && node; lvl++){
          node = node.parentElement;
          if (!node) break;
          const ct = (node.textContent||"");
          if (BRAND.test(ct)) { item_text = ct.replace(/\s+/g," ").trim().slice(0,240); break; }
        }
        if (!item_text && el.parentElement) {
          item_text = (el.parentElement.textContent||"").replace(/\s+/g," ").trim().slice(0,200);
        }
        ctx += " " + item_text;
      } catch(e){}
      const nearBuyback = /買取|査定|基準査定額|買取申し込み/.test(ctx)
                        || /kitr|kaitori|satei/i.test(el.className||"");
      // 下取（トレードイン）価格の検出。フジヤ等は「下取15%UP」等の販促で
      // 現金買取より高い下取価格を併記するため、現金買取価格と分離する。
      // 直近の文脈（要素+直親）のみで判定し、7階層上の祖先まで巻き込まない（過剰除外防止）。
      let localCtx = t;
      try { if (el.parentElement) localCtx += " " + (el.parentElement.textContent||"").slice(0,150); } catch(e){}
      const isTradein = /下取|トレードイン|trade-?in|[0-9]+\s?%\s?(?:UP|アップ|増)/i.test(localCtx);
      cands.push({selector: sel, text: t.slice(0,60), price: v, near_kw: nearKw, near_buyback: nearBuyback, is_tradein: isTradein, item_text: item_text});
    }
    if (hit>0) out.matched_selectors.push({selector: sel, hits: hit});
  }
  // 買取/査定 文脈かつ「下取(トレードイン)でない」候補のみを現金買取価格として採用。
  // （販売価格カタログ・下取UP価格は採用しない）
  const buybackCands = cands.filter(c => c.near_buyback && !c.is_tradein);
  out.tradein_excluded = cands.filter(c => c.near_buyback && c.is_tradein).length;
  buybackCands.sort((a,b)=> b.price - a.price);
  cands.sort((a,b)=> (b.near_kw - a.near_kw) || (b.price - a.price));
  out.selector_candidates = cands.slice(0,15);
  out.has_buyback_context = buybackCands.length > 0;
  // best_price は「買取文脈」がある場合のみ設定（販売価格の誤抽出を防ぐ）
  out.best_price = buybackCands.length ? buybackCands[0].price : null;
  out.sales_price_sample = cands.length ? cands[0].price : null;  // 参考（販売価格の可能性）
  return out;
}
"""


def _fetch_with_playwright(url: str, shop_id: str, alias: str, dbg_dir, shot_dir=None,
                           timeout_ms: int = 25000) -> dict:
    """Playwright(chromium headless) で URL をレンダリングし、DOM診断＋価格抽出を行う。

    戻り値 dict: html, screenshot_saved, rendered_html_size, selector_waited,
      reason, strategy, extracted_price, body_text_preview, matched_selectors,
      selector_candidates, iframe_count, shadow_dom_detected, dom_ready_state
    Playwright 未導入時は reason='playwright_not_installed'。
    """
    out = {"html": None, "screenshot_saved": False, "rendered_html_size": 0,
           "selector_waited": False, "reason": "", "strategy": "",
           "extracted_price": None, "body_text_preview": "", "matched_selectors": [],
           "selector_candidates": [], "iframe_count": 0,
           "shadow_dom_detected": False, "dom_ready_state": "", "hit_count": None,
           "has_buyback_context": False, "sales_price_sample": None,
           "buyback_link_candidates": [], "buyback_page_url": None}
    # Phase 12: robots.txt で禁止の URL は開かない（最初に判定する）。同じドメインの間隔をあける。ブラウザを名乗らない
    from src.collectors import polite
    if not polite.robots_allowed(url):
        out["reason"] = polite.robots_block_reason(url)
        return out
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        out["reason"] = "playwright_not_installed"
        return out

    cfg = _PW_SHOP_CONFIG.get(shop_id, {})
    out["strategy"] = cfg.get("strategy", "generic")
    polite.polite_wait(url, shop_id)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            ctx = browser.new_context(
                user_agent=polite.HONEST_UA, locale="ja-JP",
                extra_http_headers={"Accept-Language": "ja,en-US;q=0.9,en;q=0.8"},
            )
            page = ctx.new_page()
            _resp = None
            try:
                # 1回だけ開く（Phase 13）。以前は networkidle で開き、静まらないと（広告・計測のタグの通信が続く。
                # 2026-10 にフジヤで確認: ページは取れているのに25秒でタイムアウト）同じ URL をもう一度開いていた。
                # 静まるのは、通信を増やさない範囲で少しだけ待つ
                _resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:  # noqa: BLE001 - 静まらなくても、開けたページはそのまま読む
                    pass
            except Exception:
                # 開けなかったときだけ、同じ URL をもう一度開く。同じドメインの間隔をあける（Phase 12 監査 L5）
                polite.polite_wait(url, shop_id)
                try:
                    _resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as e2:
                    out["reason"] = "timeout" if "imeout" in type(e2).__name__ else "nav_error"
                    browser.close()
                    return out
            # ブロック（403・429・Access Denied など）は、価格が無いのではなく拒否として記録する（打ち切りに使う。
            # Phase 12 レビュー H1）
            _status = getattr(_resp, "status", None) if _resp is not None else None
            if _status in (401, 403, 429):
                out["reason"] = "site_blocked" if _status in (401, 403) else "rate_limited_429"
                browser.close()
                return out
            out["http_status"] = _status
            if _status == 404 and cfg.get("strategy") == "kitamura_render":
                # この検索が HTTP 404。価格の読み取りの失敗ではないが、これだけでは共通の検索ルートの不存在とも言えない
                # （main が別の検索で確かめる）。この1件の「ページ不存在」として記録する
                out["reason"] = "page_not_found"
                browser.close()
                return out
            try:
                _head = (page.title() or "").lower() + " " + (page.inner_text("body") or "")[:400].lower()
            except Exception:  # noqa: BLE001
                _head = ""
            if any(k in _head for k in ("access denied", "just a moment", "captcha", "are you a robot",
                                        "ロボットではありません")):
                out["reason"] = "site_blocked"
                browser.close()
                return out
            rw = cfg.get("result_wait")
            if rw:
                try:
                    page.wait_for_selector(rw, timeout=8000)
                    out["selector_waited"] = True
                except Exception:
                    out["selector_waited"] = False
            html = page.content()
            out["html"] = html
            out["rendered_html_size"] = len(html)
            # DOM 診断 + selector brute force（page.evaluate）
            try:
                probe = page.evaluate(_PW_DOM_PROBE_JS)
                out["dom_ready_state"] = probe.get("readyState", "")
                out["iframe_count"] = probe.get("iframe_count", 0)
                out["shadow_dom_detected"] = bool(probe.get("shadow_dom", False))
                out["body_text_preview"] = probe.get("body_text_preview", "")
                out["matched_selectors"] = probe.get("matched_selectors", [])
                out["selector_candidates"] = probe.get("selector_candidates", [])
                out["hit_count"] = probe.get("hit_count")
                out["has_buyback_context"] = bool(probe.get("has_buyback_context", False))
                out["sales_price_sample"] = probe.get("sales_price_sample")
                out["buyback_link_candidates"] = probe.get("buyback_link_candidates", [])
                out["item_link_candidates"] = probe.get("item_link_candidates", [])
                out["tradein_excluded"] = probe.get("tradein_excluded", 0)
                _bp = probe.get("best_price")
                # 「買取文脈」のある価格のみ採用（販売価格は buyback として保存しない）
                if isinstance(_bp, (int, float)) and 10000 <= _bp <= 1500000:
                    out["extracted_price"] = int(_bp)
            except Exception:
                pass
            if cfg.get("strategy") == "kitamura_render":
                # 描画済みの結果の一覧と画面の状態を読む。画面にページ不存在の案内が出ていれば（HTTP は 200 のまま。SPA）、
                # 共通の検索ルートの不存在として記録する（価格の解析失敗と区別する）
                try:
                    _kit = page.evaluate(_KITAMURA_PROBE_JS)
                    out["kitamura"] = _kit
                    out["final_url"] = _kit.get("url") or page.url
                    if _kit.get("state") == "page_not_found":
                        out["reason"] = "page_not_found"
                except Exception:  # noqa: BLE001
                    out["kitamura"] = {"state": "unknown", "items": []}
            # debug: rendered HTML 保存 + スクリーンショット保存（別ディレクトリ）
            try:
                if dbg_dir is not None:
                    dbg_dir.mkdir(parents=True, exist_ok=True)
                    (dbg_dir / f"{shop_id}_{alias}.pw.html").write_text(html[:300_000], encoding="utf-8")
                _sd = shot_dir or dbg_dir
                if _sd is not None:
                    _sd.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(_sd / f"{shop_id}_{alias}.png"), full_page=False)
                    out["screenshot_saved"] = True
            except Exception:
                pass
            browser.close()
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"playwright_error_{type(e).__name__}"
    return out


def _parse_buyback_price(html: str, alias: str, shop_id: str = "") -> Optional[int]:
    """HTML から新品/未使用買取価格を抽出する（店舗別パターン優先）。

    店舗別パターン（_SHOP_PRICE_PATTERNS）→ 汎用パターンの順に試行。
    妥当範囲（¥10,000〜¥1,500,000）に収まる最初の金額を返す。
    取得できない場合は None（price_not_found として記録、manual_today にフォールバック）。
    """
    def _valid(v: int) -> bool:
        return 10_000 <= v <= 1_500_000

    # 1) 店舗別パターン
    for pat in _SHOP_PRICE_PATTERNS.get(shop_id, []):
        m = pat.search(html)
        if m:
            try:
                v = int(m.group(1).replace(",", ""))
                if _valid(v):
                    return v
            except (ValueError, IndexError):
                pass
    # 2) 汎用パターン（新品/未使用/未開封 近接の金額）
    for m in re.finditer(r"(新品|未使用|未開封)[^¥￥\d]{0,20}[¥￥]?\s?([0-9]{2,3}(?:,[0-9]{3})+)\s*円?", html):
        try:
            v = int(m.group(2).replace(",", ""))
            if _valid(v):
                return v
        except ValueError:
            continue
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="カメラ新品/未使用買取価格コレクター")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--no-scrape", action="store_true", help="取得せず status のみ出力")
    parser.add_argument("--priority-only", action="store_true",
                        help="優先3店舗（マップ/フジヤ/キタムラ）のみ取得")
    parser.add_argument("--debug-html", action="store_true",
                        help="取得HTMLを exports/debug_camera/ に保存（全店舗）")
    parser.add_argument("--playwright", action="store_true",
                        help="requests 失敗時に Playwright(chromium) でレンダリング取得")
    args = parser.parse_args()
    setup_logging(args.verbose)

    now = datetime.now(tz=JST)
    logger.info("update_camera_buyback 開始: %s", now.strftime("%Y-%m-%d %H:%M JST"))

    try:
        from src.db.database import Database
        from src.db.repository import Repository
        from src.models.buyback_price import BuybackPriceModel
        repo = Repository(Database())
    except Exception as e:  # noqa: BLE001
        logger.error("DB初期化失敗: %s", e)
        repo = None

    import urllib.parse as _up
    results = []  # list of dict（診断フィールド付き）
    saved = 0
    _dbg = ROOT / "exports" / "debug_camera"
    _shot = ROOT / "exports" / "debug_camera_screenshots"

    def _diag(alias, shop_id, status, price, reason, **kw):
        d = {"product_alias": alias, "shop_id": shop_id, "status": status,
             "brand": CAMERA_MODELS.get(alias, {}).get("brand", ""),
             "price": price, "reason": reason,
             "html_saved": False, "html_size": 0, "cloudflare_detected": False,
             "js_required": False, "selector_found": False, "extracted_price": None,
             # Playwright 診断
             "playwright_attempted": False, "playwright_success": False,
             "screenshot_saved": False, "rendered_html_size": 0,
             "selector_waited": False, "extraction_strategy": "requests",
             # DOM 診断（Playwright）
             "body_text_preview": "", "matched_selectors": [], "selector_candidates": [],
             "iframe_count": 0, "shadow_dom_detected": False, "dom_ready_state": "",
             "hit_count": None, "keyword_hit_counts": {}, "best_keyword": None,
             "has_buyback_context": False, "sales_price_sample": None,
             "buyback_link_candidates": [], "buyback_page_url": None,
             "buyback_page_html_size": 0, "buyback_page_text_preview": "",
             "buyback_price_candidates": [], "buyback_extracted_price": None,
             "confidence": None, "matched_item": "",
             "all_price_candidates": [], "rejected_candidates": [], "used_for_save": False,
             # 参考値（キタムラの「買取り最高値」など）。通常の買取価格ではなく、保存・利益計算・ランキング・通知に使わない
             "reference_price": None, "route_check": None}
        d.update(kw)
        return d

    # 取得元ごとの打ち切り（ブロックは即、一時的な失敗・形の不一致は2回続いたら。この実行の中だけ。Phase 12）
    from src.collectors import polite
    from src.collectors.polite import ShopCutoff
    cutoff = ShopCutoff()
    _kita_route: dict = {}   # キタムラの共通の検索ルートの確認（実行の中で1回だけ。page_not_found が出たときに対照の検索で確かめる）
    _fujiya_pages: list = []   # この実行で取得したフジヤの買取検索のページ（検索語, 取得結果）。使い回す（Phase 13）
    for alias in CAMERA_ALIASES:
        kw = CAMERA_KEYWORDS.get(alias, alias)
        kw_enc = _up.quote(kw)
        mkw_enc = _up.quote(CAMERA_MODEL_KW.get(alias, kw))
        kita_mkw_enc = _up.quote(_kitamura_query(alias))      # キタムラは商品名がカタカナのブランド名なので、検索語から外す
        for shop_id, shop_name, url_tmpl in CAMERA_SHOPS:
            if args.priority_only and shop_id not in PRIORITY_SHOPS:
                continue
            if args.no_scrape:
                results.append(_diag(alias, shop_id, "SKIP", 0, "scrape_skipped"))
                continue
            if shop_id in NOT_SUPPORTED:
                results.append(_diag(alias, shop_id, "FAILED", 0, "not_supported"))
                continue
            url = url_tmpl.format(kw=kw_enc) if "{kw}" in url_tmpl else url_tmpl
            if cutoff.is_cut(shop_id):
                results.append(_diag(alias, shop_id, "FAILED", 0, cutoff.skip(shop_id, alias),
                                     skipped_by_cutoff=True))
                continue

            # 1) requests 取得。Playwright で取る店は、requests の金額を使わない（照合を通らない）ので取りに行かない
            #    （同じ店へのリクエストを増やさない。Phase 12）
            if args.playwright and shop_id in _PW_SHOP_CONFIG:
                html, reason = None, ""
            else:
                html, reason = _fetch_html(url)
            _saved = False
            _size = len(html) if html else 0
            if html and (args.debug_html or shop_id in PRIORITY_SHOPS):
                try:
                    _dbg.mkdir(parents=True, exist_ok=True)
                    (_dbg / f"{shop_id}_{alias}.html").write_text(html[:200_000], encoding="utf-8")
                    _saved = True
                except Exception:
                    pass
            # requests で拾った金額は「ページで最初に見つかった金額」で、機種の照合・現金買取の段の判定・
            # 限定版の除外を通っていない。採用せず参考として記録だけ残し、照合を通る経路（Playwright の
            # 候補 → _select_camera_buyback）でのみ価格を決める
            _requests_raw_price = _parse_buyback_price(html, alias, shop_id) if html else None
            price = None
            _strategy = "requests"
            _pw = {}

            _kw_hit_counts = {}
            _best_keyword = None
            _confidence = "medium"   # auto_scraped の confidence（strict一致でhigh）
            _matched_item = ""
            _condition = None        # 採用した価格の状態（_select_camera_buyback が決める）
            _sel = {}                # _select_camera_buyback の追跡結果（all/rejected）
            # 2) requests で価格が取れない/失敗 → Playwright fallback（--playwright 時）
            if (not price) and args.playwright and shop_id in _PW_SHOP_CONFIG:
                _cfg = _PW_SHOP_CONFIG[shop_id]
                # フジヤ：複数キーワードを試し、機種厳密一致の買取価格が取れるものを採用
                if shop_id == "src_fujiya" and alias in FUJIYA_KEYWORD_VARIANTS:
                    _best = None
                    _reused = _reuse_fujiya_page(alias, _fujiya_pages)
                    if _reused:
                        _rv, _rpw, _rsel = _reused
                        _best = ((1, _rpw.get("hit_count") or 0), _rv, {**_rpw, "reused_page": True}, _rsel)
                        _kw_hit_counts[_rv] = _rpw.get("hit_count")
                    for _var in ([] if _reused else _ordered_variants(alias, FUJIYA_KEYWORD_VARIANTS[alias])):
                        # 買取専用ページ /shop/purchase/list.aspx（search=検索 必須）
                        _vurl = ("https://www.fujiya-camera.co.jp/shop/purchase/list.aspx"
                                 f"?keyword={_up.quote(_var)}&search=検索")
                        _try = _fetch_with_playwright(_vurl, shop_id, alias, _dbg, shot_dir=_shot)
                        # ブロック・robots の禁止なら残りの候補も取りに行かない（Phase 12 レビュー H1・監査 L5）
                        if _try.get("reason") in ("site_blocked", "rate_limited_429", "robots_disallowed",
                                                  "robots_unreachable"):
                            _best = (( -1, 0), _var, _try, {})
                            break
                        _try["buyback_page_url"] = _vurl
                        if _try.get("html"):
                            _fujiya_pages.append((_var, _try))
                        _hc = _try.get("hit_count")
                        _kw_hit_counts[_var] = _hc
                        # 機種厳密一致の買取価格を選定（Task 1/2）
                        _selr = _select_camera_buyback(_try.get("selector_candidates", []), alias)
                        _sp = _selr.get("price")
                        # 厳密一致価格が取れた or ヒット数最大 の候補を保持
                        _score = (1 if _sp else 0, _hc or 0)
                        if _best is None or _score > _best[0]:
                            _best = (_score, _var, _try, _selr)
                        if _sp:
                            break  # 厳密一致の買取価格取得で確定
                    if _best is not None:
                        _best_keyword = _best[1]; _pw = _best[2]; _sel = _best[3]
                        if _sel.get("price"):
                            price = _sel["price"]; _confidence = _sel.get("confidence") or "high"
                            _matched_item = _sel.get("matched_item", "")
                            _condition = _sel.get("condition")
                            html = _pw.get("html") or html
                            _size = _pw.get("rendered_html_size", _size)
                            _strategy = _pw.get("strategy", "playwright")
                else:
                    _pw_url = _cfg.get("search_url", url).format(
                        kw=kw_enc, mkw=kita_mkw_enc if shop_id == "src_kitamura" else mkw_enc)
                    _pw = _fetch_with_playwright(_pw_url, shop_id, alias, _dbg, shot_dir=_shot)
                    if _pw.get("html") and shop_id != "src_kitamura":   # キタムラは参考値のみ（下の専用の分岐）。価格を採用しない
                        _sel = _select_camera_buyback(_pw.get("selector_candidates", []), alias)
                        if _sel.get("price"):
                            price = _sel["price"]; _confidence = _sel.get("confidence") or "high"
                            _matched_item = _sel.get("matched_item", "")
                            _condition = _sel.get("condition")
                            html = _pw["html"]
                            _size = _pw.get("rendered_html_size", len(html))
                            _strategy = _pw.get("strategy", "playwright")

            _low = (html or "").lower()
            _cf = any(k in _low for k in ("just a moment", "challenge-platform",
                                          "cf-browser-verification", "captcha", "ロボットではありません",
                                          "<title>access denied</title>"))
            _js = (("__next_data__" in _low) or ("window.__nuxt__" in _low)
                   or (0 < _size < 3000 and "<script" in _low))
            _pw_attempted = bool(_pw)
            _pw_success = bool(_pw.get("html")) if _pw else False
            _pw_kw = dict(requests_raw_price=_requests_raw_price,  # 参考のみ（採用しない）
                          route_check=_pw.get("route_check") if _pw else None,
                          playwright_attempted=_pw_attempted,
                          playwright_success=_pw_success,
                          screenshot_saved=_pw.get("screenshot_saved", False) if _pw else False,
                          rendered_html_size=_pw.get("rendered_html_size", 0) if _pw else 0,
                          selector_waited=_pw.get("selector_waited", False) if _pw else False,
                          extraction_strategy=_strategy,
                          body_text_preview=_pw.get("body_text_preview", "") if _pw else "",
                          matched_selectors=_pw.get("matched_selectors", []) if _pw else [],
                          selector_candidates=_pw.get("selector_candidates", []) if _pw else [],
                          iframe_count=_pw.get("iframe_count", 0) if _pw else 0,
                          shadow_dom_detected=_pw.get("shadow_dom_detected", False) if _pw else False,
                          dom_ready_state=_pw.get("dom_ready_state", "") if _pw else "",
                          hit_count=_pw.get("hit_count") if _pw else None,
                          keyword_hit_counts=_kw_hit_counts,
                          best_keyword=_best_keyword,
                          # この実行で取得済みの別の検索語のページから選んだか（Phase 13。証拠をたどれるように）
                          reused_page=bool(_pw.get("reused_page")) if _pw else False,
                          has_buyback_context=_pw.get("has_buyback_context", False) if _pw else False,
                          sales_price_sample=_pw.get("sales_price_sample") if _pw else None,
                          buyback_link_candidates=_pw.get("buyback_link_candidates", []) if _pw else [],
                          buyback_page_url=_pw.get("buyback_page_url") if _pw else None,
                          buyback_page_html_size=_pw.get("rendered_html_size", 0) if _pw else 0,
                          buyback_page_text_preview=_pw.get("body_text_preview", "") if _pw else "",
                          buyback_price_candidates=[c for c in (_pw.get("selector_candidates", []) if _pw else [])
                                                    if c.get("near_buyback")],
                          buyback_extracted_price=_pw.get("extracted_price") if _pw else None,
                          confidence=_confidence, matched_item=_matched_item,
                          all_price_candidates=_sel.get("all_price_candidates", []),
                          rejected_candidates=_sel.get("rejected_candidates", []),
                          used_for_save=bool(_sel.get("used_for_save", False)))

            if shop_id == "src_kitamura" and _pw and _pw.get("reason") == "page_not_found":
                # この検索1件のページ不存在。これだけでは共通の検索ルートの不存在とは言えないので、まず1件の
                # 「ページ不存在」として記録する（数えない・後続を止めない）。ルート自体の存在を、実行の中で1回だけ
                # 別の検索（対照）で確かめる。対照でもページ不存在のときだけ search_route_not_found にして打ち切る。
                # 確かめられない（遮断・失敗）ときは、店全体を止める根拠にしない
                if "verdict" not in _kita_route:
                    _ctl = _fetch_with_playwright(
                        _PW_SHOP_CONFIG["src_kitamura"]["search_url"].format(
                            mkw=_up.quote(KITAMURA_ROUTE_CONTROL_QUERY)),
                        shop_id, "route_control", _dbg, shot_dir=_shot)
                    _kita_route["verdict"] = _kitamura_route_verdict(_ctl)
                    _kita_route["control_reason"] = _ctl.get("reason") or ""
                    _kita_route["checked_at"] = now.isoformat(timespec="seconds")
                if _kita_route["verdict"] == "missing":
                    _pw["reason"] = "search_route_not_found"
                elif _kita_route.get("control_reason") in polite.CUTOFF_IMMEDIATE and "cutoff_reason" not in _kita_route:
                    # 対照の検索が遮断・429・robots の停止だった → 既存どおり、その理由で後続を打ち切る。ルートの判定（verdict）は
                    # unknown のまま。この行は最初の検索の事実どおり page_not_found で残し、打ち切りの理由は route_check と shop_cutoffs に残す
                    _kita_route["cutoff_reason"] = _kita_route["control_reason"]
                    cutoff.record(shop_id, False, _kita_route["control_reason"])
                _pw["route_check"] = dict(_kita_route)
                _pw_kw["route_check"] = dict(_kita_route)

            if shop_id == "src_kitamura" and _pw and _pw.get("html") and not _pw.get("reason"):
                # キタムラは「買取り最高値」（上限の目安）しか出ない。参考値として取得ログに残すだけで、価格として採用・保存しない
                # （DB・利益計算・ランキング・通知に渡さない）。遮断・429・robots・共通の検索ルートの不存在は _pw["reason"] に入り、
                # 下の共通の分岐が従来どおり扱う
                _kit = _pw.get("kitamura") or {}
                _kr = _kitamura_state_reason(_kit)
                _kw = dict(_pw_kw)
                _kcls = {}
                if not _kr:
                    _kcls = _kitamura_classify(_kit.get("items"), alias)
                    _krows = _kitamura_parse_items(_kit.get("items"))
                    _matched_names = {m["name"] for m in _kcls.get("matched", [])}
                    _kw["all_price_candidates"] = [{"price": r["amount"], "item": r["name"][:70], "near_buyback": True}
                                                   for r in _krows]
                    # 別の版は model_mismatch。機種が一致しても金額が競合して採れない行は ambiguous_rows
                    _kw["rejected_candidates"] = [
                        {"price": r["amount"], "item": r["name"][:70], "near_buyback": True,
                         "rejection_reason": "model_mismatch" if r["name"] not in _matched_names else "ambiguous_rows"}
                        for r in _krows
                        if r["name"] not in _matched_names or _kcls["kind"] == "ambiguous"]
                    if _kcls["kind"] == "reference":
                        _kw["matched_item"] = _kcls["item"][:140]
                        _kw["reference_price"] = {
                            "amount": _kcls["amount"], "price_kind": KITAMURA_PRICE_KIND,
                            "source_url": _pw.get("final_url") or url,
                            "observed_at": now.isoformat(timespec="seconds"),
                            "item": _kcls["item"], "matched_items": [m["name"] for m in _kcls["matched"]],
                            "condition": None, "note": KITAMURA_PRICE_NOTE}
                        results.append(_diag(alias, shop_id, "REFERENCE", 0, "", html_saved=_saved, html_size=_size,
                                             cloudflare_detected=_cf, js_required=_js, selector_found=True,
                                             extracted_price=None, **_kw))
                        cutoff.record(shop_id, True)
                        continue
                    _kr = {"not_listed": "product_not_listed", "ambiguous": "ambiguous_rows"}.get(
                        _kcls["kind"], "price_not_found")
                results.append(_diag(alias, shop_id, "FAILED", 0, _kr, html_saved=_saved, html_size=_size,
                                     cloudflare_detected=_cf, js_required=_js, selector_found=False,
                                     extracted_price=None, **_kw))
                cutoff.record(shop_id, False, _kr)
                continue

            if not price or price <= 0:
                # 失敗理由の決定（requests 失敗理由 / Playwright 理由 / 抽出不可）
                if _pw and _pw.get("reason"):
                    _r = _pw["reason"]
                elif _pw and _pw.get("sales_price_sample") and not _pw.get("has_buyback_context"):
                    # 検索結果に価格はあるが「買取」文脈でない＝販売価格カタログ
                    _r = "sales_catalog_no_buyback"
                elif _pw_success_other_models(_pw, _sel):
                    # Playwright で買取ページを取れていて、買取の候補が全部別の機種・版（model_mismatch）。
                    # Playwright で取る店は requests を使わず html が None なので、html の判定より先に見る。
                    # 別の版しか載っていない＝その機種は掲載なし（読み取りの失敗ではない）。打ち切りの数に入れない
                    _r = "product_not_listed"
                elif html is None:
                    _r = reason or "price_not_found"
                elif _cf:
                    _r = "site_blocked"
                elif 0 < _size < 3000:
                    _r = "js_required" if _js else "empty_html"
                else:
                    _r = "price_not_found"
                results.append(_diag(alias, shop_id, "FAILED", 0, _r,
                                     html_saved=_saved, html_size=_size,
                                     cloudflare_detected=_cf, js_required=_js,
                                     selector_found=False, extracted_price=None, **_pw_kw))
                cutoff.record(shop_id, False, _r)
                continue

            # 取得成功 → auto_scraped で保存（manual_today より優先される）。状態は価格の直前の表示から決める
            cutoff.record(shop_id, True)
            results.append(_diag(alias, shop_id, "OK", price, "",
                                 html_saved=_saved, html_size=_size,
                                 cloudflare_detected=_cf, js_required=_js,
                                 selector_found=True, extracted_price=price, **_pw_kw))
            if repo is not None:
                try:
                    pid = "prod_" + alias if not alias.startswith("prod_") else alias
                    # 商品個別ページURLを優先。見つからなければ買取ページURL→検索URLにフォールバック。
                    # link_verified は「商品個別URLを特定できた」場合のみ True にする。
                    _item_links = _pw.get("item_link_candidates", []) if _pw else []
                    _detail_url, _url_verified = _pick_item_url(alias, _item_links, url)
                    _save_url = _detail_url or (_pw.get("buyback_page_url") if _pw else None) or url
                    bp = BuybackPriceModel(
                        id=f"camera_auto_{alias}_{shop_id}",  # 決定論的ID（再実行で同一行を更新）
                        product_id=pid, shop_id=shop_id, shop_name=shop_name,
                        buyback_price=price, condition=_condition or _condition_for_price(_matched_item or "", price),
                        buyback_url=_save_url,
                        observed_at=now, data_source="auto_scraped",
                        link_verified=_url_verified, confidence=_confidence,
                        notes=(_matched_item or "")[:120],  # matched_item を notes に保存（LP表示用）
                    )
                    repo.insert_buyback_price(bp)
                    saved += 1
                except Exception as e:  # noqa: BLE001
                    logger.debug("保存失敗 %s/%s: %s", alias, shop_id, e)

    ok = sum(1 for r in results if r["status"] == "OK")
    failed = sum(1 for r in results if r["status"] == "FAILED")
    skip = sum(1 for r in results if r["status"] == "SKIP")
    total = len(results)
    summ = _summarize_results(results)
    reasons = summ["reasons"]          # 実際に取りに行った行だけ（打ち切りで未試行の行は skipped_by_cutoff で別に数える）
    reference = sum(1 for r in results if r["status"] == "REFERENCE")

    # 店舗別の診断サマリ（原因分類）
    shop_diag = {}
    for r in results:
        sid = r["shop_id"]
        d = shop_diag.setdefault(sid, {"jobs": 0, "ok": 0, "attempted": 0, "skipped_by_cutoff": 0, "html_saved": 0,
                                       "cloudflare": 0, "js_required": 0,
                                       "playwright_attempted": 0, "playwright_success": 0,
                                       "screenshot_saved": 0, "top_reason": {}})
        d["jobs"] += 1
        if r["status"] == "OK":
            d["ok"] += 1
        if r.get("html_saved"):
            d["html_saved"] += 1
        if r.get("cloudflare_detected"):
            d["cloudflare"] += 1
        if r.get("js_required"):
            d["js_required"] += 1
        if r.get("playwright_attempted"):
            d["playwright_attempted"] += 1
        if r.get("playwright_success"):
            d["playwright_success"] += 1
        if r.get("screenshot_saved"):
            d["screenshot_saved"] += 1
        if r.get("skipped_by_cutoff"):
            d["skipped_by_cutoff"] += 1        # 打ち切りで取りに行っていない（理由別の集計に入れない）
        elif r["status"] != "SKIP" and r.get("reason") != "not_supported":
            d["attempted"] += 1
            if r["status"] == "REFERENCE":
                d["reference"] = d.get("reference", 0) + 1
            if r["status"] == "FAILED" and r["reason"]:
                d["top_reason"][r["reason"]] = d["top_reason"].get(r["reason"], 0) + 1
    for sid, d in shop_diag.items():
        d["diagnosis"] = (max(d["top_reason"], key=d["top_reason"].get) if d["top_reason"]
                          else ("ok" if d["ok"] else ("reference" if d.get("reference") else "unknown")))

    status = {
        "generated_at": now.isoformat(timespec="seconds"),
        "summary": {"total": total, "ok": ok, "failed": failed, "skip": skip,
                    "success_rate_pct": round(100.0 * ok / total, 1) if total else 0.0,
                    "saved_to_db": saved,
                    # failed には打ち切りで取りに行っていない行も含む（従来どおり）。実際に試した件数は attempted
                    "attempted": summ["attempted"], "skipped_by_cutoff": summ["skipped_by_cutoff"],
                    "reference": reference},
        "failure_reasons": [{"reason": k, "count": v} for k, v in reasons.most_common()],
        # この実行で打ち切った取得元（理由・何回目の失敗か・取りに行かなかった機種）。Phase 12
        "shop_cutoffs": cutoff.cut,
        "shop_diagnostics": shop_diag,
        "detail": results,
        "fallback_note": ("HTMLから新品買取を確定できない店舗は manual_buyback_prices.csv の "
                          "manual_today（手動確認）を使用。auto_scraped 取得時はそちらを優先。"
                          "14日超は利益判定から除外。"),
        "analysis_2026_06": ("マップカメラ=サンドボックスからtimeout（到達不可）/ "
                             "キタムラ net-chuko=JSシェル(~2KB,JS必須) / "
                             "フジヤ=検索フォームページ（価格はASP.NETポストバック/JSでレンダリング、静的HTMLに価格なし）。"
                             "→ 静的HTTPでは取得不可。Playwright(JSレンダリング)が必要。"),
    }
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")

    logger.info("camera_buyback_status 保存: OK=%d / FAILED=%d / SKIP=%d (saved_to_db=%d)",
                ok, failed, skip, saved)
    if ok == 0:
        logger.warning("WARNING: カメラ買取の自動取得は0件。manual_today（手動確認）で表示します。"
                       "（理由: %s）", dict(reasons))
    return 0


if __name__ == "__main__":
    sys.exit(main())
