"""robots.txt の判定の並行比較（Protego の導入検証用。本番の取得には一切使わない）。

同じ (robots.txt の本文, user_agent, URL) を、
  - 既存の判定 = 標準ライブラリ RobotFileParser（src/collectors/robots_checker.py と同じ呼び方）
  - Protego（任意の依存。import できなければ「未実施」）
の両方で判定し、差分を分類して返す。

守ること:
- ネットワークには一切アクセスしない（本文は呼び出し側が渡す）。
- robots.txt の取得結果（403・404・429・5xx・タイムアウト・リダイレクト）の扱いはここでは扱わない。
  それは robots_checker.RobotsChecker / polite.py の既存の方針のまま（Protego は本文の解釈だけを担う）。
- 「既存=禁止・Protego=許可」は、本番の判定を広げる根拠にしない（レポートに出すだけ）。
- 取得元ごとの独自の停止条件（polite.ShopCutoff 等）とは無関係。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable, Optional
from urllib.robotparser import RobotFileParser

try:  # 任意の依存。requirements には入れていない
    from protego import Protego  # type: ignore
    _PROTEGO_ERR = ""
except Exception as _e:  # ImportError 以外（壊れた導入）も「未実施」に倒す
    Protego = None  # type: ignore
    _PROTEGO_ERR = f"{type(_e).__name__}: {_e}"

# 本番（polite.ROBOTS_AGENT / RobotsChecker の既定）と同じ名前
DEFAULT_USER_AGENT = "PremiumMonitor/1.0"

# 差分の分類
SAME = "same"
# 既存=禁止・Protego=許可: 既存より緩い。本番の判定は広げない（レポートに出すだけ）
LOOSER = "legacy_deny_protego_allow"
# 既存=許可・Protego=禁止: 安全側の差分
SAFER = "legacy_allow_protego_deny"
NOT_RUN = "not_run"  # Protego が無く比較できない


def protego_available() -> bool:
    return Protego is not None


def protego_version() -> str:
    """導入済みの Protego の版（無ければ空）。"""
    if Protego is None:
        return ""
    try:
        from importlib.metadata import version
        return version("protego")
    except Exception:
        return "unknown"


def legacy_can_fetch(body: str, user_agent: str, url: str) -> bool:
    """既存の判定。RobotsChecker._fetch_parser / is_allowed と同じ呼び方（parse(text.splitlines())）。"""
    parser = RobotFileParser()
    parser.parse(body.splitlines())
    return bool(parser.can_fetch(user_agent, url))


def legacy_crawl_delay(body: str, user_agent: str) -> Optional[float]:
    parser = RobotFileParser()
    parser.parse(body.splitlines())
    try:
        d = parser.crawl_delay(user_agent)
    except Exception:
        return None
    return None if d is None else float(d)


def protego_can_fetch(body: str, user_agent: str, url: str) -> Optional[bool]:
    """Protego の判定。Protego が無ければ None（未実施）。"""
    if Protego is None:
        return None
    return bool(Protego.parse(body).can_fetch(url, user_agent))


def protego_crawl_delay(body: str, user_agent: str) -> Optional[float]:
    if Protego is None:
        return None
    d = Protego.parse(body).crawl_delay(user_agent)
    return None if d is None else float(d)


def classify(legacy_allowed: bool, protego_allowed: Optional[bool]) -> str:
    if protego_allowed is None:
        return NOT_RUN
    if legacy_allowed == protego_allowed:
        return SAME
    return LOOSER if (not legacy_allowed and protego_allowed) else SAFER


def compare_one(body: str, user_agent: str, url: str) -> dict:
    """1 件の比較。戻り値の kind は SAME / LOOSER / SAFER / NOT_RUN。"""
    legacy = legacy_can_fetch(body, user_agent, url)
    prot = protego_can_fetch(body, user_agent, url)
    return {"user_agent": user_agent, "url": url, "legacy": legacy, "protego": prot,
            "kind": classify(legacy, prot)}


def compare_crawl_delay(body: str, user_agent: str = DEFAULT_USER_AGENT) -> dict:
    """Crawl-delay の比較（本番は RobotsChecker.get_crawl_delay が int に丸めて使う。ここは生の値）。"""
    legacy = legacy_crawl_delay(body, user_agent)
    prot = protego_crawl_delay(body, user_agent)
    kind = NOT_RUN if not protego_available() else (SAME if legacy == prot else "different")
    return {"user_agent": user_agent, "legacy": legacy, "protego": prot, "kind": kind}


def compare_cases(cases: Iterable[dict]) -> dict:
    """cases = [{"id", "body", "user_agent"(省略可), "url", ...}]。

    戻り値: {"protego_available", "protego_version", "total", "counts", "results", "diffs", "looser", "safer"}。
    Protego が無いときは counts["not_run"] == total で、results の protego は None（「未実施」）。
    """
    results = []
    for c in cases:
        r = compare_one(c["body"], c.get("user_agent") or DEFAULT_USER_AGENT, c["url"])
        r["id"] = c.get("id", "")
        if "rfc" in c:
            r["rfc"] = c["rfc"]
        results.append(r)
    counts = {SAME: 0, LOOSER: 0, SAFER: 0, NOT_RUN: 0}
    for r in results:
        counts[r["kind"]] += 1
    return {
        "protego_available": protego_available(),
        "protego_version": protego_version(),
        "status": "completed" if protego_available() else "not_run",
        "total": len(results),
        "counts": counts,
        "results": results,
        "diffs": [r for r in results if r["kind"] in (LOOSER, SAFER)],
        "looser": [r for r in results if r["kind"] == LOOSER],
        "safer": [r for r in results if r["kind"] == SAFER],
    }


def load_cases(fixtures_dir: Path) -> list[dict]:
    """tests/fixtures/robots/cases.json を読み、fixture 名を本文に展開する（inline_body があればそれを使う）。"""
    raw = json.loads((fixtures_dir / "cases.json").read_text(encoding="utf-8"))
    out = []
    for c in raw:
        c = dict(c)
        if "inline_body" in c:
            c["body"] = c.pop("inline_body")
        else:
            c["body"] = (fixtures_dir / c["fixture"]).read_text(encoding="utf-8")
        out.append(c)
    return out


def main(argv: list[str] | None = None) -> int:
    """python -m src.collectors.robots_compare  →  フィクスチャの全ケースの比較を JSON で標準出力に出す。"""
    root = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "robots"
    rep = compare_cases(load_cases(root))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
