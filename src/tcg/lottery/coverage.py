# -*- coding: utf-8 -*-
"""取得元の「確認範囲」（一覧を読めたことと、抽選の有無を判定できたことを分ける）。

ポケモンセンターオンライン（PCO）は、ポケモンカード公式ニュース一覧（pokemon-card.com/info/）に載った
外部リンクからしか抽選告知を発見できない。この一覧は PCO の告知をすべては載せない
（告知 id=20261127「12月1日〜7日の抽選販売」は一覧に載らず、2026-12-06 の収集は PCO を「現在の抽選なし」と判定した）。
そのため PCO は、一覧の取得に成功しても**抽選の有無を判定できた**とは言えない。

- 一覧の取得成功（list_fetch_ok）: 一覧のページを読めた。
- 判定できた（status_determined）: 対象期間の告知を網羅して確認できた。
- PCO には、対象期間の告知を網羅できる確認経路が**まだ無い**。したがって常に PARTIAL（確認範囲不足）。
  - 個別の公式告知の URL を人が確認した記録や、告知を網羅しない一覧の確認では、PCO 全体を判定済みにしない。
  - 確認の日時・自由記述（scope）・経過日数の条件だけで「現在の抽選なし」を許可しない。
- PARTIAL で受付中の抽選が 0 件のときは、「現在の抽選なし」にせず未確認（SOURCE_UNVERIFIED）にする。
  公式告知を手動登録した受付中の抽選（data/tcg_verified_lotteries.csv）は、これまでどおり表示する。

網羅できる確認経路（公式の抽選一覧・告知フィードなど、対象期間の告知をすべて列挙できる正規の情報源）が確認できたら、
その経路を COMPREHENSIVE_ROUTES に登録し、判定の条件・テストとあわせて追加する。登録は経路の実在を確認してから行う。
"""
from __future__ import annotations

from typing import Optional

# 一覧だけでは告知を網羅できない取得元（source_id → 理由）。ここに無い取得元の判定は変えない
PARTIAL_COVERAGE_SOURCES: dict[str, str] = {
    "POKEMON_CENTER_ONLINE": "ポケモンカード公式ニュースの一覧に載らない PCO の抽選告知がある"
                             "（例: 告知 id=20261127、12月1日〜7日の抽選販売）。一覧の取得成功だけでは抽選の有無を判定できず、"
                             "対象期間の告知を網羅して確認できる経路もまだ無い",
}
# 対象期間の告知を網羅できる確認経路（source_id → 経路の説明）。現状はどの取得元にも無い（空）。
# 個別告知の URL・告知を網羅しない一覧は、ここに入れない
COMPREHENSIVE_ROUTES: dict[str, str] = {}

COVERAGE_VERIFIED = "VERIFIED"
COVERAGE_PARTIAL = "PARTIAL"


def coverage_status(source_id: str) -> Optional[dict]:
    """取得元の確認範囲。確認範囲に制限がない取得元は None。

    戻り: {"coverage": VERIFIED|PARTIAL, "reason": 文言}
    網羅できる確認経路が登録された取得元だけが VERIFIED になる（人の確認の記録・日時・自由記述では VERIFIED にならない）。
    """
    reason = PARTIAL_COVERAGE_SOURCES.get(source_id)
    if reason is None:
        return None
    route = COMPREHENSIVE_ROUTES.get(source_id)
    if route:
        return {"coverage": COVERAGE_VERIFIED, "reason": route}
    return {"coverage": COVERAGE_PARTIAL, "reason": reason}


__all__ = ["COMPREHENSIVE_ROUTES", "COVERAGE_PARTIAL", "COVERAGE_VERIFIED", "PARTIAL_COVERAGE_SOURCES", "coverage_status"]
