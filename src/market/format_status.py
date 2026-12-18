# -*- coding: utf-8 -*-
"""発見の入力 10 形式ごとの状態（5 段階）。**固定の「対応済み 10」で数えない**（パーサーがあることと、本番で動いていることは別）。

段階:
  parser_implemented     パーサー関数がある（discovery_inputs）
  cli_available          通常の CLI（scripts/discover_market.py）から、ファイルを渡して使える
  auto_fetch_connected   自動取得の入口（scripts/discover_products.py）に接続されている（実際に取得するのは、台帳と enabled が揃った取得元だけ）
  real_data_verified     実データで確認した記録がある（FORMAT_REAL_DATA_EVIDENCE。許可された取得元の実データだけ）
  production_running     本番（cron・常駐）で稼働している

自動取得の接続は frontier（discovery/engine）の RSS・Atom・サイトマップ・インデックスと、買取店の商品ページ（別形式）だけ。
いまは enabled な取得元が 0 件・台帳の承認が 0 件なので、実データでの確認と本番の稼働は全形式で「なし」。
"""
from __future__ import annotations

from pathlib import Path

from src.market import discovery_inputs as di

PARSER_FUNCS = {"rss": "parse_feed", "atom": "parse_feed", "xml_sitemap": "parse_sitemap", "sitemap_index": "parse_sitemap",
                "product_list": "parse_product_list", "jsonld_product": "parse_jsonld", "jsonld_offer": "parse_jsonld", "csv": "parse_csv",
                "manual_url": "from_manual_urls", "official_api_json": "parse_api_json"}
# discover_market.py のサンプル入力の名前 → 形式（load_signals が実際に分岐する形。scripts/discover_market.py の FORMAT_ROUTES と同じ内容をテストで照合する）
CLI_ROUTES = {"rss": ".rss.xml", "atom": ".atom.xml", "xml_sitemap": ".sitemap.xml", "sitemap_index": ".sitemap.xml", "product_list": ".list.html",
              "jsonld_product": ".jsonld.html", "jsonld_offer": ".jsonld.html", "csv": ".csv", "manual_url": "urls.txt"}
# 自動取得の入口に接続されている形式（frontier の独自パーサー。URL と更新日だけを取り、価格は読まない）
AUTO_FETCH = {"rss", "atom", "xml_sitemap", "sitemap_index"}
# 実データで確認した形式 → 根拠（許可された取得元の実データだけ。いまは無い）
FORMAT_REAL_DATA_EVIDENCE: dict = {}
PRODUCTION: set = set()


def enabled_sources(root: Path) -> int:
    import yaml
    p = root / "config" / "product_discovery_sources.yaml"
    try:
        srcs = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("sources") or []
    except OSError:
        return 0
    return sum(1 for s in srcs if s.get("enabled") is True and s.get("checked_on") and s.get("evidence"))


def status(root: Path) -> dict:
    n_enabled = enabled_sources(root)
    rows = {}
    for f in di.FORMATS:
        rows[f] = {"parser_implemented": callable(getattr(di, PARSER_FUNCS.get(f, ""), None)), "cli_available": f in CLI_ROUTES,
                   "auto_fetch_connected": f in AUTO_FETCH, "real_data_verified": f in FORMAT_REAL_DATA_EVIDENCE, "production_running": f in PRODUCTION}
    stages = ("parser_implemented", "cli_available", "auto_fetch_connected", "real_data_verified", "production_running")
    return {"formats": rows, "counts": {s: sum(1 for r in rows.values() if r[s]) for s in stages}, "enabled_sources": n_enabled,
            "note": "対応済みの数は固定値にしない。実データで確認・本番で稼働は、許可された取得元が承認されるまで 0"}
