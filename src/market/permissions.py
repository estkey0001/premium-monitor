# -*- coding: utf-8 -*-
"""取得元の許可（取得・内部利用・保存）と、転売目的の仕入れ可否の判定を 1 つにまとめる。

**既定値で許可しない。** 呼び出し側は必ず Permissions を明示して渡す（`lambda s: True` のような既定値は持たない）。
- 本番: `Permissions.from_ledger(ledger, now, registry)`。台帳に無い・失効・未承認の取得元は許可しない。
- 何も許可しない: `Permissions.deny_all()`。
- テスト用の合成データ向けの許可は `synthetic_permissions.synthetic(...)`（pytest の外では作れない。本番の入口はこのモジュールを import しない）。

転売目的の仕入れ可否は 3 値（OK / NG / UNKNOWN）。**OK は、人が確認した根拠のある経路だけ**（config/resale_sourcing.yaml の status: OK）。
UNKNOWN は「可」ではない。調査候補には残せるが、実行可能な候補・仕入れ通知には使わない。
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

OK, NG, UNKNOWN = "OK", "NG", "UNKNOWN"
# 規約の再調査（2026-12-17）で NG・UNKNOWN と確認済みの経路。OK は config/resale_sourcing.yaml に人が根拠つきで足したものだけ
BUILTIN_RESALE = {"store.canon.jp": NG, "sony.jp": NG, "store.sony.jp": NG, "nij.nikon.com": UNKNOWN}


def _host(url) -> str:
    try:
        h = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def load_registry(root: Path | None = None) -> dict:
    """{ドメイン: {status, evidence_url, checked_on}}。OK は evidence_url と checked_on が揃っているものだけ（根拠の無い OK は UNKNOWN に落とす）。"""
    reg = {d: {"status": s, "evidence_url": "", "checked_on": ""} for d, s in BUILTIN_RESALE.items()}
    if root is not None:
        p = Path(root) / "config" / "resale_sourcing.yaml"
        if p.exists():
            import yaml
            for e in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("routes") or []:
                d, st = str(e.get("domain") or "").lower(), str(e.get("status") or UNKNOWN).upper()
                if not d or st not in (OK, NG, UNKNOWN):
                    continue
                if st == OK and not (e.get("evidence_url") and e.get("checked_on")):
                    st = UNKNOWN
                if reg.get(d, {}).get("status") == NG and st != NG:
                    continue                                   # NG は設定ファイルで OK に上書きしない（人が規約を再確認して設定を直す）
                reg[d] = {"status": st, "evidence_url": str(e.get("evidence_url") or ""), "checked_on": str(e.get("checked_on") or "")}
    return reg


def resale_for_url(url_or_domain: str, registry: dict | None = None) -> str:
    """購入経路の URL（またはドメイン）の転売仕入れ可否。台帳（registry）が NG なら NG、OK は台帳に根拠つきで載っているものだけ。それ以外は UNKNOWN。"""
    reg = {d: {"status": s} for d, s in BUILTIN_RESALE.items()}      # 組み込みの NG は、台帳があっても外せない
    for d, e in (registry or {}).items():
        if reg.get(d, {}).get("status") != NG:
            reg[d] = e
    s = str(url_or_domain or "")
    h = _host(s) or s.lower()
    found = None
    for d, e in reg.items():
        if h == d or h.endswith("." + d):
            found = e["status"] if isinstance(e, dict) else e
    return found or UNKNOWN


class Permissions:
    def __init__(self, *, allowed, storable, registry: dict, synthetic: bool = False, label: str = "ledger"):
        self._allowed, self._storable, self.registry = allowed, storable, registry
        self.synthetic, self.label = synthetic, label

    @classmethod
    def from_ledger(cls, ledger, now, registry: dict):
        from src.market import publication_guard as pg
        return cls(allowed=lambda sid: bool(pg.can_use_internally(ledger, sid, now)),
                   storable=lambda sid: bool(pg.can_store(ledger, sid, now)), registry=registry)

    @classmethod
    def deny_all(cls):
        return cls(allowed=lambda sid: False, storable=lambda sid: False, registry=dict(BUILTIN_RESALE), label="deny_all")

    def allowed(self, source_id: str) -> bool:
        return bool(self._allowed(str(source_id or "")))

    def storable(self, source_id: str) -> bool:
        return bool(self._storable(str(source_id or "")))

    def resale(self, obs: dict) -> str:
        """購入経路（観測の url）の転売目的の仕入れ可否。観測自身が resale_ok=False なら NG。True と書いてあっても、
        根拠（resale_evidence_url）と人の確認（human_confirmed）が揃わなければ UNKNOWN。経路の台帳が NG なら、観測が何と言っても NG。"""
        url = obs.get("url") or ""
        h = _host(url)
        reg = None
        for d, e in self.registry.items():
            if h == d or h.endswith("." + d):
                reg = e
        reg_status = reg["status"] if reg else None
        if reg_status == NG or obs.get("resale_ok") is False:
            return NG
        if reg_status == OK:
            return OK
        if obs.get("resale_ok") is True and obs.get("resale_evidence_url") and obs.get("human_confirmed") is True:
            return OK
        return UNKNOWN
