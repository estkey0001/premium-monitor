# -*- coding: utf-8 -*-
"""取得元の許可（取得・内部利用・保存）と、転売目的の仕入れ可否の判定を 1 つにまとめる。

**既定値で許可しない。** 呼び出し側は必ず Permissions を明示して渡す（`lambda s: True` のような既定値は持たない）。
- 本番: `Permissions.from_ledger(ledger, now, registry)`。台帳に無い・失効・未承認の取得元は許可しない。
- 何も許可しない: `Permissions.deny_all()`。
- テスト用の合成データ向けの許可は `synthetic_permissions.synthetic(...)`（pytest の外では作れない。本番の入口はこのモジュールを import しない）。

転売目的の仕入れ可否は 3 値（OK / NG / UNKNOWN）。**OK は、人が確認した根拠のある経路だけ**（config/resale_sourcing.yaml の status: OK）。
UNKNOWN は「可」ではない。調査候補には残せるが、実行可能な候補・仕入れ通知には使わない。

**手動入力（CSV）は、許可の根拠にならない。** CSV のチェック欄・確認者名で、台帳（取得元の利用許可・保存許可）や、この仕入れ可否の台帳を上書きしない。
判定は `resale_for_url` の 1 か所だけ（`Permissions.resale` も `reverse_history.resale_status` もここを通る）。
OK と認める条件（すべて）: ① 登録したドメインが販売経路のホストと一致（またはその親）／② 根拠 URL のホストが、登録したドメインと同じ組織のドメイン
／③ 確認日が妥当な日付で、未来でない／④ 有効期限（expires_on）があれば、過ぎていない／⑤ 対象範囲（scope: categories）があれば、商品の分類が含まれる
／⑥ 親ドメインが NG なら、子ドメインの登録では解除できない。1 つでも欠ければ UNKNOWN。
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


def _parse_day(v):
    from datetime import date
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v or "").strip()[:10])
    except ValueError:
        return None


def _same_org(host: str, domain: str) -> bool:
    """根拠 URL のホストが、登録したドメイン（またはその親・子）と同じ組織か。別ドメインの根拠は認めない。"""
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain) or domain.endswith("." + host)


def entry_status(domain: str, entry, now=None, category: str | None = None) -> str:
    """台帳の 1 件の有効な状態。OK は、根拠 URL・確認日・有効期限・対象範囲がそろっているときだけ。"""
    st = str(entry.get("status") if isinstance(entry, dict) else entry or UNKNOWN).upper()
    if st != OK:
        return st if st in (NG, UNKNOWN) else UNKNOWN
    e = entry if isinstance(entry, dict) else {}
    if not _same_org(_host(e.get("evidence_url")), domain):
        return UNKNOWN
    checked = _parse_day(e.get("checked_on"))
    today = (now.date() if now is not None else None)
    if checked is None or (today is not None and checked > today):
        return UNKNOWN                                       # 日付が不正・未来
    if e.get("expires_on") not in (None, ""):
        exp = _parse_day(e.get("expires_on"))
        if exp is None or (today is not None and exp < today):
            return UNKNOWN                                   # 期限が不正・切れ
    cats = e.get("scope_categories") or []
    if cats and (category is None or category not in cats):
        return UNKNOWN                                       # 対象範囲の外・不明
    return OK


def load_registry(root: Path | None = None) -> dict:
    """{ドメイン: {status, evidence_url, checked_on, expires_on, scope_categories}}（元の記載のまま。有効かどうかは判定のときに entry_status で見る）。"""
    reg = {d: {"status": s, "evidence_url": "", "checked_on": ""} for d, s in BUILTIN_RESALE.items()}
    if root is not None:
        p = Path(root) / "config" / "resale_sourcing.yaml"
        if p.exists():
            import yaml
            for e in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("routes") or []:
                d, st = str(e.get("domain") or "").lower(), str(e.get("status") or UNKNOWN).upper()
                if not d or st not in (OK, NG, UNKNOWN):
                    continue
                if reg.get(d, {}).get("status") == NG and st != NG:
                    continue                                   # NG は設定ファイルで OK に上書きしない（人が規約を再確認して設定を直す）
                reg[d] = {"status": st, "evidence_url": str(e.get("evidence_url") or ""), "checked_on": str(e.get("checked_on") or ""),
                          "expires_on": str(e.get("expires_on") or ""), "scope_categories": list(e.get("scope_categories") or [])}
    return reg


def resale_for_url(url_or_domain: str, registry: dict | None = None, now=None, category: str | None = None) -> str:
    """購入経路の URL（またはドメイン）の転売目的の仕入れ可否。**唯一の判定**。親ドメインが NG なら、子ドメインの登録では解除できない。
    OK は entry_status を満たす台帳の件だけ（最も具体的なドメインの件を使う）。それ以外は UNKNOWN。"""
    reg = {d: {"status": s} for d, s in BUILTIN_RESALE.items()}      # 組み込みの NG は、台帳があっても外せない
    for d, e in (registry or {}).items():
        if reg.get(d, {}).get("status") != NG:
            reg[d] = e
    s = str(url_or_domain or "")
    h = _host(s) or s.lower()
    matched = sorted((d for d in reg if h == d or h.endswith("." + d)), key=len)
    if not matched:
        return UNKNOWN
    states = {d: entry_status(d, reg[d], now, category) for d in matched}
    if NG in states.values():
        return NG                                                    # 親（または自分）が NG
    return states[matched[-1]]                                       # 最も具体的なドメインの件


class Permissions:
    def __init__(self, *, allowed, storable, registry: dict, synthetic: bool = False, label: str = "ledger", now=None):
        self._allowed, self._storable, self.registry = allowed, storable, registry
        self.synthetic, self.label, self.now = synthetic, label, now

    @classmethod
    def from_ledger(cls, ledger, now, registry: dict):
        from src.market import publication_guard as pg
        return cls(allowed=lambda sid: bool(pg.can_use_internally(ledger, sid, now)),
                   storable=lambda sid: bool(pg.can_store(ledger, sid, now)), registry=registry, now=now)

    @classmethod
    def deny_all(cls):
        return cls(allowed=lambda sid: False, storable=lambda sid: False, registry=dict(BUILTIN_RESALE), label="deny_all")

    def allowed(self, source_id: str) -> bool:
        return bool(self._allowed(str(source_id or "")))

    def storable(self, source_id: str) -> bool:
        return bool(self._storable(str(source_id or "")))

    def usable(self, source_id: str) -> bool:
        """内部で使い、かつ保存してよい取得元。保存する結果（候補・利益・順位）は、この取得元の行だけから作る。"""
        return self.allowed(source_id) and self.storable(source_id)

    def resale(self, obs: dict, category: str | None = None) -> str:
        """購入経路（観測の url）の仕入れ可否。判定は resale_for_url（台帳）だけ。観測・CSV の resale_ok / resale_evidence_url / human_confirmed は、
        許可を与えない（False と書いてあれば、より安全な側の NG にだけ倒す）。"""
        st = resale_for_url(obs.get("url") or "", self.registry, self.now, category)
        return NG if (st != NG and obs.get("resale_ok") is False) else st
