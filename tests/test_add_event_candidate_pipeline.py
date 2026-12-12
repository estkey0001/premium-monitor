"""add-event-candidate / --spec の後半: 抽選データ生成までの通し・CSV からの取り消し・旧形式の互換・deploy-check #863。

告知 ID 20261127 の3商品を一時フォルダの CSV に登録し、通常の抽選パイプラインに通して、商品が別々に出力されること、
CSV から商品が外れたときの台帳の扱い、従来の単一 registered_id との互換を確かめる。実際の台帳・CSV は変えない。
外部サイトにはアクセスしない。
"""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.test_tcg_lottery import fake_net  # noqa: E402,F401  （モックの取得）
from tests.test_pco_coverage import NOW_AFTER as NOW_ALL_ENDED, _run, END, START, URL_1127  # noqa: E402
from tests.test_add_event_candidate import (  # noqa: E402
    BOX, EEVEE, FUTURE, ITEMS, NOW_DURING, TITLE, URL, add_and_approve, ledger, register, rows_of, run_cli,
)
from src.discovery import register as rg  # noqa: E402
from src.discovery import store as st  # noqa: E402
from src.tcg.lottery import manual, pipeline  # noqa: E402

assert URL == URL_1127


@pytest.fixture
def env(tmp_path, monkeypatch):
    import src.cli as cli
    led = tmp_path / "led"
    led.mkdir()
    monkeypatch.setenv("DISCOVERY_DIR", str(led))
    csvp = tmp_path / "verified.csv"
    csvp.write_text((ROOT / "data" / "tcg_verified_lotteries.csv").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(manual, "MANUAL_CSV", csvp)
    monkeypatch.setattr(pipeline, "load_manual_lotteries", lambda: manual.load_manual_lotteries(csvp))
    monkeypatch.setattr(cli, "_registration_in_sync", lambda *a: (True, ""))
    clock = {"now": NOW_DURING}
    monkeypatch.setattr(cli, "_event_now", lambda: clock["now"])
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"items": ITEMS}, ensure_ascii=False), encoding="utf-8")
    return cli, led, csvp, spec, clock


def write_rows(csvp, drop=()):
    """登録した商品の行を CSV から外す（手で消した状態）。"""
    rows = rows_of(csvp)
    fields = list(csv.DictReader(io.StringIO(csvp.read_text(encoding="utf-8"))).fieldnames)
    kept = [r for r in rows if not (r["source_url"] == URL and r["product"] in drop)]
    with open(csvp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(kept)


def reconcile(cli, led, now=NOW_DURING):
    return cli._reconcile_registered(led, st.empty(), st.load(led / st.EVENT_FILE), now)


def reload_and_save(led):
    return st.load(led / st.EVENT_FILE)["candidates"]


# ── 抽選データの生成まで通す ──────────────────────────────────────────────────

def test_three_registered_products_come_out_as_three_separate_lotteries(env, fake_net):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    row, res, _a = _run(fake_net, NOW_DURING)
    mine = [e for e in res["lotteries"] if e.get("retailer") == "POKEMON_CENTER_ONLINE" and e.get("application_end") == END]
    assert len(mine) == 3
    assert {e["product_name"] for e in mine} == {BOX, EEVEE, FUTURE}                     # 商品が別々に出る
    assert len({e["lottery_id"] for e in mine}) == 3
    by = {e["product_name"]: e for e in mine}
    assert by[BOX]["purchase_end"].startswith("2026-12-21T16:59") and by[FUTURE]["purchase_end"].startswith("2026-12-22T16:59")
    assert by[EEVEE]["winner_announcement_at"].startswith("2026-12-16T17:00")            # 商品ごとの日程のまま
    for e in mine:
        assert e["application_start"] == START and e["status"] == "OPEN"
        assert e["source_url"] == URL
        text = " ".join(str(e.get(k) or "") for k in ("eligibility_text", "eligibility", "conditions"))
        assert "本人認証済み枠" in text and "本人未認証枠" in text                       # 応募枠の違いを保つ
    assert row["active_lotteries"] == 3 and row["state"] == "ACTIVE_LOTTERY"
    # 公開用の出力（原文の欄を外す）でも3件のまま
    from src.tcg.lottery.public import public_events
    pub = public_events(mine)
    assert len(pub) == 3 and {e["product_name"] for e in pub} == {BOX, EEVEE, FUTURE}


def test_after_all_periods_end_registered_rows_do_not_turn_into_no_active(env, fake_net):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    row, res, _a = _run(fake_net, NOW_ALL_ENDED)
    assert row["state"] == "SOURCE_UNVERIFIED" and row["active_lotteries"] == 0         # PR #5 の判定は変わらない


# ── CSV から商品を取り消したとき ─────────────────────────────────────────────

def test_removing_only_the_first_product_keeps_the_rest_registered(env, fake_net):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    first_id = ledger(led / st.EVENT_FILE)[cid]["registered_id"]
    write_rows(csvp, drop=(BOX,))
    rep = reconcile(cli, led)
    assert rep["events"] == 0 and rep["events_pruned"] == 1
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.REGISTERED                                                 # 登録済みのまま
    assert len(rec["registered_ids"]) == 2 and first_id not in rec["registered_ids"]      # 外れた商品の登録 ID だけ消える
    assert rec["registered_id"] == rec["registered_ids"][0]                               # 先頭の ID は残っている商品を指す
    assert rec["decisions"][-1]["note"] == "registered_product_removed" and rec["decisions"][-1]["removed"] == [first_id]
    # 残りの2商品は別々に出力され続ける
    _row, res, _a = _run(fake_net, NOW_DURING)
    mine = [e for e in res["lotteries"] if e.get("retailer") == "POKEMON_CENTER_ONLINE" and e.get("application_end") == END]
    assert {e["product_name"] for e in mine} == {EEVEE, FUTURE}
    # 取り消した商品は、同じ候補からもう一度登録できる（候補は登録済みのまま）
    one = spec.parent / "one.json"
    one.write_text(json.dumps([ITEMS[0]], ensure_ascii=False), encoding="utf-8")
    assert register(cli, cid, one, "--confirm").exit_code == 0
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.REGISTERED and len(rec["registered_ids"]) == 3
    assert rows_of(csvp)[-1]["product"] == BOX


def test_removing_all_three_products_reopens_the_candidate(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    ids = list(ledger(led / st.EVENT_FILE)[cid]["registered_ids"])
    write_rows(csvp, drop=(BOX, EEVEE, FUTURE))
    rep = reconcile(cli, led)
    assert rep["events"] == 1 and rep["events_pruned"] == 0
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED and "registered_not_in_canonical" in rec["reasons"]
    for k in ("registered_id", "registered_ids", "registered_at", "registered_to"):
        assert k not in rec                                                              # 古い登録の記録を残さない
    assert rec["decisions"][-1]["removed"] == ids
    # 確認待ちに戻ったので、承認し直さないと登録できない。承認し直せば登録できる（古い ID は引き継がれない）
    before = csvp.read_bytes()
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "not_approved:ANNOUNCEMENT_REVIEW_REQUIRED" in r.output and csvp.read_bytes() == before
    assert run_cli(cli, "approve-event-candidate", "--candidate-id", cid, "--checked", "schedule",
                   "--checked", "official_url").exit_code == 0
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.REGISTERED and len(rec["registered_ids"]) == 3


def test_reconcile_does_nothing_when_csv_is_unreadable_or_untouched(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    before = (led / st.EVENT_FILE).read_bytes()
    assert reconcile(cli, led) == {"products": 0, "events": 0, "events_pruned": 0}      # 全商品が CSV にある
    assert (led / st.EVENT_FILE).read_bytes() == before
    csvp.unlink()                                                                         # CSV が読めない: 全部を戻さない
    assert reconcile(cli, led)["events"] == 0 and (led / st.EVENT_FILE).read_bytes() == before


def test_start_correction_in_csv_does_not_unregister(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    text = csvp.read_text(encoding="utf-8").replace("2026-12-01T14:00:00+09:00", "2026-12-02T14:00:00+09:00")
    csvp.write_text(text, encoding="utf-8")                                               # 延期で開始日時を直した
    assert reconcile(cli, led) == {"products": 0, "events": 0, "events_pruned": 0}
    assert len(reload_and_save(led)[cid]["registered_ids"]) == 3


# ── 旧形式（単一の registered_id）との互換 ──────────────────────────────────

def test_legacy_single_registered_id_is_compatible_with_reconcile_and_registration(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    one = spec.parent / "one.json"
    one.write_text(json.dumps([{"product": BOX, "start": START, "end": END}], ensure_ascii=False), encoding="utf-8")
    assert register(cli, cid, one, "--confirm").exit_code == 0
    # 従来の形の記録（店|URL|開始。商品キーなし・registered_ids なし）にする
    s = st.load(led / st.EVENT_FILE)
    rec = s["candidates"][cid]
    legacy = f"POKEMON_CENTER_ONLINE|{URL}|{START}"
    rec["registered_id"] = legacy
    rec.pop("registered_ids", None)
    st.save(led / st.EVENT_FILE, s)
    assert reconcile(cli, led) == {"products": 0, "events": 0, "events_pruned": 0}      # CSV に店|URL の行がある限り維持
    # 旧形式の候補から2商品目を足せる。registered_id は旧形式のまま残り、全件が registered_ids に入る
    two = spec.parent / "two.json"
    two.write_text(json.dumps([ITEMS[1]], ensure_ascii=False), encoding="utf-8")
    assert register(cli, cid, two, "--confirm").exit_code == 0
    rec = reload_and_save(led)[cid]
    assert rec["registered_id"] == legacy and rec["registered_ids"][0] == legacy and len(rec["registered_ids"]) == 2
    # 旧形式の候補は、その URL の行が全部無くなったときだけ戻る
    write_rows(csvp, drop=(BOX,))
    assert reconcile(cli, led)["events"] == 0                                             # 旧 ID は店|URL で照合: EEVEE が残る
    write_rows(csvp, drop=(EEVEE,))
    assert reconcile(cli, led)["events"] == 1
    assert reload_and_save(led)[cid]["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED


def test_registered_event_id_present_rules():
    rows = [{"retailer": "POKEMON_CENTER_ONLINE", "source_url": URL, "product": BOX}]
    from src.tcg.lottery.schema import product_key
    new = f"POKEMON_CENTER_ONLINE|{URL}|{START}|{product_key(BOX)}"
    assert rg.registered_event_id_present(new, rows) is True
    assert rg.registered_event_id_present(f"POKEMON_CENTER_ONLINE|{URL}|{START}|{product_key(EEVEE)}", rows) is False
    assert rg.registered_event_id_present(f"POKEMON_CENTER_ONLINE|{URL}|{START}", rows) is True        # 旧形式
    assert rg.registered_event_id_present(f"POKEMON_CENTER_ONLINE|{URL}x|{START}", rows) is False
    assert rg.registered_event_id_present("", rows) is False


# ── deploy-check #863: dry-run は書かない・main と照合してから書く・失敗しても整合する ──────────

def tmp_root(tmp_path, cli_text):
    root = tmp_path / "root"
    for rel in (".github/workflows/daily_lp.yml", "config/products.yaml", "src/discovery/register.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, root / rel)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "cli.py").write_text(cli_text, encoding="utf-8")
    return root


def check863(root):
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib
    dc = importlib.import_module("deploy_check")
    return next(r for r in dc._check_phase28_registration(root) if r["check"] == "discovery_registration")


def command_span(cli_text, name):
    i = cli_text.index(f'@cli.command("{name}")')
    return i, cli_text.index("\n@cli.command(", i + 1)


def test_863_passes_on_the_real_sources_and_names_the_new_writer():
    assert check863(ROOT)["level"] == "ok"
    src = (ROOT / "scripts" / "deploy_check.py").read_text(encoding="utf-8")
    assert '"_rg.write_events("' in src and '"_rg.write_event("' not in src             # 新しい関数名に追従
    assert "add-event-candidate" in src


@pytest.mark.parametrize("cmd,old,new,why", [
    ("add-event-candidate", "if not write:", "if False:", "add-event-candidate が見込み"),                 # dry-run でも台帳に書く
    ("register-event-candidate", "if not write:", "if False:", "register-event-candidate が見込み"),       # dry-run でも CSV に書く
    ("register-event-candidate", "_registration_in_sync(", "_unchecked(", "main との照合なし"),
])
def test_863_detects_a_command_that_writes_in_dry_run_or_skips_the_sync_check(tmp_path, cmd, old, new, why):
    cli_text = (ROOT / "src" / "cli.py").read_text(encoding="utf-8")
    assert check863(tmp_root(tmp_path, cli_text))["level"] == "ok"                       # 対照（変えなければ通る）
    i, j = command_span(cli_text, cmd)
    mutated = cli_text[:i] + cli_text[i:j].replace(old, new) + cli_text[j:]
    res = check863(tmp_root(tmp_path / "m", mutated))
    assert res["level"] == "error" and why in res["message"]


def test_863_runtime_behaviour_dry_run_writes_nothing_and_failures_stay_consistent(env, monkeypatch):
    """検査の文字列だけでなく、実際の動きでも: dry-run は台帳・CSV を変えず、失敗したら両方とも元のまま。"""
    import src.utils.atomic_write as aw
    cli, led, csvp, spec, _clock = env
    ledger_path = led / st.EVENT_FILE
    # add-event-candidate の dry-run は台帳を作らない
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE).exit_code == 0
    assert not ledger_path.exists()
    cid = add_and_approve(cli, ledger_path)
    csv0, led0 = csvp.read_bytes(), ledger_path.read_bytes()
    assert register(cli, cid, spec).exit_code == 0                                       # dry-run
    assert csvp.read_bytes() == csv0 and ledger_path.read_bytes() == led0
    # CSV の書き込みが失敗: どちらも変わらない
    real_write = aw.write_text_atomic
    monkeypatch.setattr(aw, "write_text_atomic", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert register(cli, cid, spec, "--confirm").exit_code == 1
    assert csvp.read_bytes() == csv0 and ledger_path.read_bytes() == led0
    monkeypatch.setattr(aw, "write_text_atomic", real_write)
    # 台帳の保存が失敗: CSV も元に戻り、候補は承認のまま
    real_save = st.save
    monkeypatch.setattr(st, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("ledger failed")))
    assert register(cli, cid, spec, "--confirm").exit_code == 1
    assert csvp.read_bytes() == csv0 and ledger_path.read_bytes() == led0
    monkeypatch.setattr(st, "save", real_save)
    # main との照合が通らなければ書かない
    monkeypatch.setattr(cli, "_registration_in_sync", lambda *a: (False, "手元の台帳が main と違う"))
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "手元の台帳が main と違う" in r.output and csvp.read_bytes() == csv0


# ── 監査の指摘（PR #6）: 正常な0件の CSV と、読めない・形式不正の CSV を区別する ─────────

HEADER = ",".join(manual.CSV_COLUMNS) + "\n"


def register_one_product_only_in_csv(cli, led, csvp, spec):
    """CSV に他の行が1つも無い状態で、この告知の1商品だけを登録する。"""
    cid = add_and_approve(cli, led / st.EVENT_FILE)
    csvp.write_text(HEADER, encoding="utf-8")                          # 他の行も無い正常なヘッダだけの CSV
    one = spec.parent / "one.json"
    one.write_text(json.dumps([ITEMS[0]], ensure_ascii=False), encoding="utf-8")
    assert register(cli, cid, one, "--confirm").exit_code == 0
    assert len(rows_of(csvp)) == 1
    return cid


def test_cancelling_the_last_product_with_no_other_rows_reopens_the_candidate(env):
    cli, led, csvp, spec, _clock = env
    cid = register_one_product_only_in_csv(cli, led, csvp, spec)
    csvp.write_text(HEADER, encoding="utf-8")                          # 最後の1商品を取り消した（ヘッダだけ。他の行なし）
    rows, state = rg.read_manual_rows(csvp)
    assert (rows, state) == ([], "ok")                                 # 正常な0件として読める
    rep = reconcile(cli, led)
    assert rep["events"] == 1
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED and "registered_not_in_canonical" in rec["reasons"]
    for k in ("registered_id", "registered_ids", "registered_at", "registered_to"):
        assert k not in rec


@pytest.mark.parametrize("kind", ["missing", "empty_file", "bad_encoding", "missing_columns", "ragged_row", "directory"])
def test_missing_unreadable_or_malformed_csv_keeps_registration(env, kind):
    cli, led, csvp, spec, _clock = env
    cid = register_one_product_only_in_csv(cli, led, csvp, spec)
    good = csvp.read_text(encoding="utf-8")
    if kind == "missing":
        csvp.unlink()
        want = "missing"
    elif kind == "empty_file":
        csvp.write_text("", encoding="utf-8")                           # ヘッダも無い
        want = "invalid"
    elif kind == "bad_encoding":
        csvp.write_bytes(b"\xff\xfe\x00bad\x80\x81")
        want = "unreadable"
    elif kind == "missing_columns":
        csvp.write_text("product,retailer\nx,y\n", encoding="utf-8")   # 必須の列が無い
        want = "invalid"
    elif kind == "ragged_row":
        csvp.write_text(good.rstrip("\n") + ",余分な列\n", encoding="utf-8")   # 列が多い行
        want = "invalid"
    else:
        csvp.unlink()
        csvp.mkdir()                                                    # 読めない（ファイルでない）
        want = "unreadable"
    rows, state = rg.read_manual_rows(csvp)
    assert rows is None and state == want
    before = (led / st.EVENT_FILE).read_bytes()
    assert reconcile(cli, led) == {"products": 0, "events": 0, "events_pruned": 0}
    assert (led / st.EVENT_FILE).read_bytes() == before                  # 登録状態・履歴とも維持
    assert reload_and_save(led)[cid]["status"] == st.REGISTERED


def test_reconcile_function_distinguishes_none_from_empty_list():
    now = NOW_DURING
    def store():
        return {"candidates": {"tcg-ann-x": {"status": st.REGISTERED, "registered_id": "R|u|s|k", "reasons": []}}}
    s = store()
    assert rg.reconcile_event_registrations(s, None, now=now, reopen_status=st.ANNOUNCEMENT_REVIEW_REQUIRED) \
        == {"reopened": 0, "pruned": 0} and s == store()                  # None: 何もしない
    s = store()
    assert rg.reconcile_event_registrations(s, [], now=now, reopen_status=st.ANNOUNCEMENT_REVIEW_REQUIRED) \
        == {"reopened": 1, "pruned": 0}                                   # []: 正常な0件。戻す
    assert s["candidates"]["tcg-ann-x"]["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED


def test_unclosed_quote_csv_is_an_error_and_keeps_registration(env):
    """途中の行の引用符が閉じておらず、後ろの商品行が巻き込まれる CSV は読み取り失敗にし、台帳を変えない。"""
    cli, led, csvp, spec, _clock = env
    cid = register_one_product_only_in_csv(cli, led, csvp, spec)
    good = csvp.read_text(encoding="utf-8")
    header, row = good.split("\n", 1)
    broken = header + '\n' + 'POKEMON,別の商品,OTHER,,,,,,,,,,,,,,"引用符が閉じていないメモ,,,,,,,,,,,,\n' + row
    csvp.write_text(broken, encoding="utf-8")
    # 従来の緩い読み方だと、登録した商品行は前の行の一部に巻き込まれて消える（= 誤って確認待ちに戻る）
    loose = list(csv.DictReader(io.StringIO(broken)))
    assert not any(r.get("product") == BOX for r in loose)
    rows, state = rg.read_manual_rows(csvp)
    assert rows is None and state == "unreadable"
    before = (led / st.EVENT_FILE).read_bytes()
    assert reconcile(cli, led) == {"products": 0, "events": 0, "events_pruned": 0}
    assert (led / st.EVENT_FILE).read_bytes() == before                  # 登録ID・状態・履歴とも無変更
    rec = reload_and_save(led)[cid]
    assert rec["status"] == st.REGISTERED and rec["registered_id"] and not any(
        d.get("note") == "registered_not_in_canonical" for d in rec["decisions"])
    # 正常なヘッダだけの CSV では、確認待ちに戻る（読み取り失敗との区別）
    csvp.write_text(HEADER, encoding="utf-8")
    assert reconcile(cli, led)["events"] == 1
    assert reload_and_save(led)[cid]["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED
