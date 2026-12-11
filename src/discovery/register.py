"""発見の候補を正本に登録する（Phase 28）。

承認（APPROVED）と登録（REGISTERED）を分ける。ここは人が CLI で明示したときだけ呼ばれる（CI からは呼ばない）。

- 商品: 承認済みの Apple 公式の候補だけを config/products.yaml に1件ずつ足す（TCG は既存の正本に入れない）
- イベント: 承認済みの告知の候補を、運営者が公式ページで確かめた日程で data/tcg_verified_lotteries.csv に1行足す
  （日程は推測しない。運営者が渡した値だけ）
- 既定は見込み（dry-run。何も書かない）。書くのは confirm のときだけ。書き込みは一時ファイルから置き換える（途中で
  失敗しても正本を壊さない）。commit・push はしない（人が差分を見てコミットする。戻すときはその差分を戻す）
"""
from __future__ import annotations

import csv
import difflib
import io
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import store as st

PRODUCT_TARGET = "config/products.yaml"
EVENT_TARGET = "data/tcg_verified_lotteries.csv"
APPLE_SOURCE = "apple_jp_official"
APPLE_URL_PREFIX = "https://www.apple.com/jp/shop/buy-iphone/"
PART_NUMBER = re.compile(r"^[A-Z0-9]{4,5}J/A$")      # 日本向けの部品番号（公式の商品データの partNumber の形）
SECTION_HEADER = ("  # =========================================\n"
                  "  # iPhone（発見の候補から人が承認して登録。Phase 28）\n"
                  "  # =========================================\n")
# 正本の項目の並び（既存の項目が先・発見の証拠が後）
FIELD_ORDER = ("id", "genre", "name", "brand", "model_number", "retail_price", "keywords", "capacity", "part_numbers",
               "colors", "official_url", "price_observed_on")
# 候補の ID は正本に書かない（台帳の registered_id で結び付ける。deploy-check #862 は候補の ID が正本にあれば
# 「自動で正本に入った」とみなす）
# 商品の登録に要る承認の証拠（公式ページで確かめたこと）
PRODUCT_EVIDENCE = ("official_url", "part_numbers", "capacity", "official_price")
# 手で確認した抽選の CSV に入れられる種類（先着・再販は CSV の種類に無いので登録しない）
EVENT_KINDS = {"LOTTERY": "LOTTERY", "PREORDER": "PREORDER"}
VERIFIED_BY = "operator（register-event-candidate。公式ページを人が確認）"
# 人が手で追加できる告知: PCO の個別告知だけ（add-event-candidate）。ID は日付 8 桁（同じ日に複数あれば _2 など）
PCO_SOURCE = "POKEMON_CENTER_ONLINE"
PCO_NEWS_URL = re.compile(r"^https://www\.pokemoncenter-online\.com/news/\?id=\d{8}(?:_\d{1,2})?$")
# 登録案で担当者が渡せる CSV の列（--spec のファイル）。渡さない列は空のまま（公式で確かめられない値を推測で入れない）
SPEC_REQUIRED = ("product", "start", "end")
SPEC_TIME_COLUMNS = ("winner_announcement_at", "purchase_start", "purchase_end")
SPEC_BOOL_COLUMNS = ("membership_required", "app_required", "identity_verification_required",
                     "purchase_history_required")
SPEC_TEXT_COLUMNS = ("shipping_period", "retail_price", "eligibility", "payment_method_requirement", "entry_url",
                     "retailer_name")
SPEC_KEYS = frozenset(SPEC_REQUIRED + SPEC_TIME_COLUMNS + SPEC_BOOL_COLUMNS + SPEC_TEXT_COLUMNS)
_TZ = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?\+09:00$")


# 手元の承認で変わる項目（これ以外は対象の候補でも main と同じことを要求する。価格・部品番号が main で変わっていれば
# 承認し直す）
DECISION_FIELDS = ("status", "review", "decisions", "reviewed_at", "updated_at", "approved_product_id",
                   "registered_at", "registered_to", "registered_id", "registered_ids")


def ledgers_match_except(main: dict, local: dict, candidate_id: str) -> bool:
    """手元の台帳が main の台帳と、指定の候補の判断の項目を除いて同じか（承認だけを手元で記録した状態を許す）。"""
    if not isinstance(main, dict) or not isinstance(local, dict):
        return False
    mc, lc = dict(main.get("candidates") or {}), dict(local.get("candidates") or {})
    if candidate_id not in lc or candidate_id not in mc:
        return False
    m_rec, l_rec = mc.pop(candidate_id), lc.pop(candidate_id)
    if not isinstance(m_rec, dict) or not isinstance(l_rec, dict):
        return False
    if m_rec.get("status") in (st.REJECTED, st.REGISTERED) and m_rec.get("status") != l_rec.get("status"):
        return False                                       # main で却下・登録済みになった候補を手元の承認で登録しない
    strip = lambda d: {k: v for k, v in d.items() if k not in DECISION_FIELDS}   # noqa: E731
    rest = {k: v for k, v in main.items() if k != "candidates"} == {k: v for k, v in local.items() if k != "candidates"}
    return rest and mc == lc and strip(m_rec) == strip(l_rec)


def product_id_for(model: str, capacity: str) -> str:
    """既存の規則（prod_iphone17pro_256・prod_iphone17pm_256）で product_id を作る。TB は 1tb のように書く。"""
    base = re.sub(r"\s+", "", str(model or "").lower()).replace("promax", "pm")
    m = re.fullmatch(r"(\d{1,4})\s*(GB|TB)", str(capacity or "").strip(), re.I)
    if not base or not re.fullmatch(r"[a-z0-9]+", base) or not m:
        return ""
    cap = m.group(1) if m.group(2).upper() == "GB" else f"{m.group(1)}tb"
    return f"prod_{base}_{cap}"


def _q(v) -> str:
    import json
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_q(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)        # 二重引用符の文字列は YAML としても同じ値になる


def _block(entry: dict) -> str:
    keys = [k for k in FIELD_ORDER if k in entry]
    lines = [f"  - {keys[0]}: {_q(entry[keys[0]])}\n"] + [f"    {k}: {_q(entry[k])}\n" for k in keys[1:]]
    return "".join(lines)


def _products(text: str) -> list:
    import yaml
    data = yaml.safe_load(text) or {}
    return list((data.get("products") if isinstance(data, dict) else None) or [])


def _fresh(rec: dict, now: datetime) -> bool:
    try:
        last = datetime.fromisoformat(str(rec.get("last_seen_on")) + "T00:00:00").date()
    except ValueError:
        return False
    return (now.date() - last).days < st.STALE_AFTER_DAYS


def _approval_ok(rec: dict, needed: str) -> bool:
    rv = rec.get("review") or {}
    return rv.get("decision") == st.APPROVED and needed in (rv.get("evidence_checked") or [])


def plan_product(rec: dict, yaml_text: str, *, now: datetime) -> dict:
    """承認済みの Apple の候補から、正本に足す1件と差分を作る（書かない）。errors が空のときだけ登録できる。"""
    from . import apple
    errors: list[str] = []
    if rec.get("status") != st.APPROVED:
        errors.append(f"not_approved:{rec.get('status')}")
    else:
        missing = [e for e in PRODUCT_EVIDENCE if not _approval_ok(rec, e)]
        if missing:                                                # 承認で公式ページを確かめた記録が要る
            errors.append("approval_without_check:" + ",".join(missing))
    if rec.get("genre") == "tcg":
        errors.append("tcg_not_merged_into_canonical")             # TCG は既存の正本に統合しない
    if rec.get("source") != APPLE_SOURCE:
        errors.append("not_official_source")                       # 第三者の情報だけで登録しない
    if not _fresh(rec, now):
        errors.append("stale_needs_recheck")
    url = str(rec.get("official_url") or "")
    if not url.startswith(APPLE_URL_PREFIX) or (urlparse(url).hostname or "") != "www.apple.com":
        errors.append("official_url_missing")
    parts = list(rec.get("part_numbers") or [])
    if not parts or any(not PART_NUMBER.match(str(x)) for x in parts):
        errors.append("part_numbers_missing_or_invalid")           # 公式の商品データに無い型番を作らない
    model, cap = str(rec.get("model_number") or "").strip(), str(rec.get("capacity") or "").strip()
    parsed = apple.parse_name(f"{model} {cap}")
    if not parsed or parsed["capacity"] != cap or parsed["line"] != model or rec.get("product_name") != f"{model} {cap}":
        errors.append("identity_insufficient")                     # 機種・容量を名前の推測で決めない
    price = rec.get("official_price")
    if not isinstance(price, int) or isinstance(price, bool) or price <= 0 or len(rec.get("official_prices") or []) != 1:
        errors.append("official_price_not_single")                 # 色で価格が違う・価格が無い: 決めない
    pid = product_id_for(model, cap)
    if not pid:
        errors.append("product_id_rule")
    try:
        existing = _products(yaml_text)
    except Exception:  # noqa: BLE001
        existing, errors = [], errors + ["canonical_unreadable"]
    # 重複: 同じ ID・同じ「機種 + 容量」・同じ部品番号が正本にあれば登録しない
    if rec.get("match_to_existing"):
        errors.append("duplicate_matched_existing")
    if pid and any(str(p.get("id")) == pid for p in existing if isinstance(p, dict)):
        errors.append("duplicate_product_id")
    if parsed:
        for p in existing:
            if not isinstance(p, dict) or str(p.get("genre") or "") != "iphone":
                continue
            q = apple.parse_name(re.sub(r"\s*(SIMフリー|SIM\s*free)\s*$", "", str(p.get("name") or ""), flags=re.I))
            if q and (q["line_key"], q["capacity"]) == (parsed["line_key"], parsed["capacity"]):
                errors.append("duplicate_model_capacity")
                break
    known_parts = set()
    for p in existing:
        if isinstance(p, dict):
            known_parts |= {str(p.get("model_number") or "")} | {str(x) for x in p.get("keywords") or []} | \
                {str(x) for x in p.get("part_numbers") or []}
    if any(x in known_parts for x in parts):
        errors.append("duplicate_part_number")
    jan = str(rec.get("jan") or "").strip()
    if jan and any(isinstance(p, dict) and str(p.get("jan_code") or "") == jan for p in existing):
        errors.append("duplicate_jan")
    cap_short = re.sub(r"GB$", "", cap) if cap.endswith("GB") else cap
    entry = {"id": pid, "genre": "iphone", "name": f"{model} {cap} SIMフリー", "brand": "Apple", "model_number": "",
             "retail_price": price if isinstance(price, int) else 0,
             # 先頭は容量つきの名前（API・旧来の取得の検索語になる。機種名だけにすると別の容量に当たる）。
             # 部品番号は検索のために後ろに入れる（照合には使われない）
             "keywords": ([f"{model} {cap}", f"{model} {cap_short}"] if cap_short != cap else [f"{model} {cap}"])
             + sorted(parts),
             "capacity": cap, "part_numbers": sorted(parts), "colors": sorted(rec.get("colors") or []),
             "official_url": url, "price_observed_on": str(rec.get("last_seen_on") or "")}
    out = {"candidate_id": rec.get("candidate_id"), "product_id": pid, "entry": entry, "errors": errors,
           "target": PRODUCT_TARGET, "new_text": "", "diff": ""}
    if errors:
        return out
    new_text = insert_product(yaml_text, entry, existing)
    out["new_text"] = new_text
    out["diff"] = "".join(difflib.unified_diff(yaml_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                               fromfile=f"a/{PRODUCT_TARGET}", tofile=f"b/{PRODUCT_TARGET}"))
    return out


def insert_product(text: str, entry: dict, existing: list) -> str:
    """最後の iPhone の後ろに1件を足した正本の文字列（既存の行・コメント・並びは変えない）。"""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    iphones = [str(p.get("id")) for p in existing if isinstance(p, dict) and p.get("genre") == "iphone"]
    start = None
    if iphones:
        pat = re.compile(r'^  - id: "?' + re.escape(iphones[-1]) + r'"?\s*$')
        start = next((i for i, ln in enumerate(lines) if pat.match(ln)), None)
    if start is None:
        raise ValueError("canonical_iphone_anchor_not_found")
    end = start + 1
    while end < len(lines) and lines[end].startswith("    "):
        end += 1
    add = "\n" + ("" if SECTION_HEADER in text else SECTION_HEADER) + _block(entry)
    return "".join(lines[:end]) + add + "".join(lines[end:])


def verify_product_text(old_text: str, new_text: str, entry: dict) -> list[str]:
    """書く前の確かめ: YAML として読める・既存の商品は1件も変わらない・足すのは1件だけ。"""
    try:
        old, new = _products(old_text), _products(new_text)
    except Exception:  # noqa: BLE001
        return ["new_yaml_invalid"]
    errs = []
    if len(new) != len(old) + 1:
        errs.append("not_exactly_one_added")
    if [p for p in new if not (isinstance(p, dict) and p.get("id") == entry["id"])] != old:
        errs.append("existing_products_changed")
    added = [p for p in new if isinstance(p, dict) and p.get("id") == entry["id"]]
    if len(added) != 1 or added[0] != entry:
        errs.append("added_entry_mismatch")
    return errs


def write_product(path: Path, old_text: str, plan: dict) -> None:
    """正本を置き換える（確かめてから・一時ファイル経由）。途中で失敗したら元のまま。"""
    from src.utils.atomic_write import write_text_atomic
    errs = verify_product_text(old_text, plan["new_text"], plan["entry"])
    if errs:
        raise ValueError(",".join(errs))
    if Path(path).read_text(encoding="utf-8") != old_text:
        raise ValueError("canonical_changed_since_plan")
    write_text_atomic(path, plan["new_text"])


def monitoring_impact(entry: dict) -> list[str]:
    """登録したときに変わること（見込みの表示用）。"""
    return [
        f"seed で products の表に {entry['id']} が入る（商品詳細・検索に1件増える。容量・部品番号で検索できる）",
        "買取・販売の自動取得の対象にはならない（取得の対象は商品ごとの固定の表。足すときは実在の買取ページを確かめてから"
        "容量と SIM フリーを必須にした照合で別に追加する）",
        "Apple の発見は次回この「機種 + 容量」を正本と一致（MATCHED_EXISTING）にする（新しい候補を作らない）",
        f"retail_price {entry['retail_price']:,} 円は設定値の参考価格（公式の確認日 {entry['price_observed_on']}）。"
        "公式直販価格の確定（official_registry の証拠）・在庫は登録しない（在庫は不明のまま）",
        "買取・販売の観測が無いうちは利益を出さない（買取価格・販売価格を作らない）",
        "通知しない（新商品の登録は送信の理由にしない）",
    ]


# ---- イベント（TCG の告知 → 手で確認した抽選の CSV）----

def check_spec_extra(extra: dict | None) -> tuple[dict, list[str]]:
    """登録案の任意の列（結果発表・購入期間・応募枠・支払い条件など）を確かめる。渡された値だけを通し、推測で補わない。"""
    from src.tcg.models import parse_dt
    from src.tcg.lottery import manual
    out: dict = {}
    errs: list[str] = []
    for k, v in (extra or {}).items():
        if k in SPEC_REQUIRED:
            continue
        if k not in SPEC_KEYS:
            errs.append(f"unknown_field:{k}")
            continue
        if not isinstance(v, str):
            errs.append(f"not_text:{k}")
            continue
        v = v.strip()
        if not v:
            continue                                                # 空は空のまま（値が確かめられなかった）
        if k in SPEC_TIME_COLUMNS and (not _TZ.match(v) or parse_dt(v) is None):
            errs.append(f"time_required_iso8601_jst:{k}")
        elif k in SPEC_BOOL_COLUMNS and v not in ("true", "false"):
            errs.append(f"bool_required_true_false:{k}")
        elif k == "retail_price" and not v.replace(",", "").isdigit():
            errs.append("retail_price_not_number")
        elif k == "entry_url" and not manual.is_official_url(v):
            errs.append("entry_url_not_official")
        elif "\n" in v or "\r" in v:
            errs.append(f"single_line_required:{k}")
        else:
            out[k] = v
    if out.get("purchase_start") and out.get("purchase_end") and parse_dt(out["purchase_end"]) < parse_dt(out["purchase_start"]):
        errs.append("purchase_end_before_purchase_start")
    return out, errs


def plan_event(rec: dict, csv_text: str, *, product: str, start: str, end: str, official_page_checked: bool,
               now: datetime, existing_events=(), extra: dict | None = None) -> dict:
    """承認済みの告知の候補から、運営者が確かめた日程で CSV に足す1行を作る（書かない）。

    同じ告知から別の商品を足すとき（候補が REGISTERED のまま・登録先が手動の CSV）も、承認の記録が残っていれば受け付ける。
    extra は応募枠・支払い条件・購入期間などの任意の列（渡された値だけ。check_spec_extra で確かめる）。
    """
    from src.tcg.lottery import manual
    from src.tcg.models import TCG_TYPES, parse_dt
    errors: list[str] = []
    further = rec.get("status") == st.REGISTERED and rec.get("registered_to") == EVENT_TARGET   # 同じ告知の2商品目以降
    if rec.get("status") != st.APPROVED and not further:
        errors.append(f"not_approved:{rec.get('status')}")
    elif not (_approval_ok(rec, "schedule") and _approval_ok(rec, "official_url")):
        errors.append("approval_without_schedule_check")          # 日程と公式の URL を確かめた記録が要る
    if not official_page_checked:
        errors.append("official_page_not_checked")
    if not str(rec.get("candidate_id") or "").startswith("tcg-ann-"):
        errors.append("not_announcement")                          # 自動で集めた正式なイベントは手動で重ねない
    kind = EVENT_KINDS.get(str(rec.get("kind") or ""))
    if not kind:
        errors.append(f"unsupported_event_kind:{rec.get('kind')}")
    url = str(rec.get("official_url") or "")
    if not manual.is_official_url(url):
        errors.append("official_url_missing")
    tcg = str(rec.get("tcg") or "").upper()
    if tcg not in TCG_TYPES:
        errors.append("tcg_unknown")
    if not str(product or "").strip():
        errors.append("product_required")
    ds, de = parse_dt(start or ""), parse_dt(end or "")
    # 日程は運営者が公式ページで確かめた値だけ（推測しない）。時差つきの ISO8601 で両方が要る
    # 日本の公式ページの時刻だけ（+09:00。時差なしを補わない・Z / +00:00 の取り違えで9時間ずらさない）
    tz = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?\+09:00$")
    if ds is None or de is None or not tz.match(str(start or "")) or not tz.match(str(end or "")):
        errors.append("schedule_required_iso8601_with_tz")
    elif de <= ds:
        errors.append("schedule_end_before_start")
    elif de < now:
        errors.append("schedule_already_ended")
    elif (ds - now).days > 365:
        errors.append("schedule_too_far")                         # 年の打ち間違い
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    header = next(csv.reader(io.StringIO(csv_text)), None) or list(manual.CSV_COLUMNS)
    retailer = str(rec.get("source") or "").upper()
    row = {c: "" for c in header}
    extra_clean, extra_errs = check_spec_extra(extra)
    errors.extend(extra_errs)
    row.update({k: v for k, v in extra_clean.items() if k in row})
    row.update({"tcg": tcg, "product": str(product or "").strip(), "retailer": retailer, "event_type": kind or "",
                "store_specific": "false", "application_start": start or "", "application_end": end or "",
                "human_confirmed": "true", "source_url": url, "verified_at": now.isoformat(timespec="seconds"),
                "verified_by": VERIFIED_BY,
                "notes": f"発見の候補 {rec.get('candidate_id')} から登録。日程は運営者が公式ページで確かめた値"})
    # 同じ抽選: 同じ店・同じ商品（正規化した商品名）で、同じ告知の URL か同じ開始（分まで）。表記の揺れで重ねない。
    # 同じ告知・同じ開始でも商品が違えば別の抽選（1つの告知に複数の商品が載る）。
    # 自動で集めた抽選（exports/tcg/lotteries.json の items）とも比べる
    from src.tcg.lottery.schema import product_key
    pk, s16 = product_key(row["product"]), row["application_start"][:16]
    for r in list(rows) + [{"retailer": e.get("retailer"), "source_url": e.get("source_url"),
                             "product": e.get("product_name"), "application_start": e.get("application_start")}
                            for e in existing_events or () if isinstance(e, dict)]:
        if str(r.get("retailer") or "").upper() == retailer and product_key(str(r.get("product") or "")) == pk \
                and (r.get("source_url") == url or str(r.get("application_start") or "")[:16] == s16):
            errors.append("duplicate_event")
            break
    if not errors:
        _ev, err = manual._row_to_event(row)
        if err:
            errors.append(f"row_invalid:{err}")
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header, lineterminator="\n")
    w.writerow(row)
    base = csv_text if (not csv_text or csv_text.endswith("\n")) else csv_text + "\n"
    if not base:
        hb = io.StringIO()
        csv.writer(hb, lineterminator="\n").writerow(header)
        base = hb.getvalue()
    new_text = base + buf.getvalue()
    return {"candidate_id": rec.get("candidate_id"), "row": row, "errors": errors, "target": EVENT_TARGET,
            "registered_id": f"{retailer}|{url}|{row['application_start']}|{pk}",
            "new_text": "" if errors else new_text,
            "diff": "" if errors else "".join(difflib.unified_diff(
                csv_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                fromfile=f"a/{EVENT_TARGET}", tofile=f"b/{EVENT_TARGET}"))}


def write_event(path: Path, old_text: str, plan: dict) -> None:
    from src.tcg.lottery import manual
    from src.utils.atomic_write import write_text_atomic
    new = list(csv.DictReader(io.StringIO(plan["new_text"])))
    old = list(csv.DictReader(io.StringIO(old_text)))
    if len(new) != len(old) + 1 or new[:-1] != old:
        raise ValueError("existing_rows_changed")
    _ev, err = manual._row_to_event(new[-1])
    if err:
        raise ValueError(f"row_invalid:{err}")
    if (Path(path).read_text(encoding="utf-8") if Path(path).exists() else "") != old_text:
        raise ValueError("csv_changed_since_plan")
    write_text_atomic(path, plan["new_text"])


# ---- 告知の候補を人が手で追加する（add-event-candidate）----

def plan_announcement(url: str, title: str, store: dict, *, now: datetime, kind: str = "LOTTERY") -> dict:
    """PCO の公式の個別告知を、告知の候補（ANNOUNCEMENT_REVIEW_REQUIRED）として台帳に足す見込みを作る（書かない）。

    - 対象は https://www.pokemoncenter-online.com/news/?id=<ID> だけ。日程・商品は入れない（承認・登録は既存の手順）
    - ID は発見エンジンと同じ式（同じ告知は同じ ID）。台帳に既にあれば何も変えない（承認・却下・登録の状態を上書きしない）
    """
    from .tcg import announcement_candidate_id
    errors: list[str] = []
    url = str(url or "").strip()
    title = " ".join(str(title or "").split())
    if not PCO_NEWS_URL.match(url):
        errors.append("url_not_pco_news")                          # クエリ・フラグメント・別のホストは受け付けない
    if not title:
        errors.append("title_required")
    elif len(title) > 200:
        errors.append("title_too_long")
    if kind not in EVENT_KINDS:
        errors.append(f"unsupported_event_kind:{kind}")
    cid = announcement_candidate_id(PCO_SOURCE, url, kind) if not errors else ""
    existing = (store.get("candidates") or {}).get(cid) if cid else None
    if cid and existing is None:
        # 同じ公式の告知 URL は種類（LOTTERY / PREORDER）が違っても同じ告知。既存の候補があればそれを返す（増やさない）
        same = find_announcement_by_url(store, url)
        if same:
            cid, existing = same
    record = None
    if not errors and existing is None:
        record = {"source": PCO_SOURCE, "kind": kind, "tcg": "POKEMON", "title": title, "official_url": url,
                  "published_at": "", "product_code": "", "product_mapping": "unmapped",
                  "application_start": None, "application_end": None, "event_status": "",
                  "missing_fields": ["application_start", "application_end"], "candidate_id": cid,
                  "status": st.ANNOUNCEMENT_REVIEW_REQUIRED, "reasons": ["added_by_operator"],
                  "discovered_via": "operator_add", "discovered_at": now.isoformat(timespec="seconds"),
                  "last_seen_on": now.strftime("%Y-%m-%d"), "updated_at": now.isoformat(timespec="seconds")}
    return {"candidate_id": cid, "errors": errors, "record": record,
            "action": "exists" if existing is not None else ("add" if record else "none"),
            "existing_status": (existing or {}).get("status")}


def find_announcement_by_url(store: dict, url: str) -> tuple[str, dict] | None:
    """台帳に、同じ PCO の公式の告知 URL（正規化して比べる）を持つ候補があれば (ID, 候補)。種類は問わない。"""
    from .tcg import _norm_url
    want = _norm_url(url)
    for cid, rec in (store.get("candidates") or {}).items():
        if isinstance(rec, dict) and str(rec.get("source") or "") == PCO_SOURCE \
                and str(cid).startswith("tcg-ann-") and _norm_url(str(rec.get("official_url") or "")) == want:
            return cid, rec
    return None


def write_announcement(path: Path, plan: dict) -> bool:
    """台帳に告知の候補を足す。既にあれば何もしない（False）。足したら True。台帳はファイル経由で置き換える。"""
    if plan["errors"] or plan["record"] is None:
        return False
    store = st.load(path)
    if plan["candidate_id"] in store["candidates"] or find_announcement_by_url(store, plan["record"]["official_url"]):
        return False                                              # 計画の後に別で入った（種類違いも）: 上書きしない
    store["candidates"][plan["candidate_id"]] = plan["record"]
    st.save(path, store)
    return True


# ---- 同じ告知の複数の商品をまとめて登録する ----

def plan_events(rec: dict, csv_text: str, items: list[dict], *, official_page_checked: bool, now: datetime,
                existing_events=()) -> dict:
    """同じ告知の複数の商品の登録案を作る（書かない）。全件を検証し、1件でも誤りがあれば何も確定できない。

    items は {product, start, end, <任意の列>...}。前の商品の行を足した CSV に次の商品を重ねて検証するので、
    同じ依頼の中の同一商品の重複も止まる。errors は「商品名: 理由」。
    """
    errors: list[str] = []
    if not items:
        errors.append("no_items")
    plans: list[dict] = []
    text = csv_text
    seen: set[str] = set()
    from src.tcg.lottery.schema import product_key
    for i, it in enumerate(items or [], start=1):
        if not isinstance(it, dict):                                   # 商品名を参照する前に型を確かめる
            errors.append(f"{i}件目: item_not_object")
            continue
        label = f"{i}件目 {str(it.get('product') or '').strip() or '（商品名なし）'}"
        missing = [k for k in SPEC_REQUIRED if not str(it.get(k) or "").strip()]
        if missing:
            errors.append(f"{label}: missing_field:{','.join(missing)}")
            continue
        extra = {k: v for k, v in it.items() if k not in SPEC_REQUIRED}
        pl = plan_event(rec, text, product=it["product"], start=it["start"], end=it["end"],
                        official_page_checked=official_page_checked, now=now, existing_events=existing_events,
                        extra=extra)
        if pl["errors"]:
            errors.extend(f"{label}: {e}" for e in pl["errors"])
            continue
        if pl["registered_id"] in seen:
            errors.append(f"{label}: duplicate_in_request")
            continue
        seen.add(pl["registered_id"])
        plans.append(pl)
        text = pl["new_text"]
    new_text = "" if errors else text
    return {"candidate_id": rec.get("candidate_id"), "plans": plans if not errors else [], "errors": errors,
            "target": EVENT_TARGET, "registered_ids": [] if errors else [p["registered_id"] for p in plans],
            "new_text": new_text,
            "diff": "" if errors else "".join(difflib.unified_diff(
                csv_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                fromfile=f"a/{EVENT_TARGET}", tofile=f"b/{EVENT_TARGET}"))}


def write_events(path: Path, old_text: str, plan: dict) -> None:
    """複数の商品を1回の置き換えで書く（全部書けるか、何も書かないか）。既存の行は変えない。"""
    from src.tcg.lottery import manual
    from src.utils.atomic_write import write_text_atomic
    if plan["errors"] or not plan["new_text"]:
        raise ValueError("plan_has_errors")
    n = len(plan["registered_ids"])
    new = list(csv.DictReader(io.StringIO(plan["new_text"])))
    old = list(csv.DictReader(io.StringIO(old_text)))
    if n < 1 or len(new) != len(old) + n or new[:-n] != old:
        raise ValueError("existing_rows_changed")
    for r in new[-n:]:
        _ev, err = manual._row_to_event(r)
        if err:
            raise ValueError(f"row_invalid:{err}")
    if (Path(path).read_text(encoding="utf-8") if Path(path).exists() else "") != old_text:
        raise ValueError("csv_changed_since_plan")
    write_text_atomic(path, plan["new_text"])


# ---- 登録した告知と手で確認した抽選の CSV の照らし合わせ（商品ごと）----

def registered_event_id_present(registered_id: str, rows: list[dict]) -> bool:
    """登録 ID（店|URL|開始|商品キー）に対応する行が CSV にあるか。

    商品キーのある新しい形は「店・URL・商品」で照らす（開始日時の訂正で外れない）。商品キーの無い従来の形
    （店|URL|開始）は、従来どおり「店|URL」だけで照らす。
    """
    from src.tcg.lottery.schema import product_key
    parts = str(registered_id or "").split("|")
    key = "|".join(parts[:2])
    if len(parts) >= 4 and parts[3]:
        return any(f"{r.get('retailer')}|{r.get('source_url')}" == key and product_key(str(r.get("product") or "")) == parts[3]
                   for r in rows)
    return any(f"{r.get('retailer')}|{r.get('source_url')}" == key for r in rows)


def read_manual_rows(path: Path) -> tuple[list[dict] | None, str]:
    """手で確認した抽選の CSV を、台帳の照合用に読む。(行, 状態) を返す。

    状態: ok（正常。ヘッダだけの0件も ok で行は []）／missing（ファイルが無い）／unreadable（読めない・文字コード不正）／
    invalid（必須の列が無い・列数が合わない行がある）。ok 以外は行を None にし、照合で登録状態を変えない。
    """
    from src.tcg.lottery import manual
    path = Path(path)
    if not path.exists():
        return None, "missing"
    try:
        with path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error):
        return None, "unreadable"
    if not fields or any(c not in fields for c in manual.REQUIRED_COLUMNS):
        return None, "invalid"
    if any(None in r or any(v is None for v in r.values()) for r in rows):
        return None, "invalid"                                    # 列が多い・少ない行
    return rows, "ok"


def registered_event_ids(rec: dict) -> list[str]:
    return list(rec.get("registered_ids") or ([rec["registered_id"]] if rec.get("registered_id") else []))


def reconcile_event_registrations(store: dict, rows: list[dict] | None, *, now: datetime, reopen_status: str) -> dict:
    """登録済み（REGISTERED）の告知を CSV と商品ごとに照らし合わせる。

    - 登録した商品が1つでも CSV に残る: 登録済みのまま。外れた商品の登録 ID だけを取り除く（残りの商品はそのまま。
      取り除いた商品は、あとで同じ候補から登録し直せる）
    - 登録した商品がすべて CSV から無くなった: 確認待ち（reopen_status）に戻し、登録の記録を消す（承認し直しが要る）
    rows は read_manual_rows が ok のときの行（正常に読めたヘッダだけの CSV は [] で、すべて外れた扱い）。
    CSV が無い・読めない・形式不正のとき（rows が None）は何もしない。戻した件数・取り除いた件数を返す。
    """
    out = {"reopened": 0, "pruned": 0}
    if rows is None:
        return out
    at = now.isoformat(timespec="seconds")
    for rec in store["candidates"].values():
        if rec.get("status") != st.REGISTERED:
            continue
        ids = registered_event_ids(rec)
        keep = [i for i in ids if registered_event_id_present(i, rows)]
        gone = [i for i in ids if i not in keep]
        if not gone and keep:
            continue
        if not keep:
            rec["status"] = reopen_status
            for k in ("registered_id", "registered_ids", "registered_at", "registered_to"):
                rec.pop(k, None)
            rec["reasons"] = sorted(set(rec.get("reasons") or []) | {"registered_not_in_canonical"})
            rec.setdefault("decisions", []).append({"at": at, "decision": reopen_status, "reason": "",
                                                    "evidence_checked": [], "note": "registered_not_in_canonical",
                                                    "removed": gone})
            rec["updated_at"] = at
            out["reopened"] += 1
        else:
            rec["registered_id"] = keep[0]
            if len(keep) > 1:
                rec["registered_ids"] = keep
            else:
                rec.pop("registered_ids", None)
            rec.setdefault("decisions", []).append({"at": at, "decision": st.REGISTERED, "reason": "",
                                                    "evidence_checked": [], "note": "registered_product_removed",
                                                    "removed": gone})
            rec["updated_at"] = at
            out["pruned"] += 1
    return out
