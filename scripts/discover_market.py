#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新商品の発見 → 逆引き → 優先監視 → 非公開の通知候補を、1 回の処理で動かす（非公開。配信しない・購入しない）。

入力は「許可された形」だけ: --samples DIR（許可サンプル・公開データ・合成データのファイル）と --manual-csv（人が入力した購入側・買取側）。
未承認の取得元への実取得はこのスクリプトではしない（承認された取得元の取得は scripts/discover_products.py の経路）。
サンプルのファイル名で形式を決める: *.rss.xml / *.atom.xml / *.sitemap.xml / *.jsonld.html / *.list.html / *.csv / urls.txt（1 行 1 URL）。
取得元の名前は `sample:<ファイル名>`。出力の data_origin は sample（実データと合成データを混ぜない）。

  python scripts/discover_market.py --samples DIR [--manual-csv FILE] [--out .private/discovery/market_pipeline.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_signals(samples: Path, observed_at: str) -> tuple[list, dict]:
    from src.market import discovery_inputs as di
    sig, per = [], {}
    for f in sorted(samples.iterdir()) if samples.exists() else []:
        if not f.is_file():
            continue
        sid, n = f"sample:{f.name}", f.name.lower()
        text = f.read_text(encoding="utf-8", errors="replace")
        if n.endswith((".rss.xml", ".atom.xml")):
            got = di.parse_feed(text, source_id=sid, observed_at=observed_at)
        elif n.endswith(".sitemap.xml"):
            got = di.sitemap_signals(di.parse_sitemap(text, source_id=sid, observed_at=observed_at), source_id=sid, observed_at=observed_at)
        elif n.endswith(".jsonld.html"):
            got = di.parse_jsonld(text, source_id=sid, observed_at=observed_at)
        elif n.endswith(".list.html"):
            got = di.parse_product_list(text, source_id=sid, observed_at=observed_at)
        elif n.endswith(".csv"):
            got = di.parse_csv(text, source_id=sid, observed_at=observed_at)
        elif n == "urls.txt":
            got = di.from_manual_urls([ln.strip() for ln in text.splitlines() if ln.strip()], source_id=sid, observed_at=observed_at)
        else:
            continue
        per[f.name] = len(got)
        sig += got
    return sig, per


def run(now, *, samples: Path | None, permissions, manual_csv: Path | None = None, root: Path = ROOT) -> dict:
    import yaml

    from src.market import manual_entry as me
    from src.market import market_pipeline as mp
    from src.market import product_discovery as pd
    from src.models.beginner_deal import DEFAULT_COSTS
    products = (yaml.safe_load((root / "config" / "products.yaml").read_text(encoding="utf-8")) or {}).get("products") or []
    idx = pd.master_index(products)
    signals, per = load_signals(samples, now.isoformat(timespec="seconds")) if samples else ([], {})
    bb, rt, manual = [], [], {"rows": 0, "rejected": [], "skipped": []}
    if manual_csv is not None and manual_csv.exists():
        m = me.parse(manual_csv.read_text(encoding="utf-8"), now)
        o = me.to_observations(m["rows"], now)
        bb, rt = o["buyback"], o["retail"]
        manual = {"rows": len(m["rows"]), "rejected": m["rejected"], "skipped": o["skipped"]}
    res = mp.run(signals, idx=idx, buyback_obs=bb, retail_obs=rt, cost_defaults=DEFAULT_COSTS, now=now, permissions=permissions,
                 source_kinds={s: "feed" for s in {x.get("source_id") for x in signals}})
    res["data_origin"] = "sample" if samples else "none"
    from src.market import format_status as fs
    res["input"] = {"signals": len(signals), "per_file": per, "manual": manual, "format_status": fs.status(root)}
    return res


def main(argv=None) -> int:
    from src.tcg.models import now_jst
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples")
    ap.add_argument("--manual-csv")
    ap.add_argument("--out", default=str(ROOT / ".private" / "discovery" / "market_pipeline.json"))
    ap.add_argument("--now", help="現在時刻（ISO・時刻つき）。--samples のときだけ（オフライン）")
    ap.add_argument("--ledger-file", help="公開許可台帳のファイル。--samples のときだけ（オフライン）")
    ap.add_argument("--root", help="商品マスターと仕入れ可否の台帳を読む場所。--samples のときだけ（オフライン）")
    a = ap.parse_args(argv)
    if not a.samples and (a.now or a.ledger_file or a.root):
        ap.error("--now / --ledger-file / --root は --samples のときだけ使える（実運用の入口では差し替えない）")
    from src.market import permissions as perm
    from src.market import publication_guard as pg
    now = now_jst()
    root = ROOT
    if a.now:
        now = datetime.fromisoformat(a.now)
        if now.tzinfo is None:
            ap.error("--now は時刻つき（タイムゾーンつき）で指定する")
    if a.root:
        root = Path(a.root)
    # 本番の入口: 許可は台帳だけで決める（テスト用の許可設定は使えない。台帳に無い取得元の信号・観測は使わない）
    ledger = pg.load_ledger(Path(a.ledger_file)) if a.ledger_file else pg.load_ledger()
    permissions = perm.Permissions.from_ledger(ledger, now, perm.load_registry(root))
    res = run(now, samples=Path(a.samples) if a.samples else None, manual_csv=Path(a.manual_csv) if a.manual_csv else None, permissions=permissions, root=root)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    c = Counter(x["status"] for x in res["candidates"])
    print(f"[discover_market] 信号 {res['input']['signals']} → 候補 {len(res['candidates'])} 件 {dict(c)} / 重複除外 {res['duplicates_removed']} / origin={res['data_origin']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
