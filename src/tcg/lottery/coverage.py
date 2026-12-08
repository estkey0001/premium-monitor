# -*- coding: utf-8 -*-
"""取得元の「確認範囲」（一覧を読めたことと、抽選の有無を判定できたことを分ける）。

ポケモンセンターオンライン（PCO）は、ポケモンカード公式ニュース一覧（pokemon-card.com/info/）に載った
外部リンクからしか抽選告知を発見できない。この一覧は PCO の告知をすべては載せない
（告知 id=20261127「12月1日〜7日の抽選販売」は一覧に載らず、2026-12-06 の収集は PCO を「現在の抽選なし」と判定した）。
そのため PCO は、一覧の取得に成功しても**抽選の有無を判定できた**とは言えない。

- 一覧の取得成功（list_fetch_ok）: 一覧のページを読めた。
- 判定できた（status_determined）: 確認範囲が足りている。人が公式の告知を確認した記録（data/tcg_source_checks.csv）が
  有効期間内にあるときだけ VERIFIED。それ以外は PARTIAL（確認範囲不足）。
- PARTIAL で受付中の抽選が 0 件のときは「現在の抽選なし」にせず、未確認（SOURCE_UNVERIFIED）にする。

確認の記録は人が公式の告知を見て書く。自動処理は書かない。観測日時は書き換えない
（checked_at は人が確認した日時。実行日時で更新しない）。
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Optional

from src.tcg.models import JST, parse_dt

from .manual import is_official_url

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CHECKS_CSV = PROJECT_ROOT / "data" / "tcg_source_checks.csv"
CHECK_COLUMNS = ("source_id", "checked_at", "checked_by", "evidence_url", "scope")

# 一覧だけでは告知を網羅できない取得元（source_id → 理由）。ここに無い取得元の判定は変えない
PARTIAL_COVERAGE_SOURCES: dict[str, str] = {
    "POKEMON_CENTER_ONLINE": "ポケモンカード公式ニュースの一覧に載らない PCO の抽選告知がある"
                             "（例: 告知 id=20261127、12月1日〜7日の抽選販売）。一覧の取得成功だけでは抽選の有無を判定できない",
}
# 人の確認の有効期間（日）。PCO の告知は数日おきに出るので短くする。これを過ぎたら確認範囲不足に戻る
CHECK_VALID_DAYS = 3

COVERAGE_VERIFIED = "VERIFIED"
COVERAGE_PARTIAL = "PARTIAL"


def load_coverage_checks(path: Optional[Path] = None) -> tuple[dict[str, dict], list[str]]:
    """人の確認の記録を読む。戻り: ({source_id: 最新の有効な行}, エラーの文言)。ファイルが無ければ空。

    公式ドメインの evidence_url・読める checked_at・必須の列がそろった行だけを採る。壊れた行は採らずエラーに残す。
    """
    p = Path(path) if path else CHECKS_CSV
    if not p.exists():
        return {}, []
    out: dict[str, dict] = {}
    errors: list[str] = []
    try:
        rows = list(csv.DictReader(p.open(encoding="utf-8", newline="")))
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        return {}, [f"{p.name}: 読めません（{exc}）"]
    for i, r in enumerate(rows, start=2):
        sid = (r.get("source_id") or "").strip()
        when = parse_dt(r.get("checked_at"))
        if not sid or when is None:
            errors.append(f"{p.name}:{i}: source_id または checked_at が読めません")
            continue
        if not (r.get("checked_by") or "").strip() or not is_official_url((r.get("evidence_url") or "").strip()):
            errors.append(f"{p.name}:{i}: checked_by が空、または evidence_url が公式ドメインではありません")
            continue
        if sid not in out or when > out[sid]["_when"]:
            out[sid] = {**{k: (r.get(k) or "").strip() for k in CHECK_COLUMNS}, "_when": when}
    return out, errors


def coverage_status(source_id: str, now: datetime, checks: Optional[dict[str, dict]] = None) -> Optional[dict]:
    """取得元の確認範囲。確認範囲に制限がない取得元は None。

    戻り: {"coverage": VERIFIED|PARTIAL, "reason": 文言, "checked_at": 人の確認の日時または None}
    """
    reason = PARTIAL_COVERAGE_SOURCES.get(source_id)
    if reason is None:
        return None
    chk = (checks or {}).get(source_id)
    if chk:
        age = (now - chk["_when"]).total_seconds() / 86400
        # 未来の日時（時計のずれ・誤記）は有効にしない
        if 0 <= age <= CHECK_VALID_DAYS:
            return {"coverage": COVERAGE_VERIFIED, "reason": "人が公式の告知を確認済み（有効期間内）",
                    "checked_at": chk["_when"].isoformat()}
        return {"coverage": COVERAGE_PARTIAL, "reason": f"人の確認が有効期間（{CHECK_VALID_DAYS}日）を過ぎている。{reason}",
                "checked_at": chk["_when"].isoformat()}
    return {"coverage": COVERAGE_PARTIAL, "reason": reason, "checked_at": None}


# JST を明示して使う箇所のための再エクスポート（呼び出し側の import を増やさない）
__all__ = ["CHECKS_CSV", "CHECK_COLUMNS", "CHECK_VALID_DAYS", "COVERAGE_PARTIAL", "COVERAGE_VERIFIED", "JST",
           "PARTIAL_COVERAGE_SOURCES", "coverage_status", "load_coverage_checks"]
