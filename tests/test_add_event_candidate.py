"""PCO の告知の候補を人が追加する（add-event-candidate）と、同じ告知の複数の商品の登録（--spec）のテスト。

告知 ID 20261127（12月1日〜7日の抽選。3商品）をテスト用の題材にする。時刻は受付期間中（2026-12-03 12:00 JST）に固定し、
実際の候補台帳・本番の CSV は変えない（一時のフォルダだけに書く）。ネットワークには出ない。
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path

import pytest

from src.discovery import register as rg
from src.discovery import store as st
from src.tcg.models import JST

ROOT = Path(__file__).resolve().parent.parent
REAL_LEDGER = ROOT / "exports" / "discovery" / "event_candidates.json"
REAL_CSV = ROOT / "data" / "tcg_verified_lotteries.csv"
REAL_HASH = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (REAL_LEDGER, REAL_CSV)}

URL = "https://www.pokemoncenter-online.com/news/?id=20261127"
TITLE = "12月1日（火）～12月7日（月）ポケモンカードゲーム30周年記念商品の抽選販売について"
NOW_DURING = datetime(2026, 12, 3, 12, 0, tzinfo=JST)      # 受付期間中
NOW_AFTER = datetime(2026, 12, 8, 12, 0, tzinfo=JST)       # 応募終了後

START, END = "2026-12-01T14:00:00+09:00", "2026-12-07T16:59:00+09:00"
ELIG = ("ポケモンセンターオンラインで応募。応募枠は「プレイヤーズクラブ：本人認証済み枠」（当選数の大半）と"
        "「プレイヤーズクラブ：本人未認証枠」の2つで、いずれか1つに応募")
PAY = "本人認証済み枠: クレジットカード・コンビニ決済 / 本人未認証枠: クレジットカード決済のみ"
BOX = "ポケモンカードゲーム MEGA 拡張パック「30th CELEBRATION」BOX"
EEVEE = "ポケモンカードゲーム MEGA「30th CELEBRATION プレミアムデッキセット エーフィ・ブラッキー」"
FUTURE = "ポケモンカードゲーム MEGA「30th CELEBRATION FUTURISTIC BOX」"


def item(product, announce, p_start, p_end, ship):
    return {"product": product, "start": START, "end": END, "winner_announcement_at": announce,
            "purchase_start": p_start, "purchase_end": p_end, "shipping_period": ship, "eligibility": ELIG,
            "payment_method_requirement": PAY}


ITEMS = [
    item(BOX, "2026-12-16T15:00:00+09:00", "2026-12-16T15:00:00+09:00", "2026-12-21T16:59:00+09:00",
         "2027年4月10日（土）～4月25日（日）発送予定"),
    item(EEVEE, "2026-12-16T17:00:00+09:00", "2026-12-16T17:00:00+09:00", "2026-12-21T16:59:00+09:00",
         "2027年1月21日（木）～1月30日（土）発送予定"),
    item(FUTURE, "2026-12-17T15:00:00+09:00", "2026-12-17T15:00:00+09:00", "2026-12-22T16:59:00+09:00",
         "2027年9月15日（水）～9月30日（木）発送予定"),
]


def run_cli(cli, *args):
    from click.testing import CliRunner
    return CliRunner().invoke(cli.cli, list(args))


@pytest.fixture
def env(tmp_path, monkeypatch):
    import src.cli as cli
    from src.tcg.lottery import manual
    led = tmp_path / "led"
    led.mkdir()
    monkeypatch.setenv("DISCOVERY_DIR", str(led))
    csvp = tmp_path / "verified.csv"
    csvp.write_text(REAL_CSV.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(manual, "MANUAL_CSV", csvp)
    monkeypatch.setattr(cli, "_registration_in_sync", lambda *a: (True, ""))      # git の照合は別のテスト
    clock = {"now": NOW_DURING}
    monkeypatch.setattr(cli, "_event_now", lambda: clock["now"])
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"items": ITEMS}, ensure_ascii=False), encoding="utf-8")
    return cli, led / st.EVENT_FILE, csvp, spec, clock


def ledger(path):
    return st.load(path)["candidates"]


def add_and_approve(cli, led_path):
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm").exit_code == 0
    cid = next(iter(ledger(led_path)))
    r = run_cli(cli, "approve-event-candidate", "--candidate-id", cid, "--checked", "schedule",
                "--checked", "official_url")
    assert r.exit_code == 0, r.output
    return cid


def rows_of(csvp):
    return list(csv.DictReader(io.StringIO(csvp.read_text(encoding="utf-8"))))


def register(cli, cid, spec, *extra):
    return run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--spec", str(spec),
                   "--official-page-checked", *extra)


# ── 告知の候補の追加 ────────────────────────────────────────────────────────

def test_add_dry_run_writes_nothing_then_confirm_adds_review_required(env):
    cli, led, csvp, _spec, _clock = env
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE)
    assert r.exit_code == 0 and "見込みだけ" in r.output and not led.exists()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--dry-run")
    assert r.exit_code == 0 and not led.exists()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm")
    assert r.exit_code == 0, r.output
    cands = ledger(led)
    assert len(cands) == 1
    cid, rec = next(iter(cands.items()))
    assert rec["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED
    assert rec["official_url"] == URL and rec["title"] == TITLE and rec["source"] == "POKEMON_CENTER_ONLINE"
    assert rec["application_start"] is None and rec["application_end"] is None          # 日程を補わない
    assert rec["product_code"] == "" and rec["discovered_via"] == "operator_add"
    assert cid.startswith("tcg-ann-")
    from src.discovery.tcg import announcement_candidate_id
    assert cid == announcement_candidate_id("POKEMON_CENTER_ONLINE", URL, "LOTTERY")   # 発見エンジンと同じ ID
    assert rows_of(csvp) == list(csv.DictReader(io.StringIO(REAL_CSV.read_text(encoding="utf-8"))))   # CSV に自動登録しない
    # 自動承認しない: 承認していない候補は登録できない（下のテストでも確かめる）
    assert "review" not in rec


def test_discovery_engine_and_operator_share_the_same_candidate_id():
    """発見エンジンが後から同じ告知を見つけても、別の候補を作らない（upsert が同じ ID に重なる）。"""
    s = st.empty()
    plan = rg.plan_announcement(URL, TITLE, s, now=NOW_DURING)
    s["candidates"][plan["candidate_id"]] = plan["record"]
    from src.discovery.tcg import announcement_candidate_id
    cid = announcement_candidate_id("POKEMON_CENTER_ONLINE", URL, "LOTTERY")
    st.upsert(s, cid, {"title": "発見エンジンが読んだタイトル"}, status=st.ANNOUNCEMENT_REVIEW_REQUIRED, now=NOW_AFTER,
              reasons=["schedule_not_available"])
    assert list(s["candidates"]) == [cid]


def test_adding_same_url_again_never_duplicates_or_overwrites_decisions(env):
    cli, led, _csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    before = led.read_bytes()
    for title in (TITLE, "別のタイトル"):
        r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", title, "--confirm")
        assert r.exit_code == 0 and "すでに台帳にあります" in r.output and "APPROVED" in r.output
        assert led.read_bytes() == before                                              # 承認の状態も書き換えない
    assert len(ledger(led)) == 1 and ledger(led)[cid]["status"] == st.APPROVED
    # 登録済み・却下のあとも同じ
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    after_reg = led.read_bytes()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm")
    assert r.exit_code == 0 and led.read_bytes() == after_reg
    assert ledger(led)[cid]["status"] == st.REGISTERED
    s = st.load(led)
    s["candidates"][cid]["status"] = st.REJECTED
    st.save(led, s)
    rejected = led.read_bytes()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm")
    assert r.exit_code == 0 and led.read_bytes() == rejected


@pytest.mark.parametrize("url", [
    "http://www.pokemoncenter-online.com/news/?id=20261127",
    "https://www.pokemoncenter-online.com/news/?id=20261127&x=1",
    "https://www.pokemoncenter-online.com/news/?id=20261127#top",
    "https://www.pokemoncenter-online.com/news/?id=2026112",
    "https://www.pokemoncenter-online.com/news/?id=abc",
    "https://www.pokemoncenter-online.com/news/",
    "https://www.pokemoncenter-online.com/lottery/?id=20261127",
    "https://pokemoncenter-online.com/news/?id=20261127",
    "https://www.pokemoncenter-online.com.evil.example/news/?id=20261127",
    "https://example.com/news/?id=20261127",
    "https://www.pokemon-card.com/info/005557.html",
    "https://x.com/pokemoncenterPR/status/1",
    "x https://www.pokemoncenter-online.com/news/?id=20261127",
    " ",
])
def test_invalid_urls_are_rejected_and_ledger_unchanged(env, url):
    cli, led, _csvp, _spec, _clock = env
    for flag in ("--dry-run", "--confirm"):
        r = run_cli(cli, "add-event-candidate", "--url", url, "--title", TITLE, flag)
        assert r.exit_code == 1 and "url_not_pco_news" in r.output
    assert not led.exists()


def test_surrounding_whitespace_from_copy_paste_is_stripped_not_stored(env):
    cli, led, *_ = env
    r = run_cli(cli, "add-event-candidate", "--url", f" {URL}\n", "--title", f"  {TITLE}  ", "--confirm")
    assert r.exit_code == 0, r.output
    rec = next(iter(ledger(led).values()))
    assert rec["official_url"] == URL and rec["title"] == TITLE


def test_empty_title_rejected_and_valid_suffixed_id_accepted(env):
    cli, led, *_ = env
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", "  ", "--confirm").exit_code == 1
    assert not led.exists()
    ok = "https://www.pokemoncenter-online.com/news/?id=20260821_2"                  # 同じ日の2件目の形
    assert run_cli(cli, "add-event-candidate", "--url", ok, "--title", TITLE, "--confirm").exit_code == 0


# ── 登録: 未承認・終了後・複数商品 ─────────────────────────────────────────────

def test_unapproved_candidate_cannot_be_registered(env):
    cli, led, csvp, spec, _clock = env
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm").exit_code == 0
    cid = next(iter(ledger(led)))
    before = csvp.read_bytes()
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "not_approved:ANNOUNCEMENT_REVIEW_REQUIRED" in r.output
    assert csvp.read_bytes() == before and ledger(led)[cid]["status"] == st.ANNOUNCEMENT_REVIEW_REQUIRED
    # 承認しても schedule と official_url を確かめた記録が無ければ登録できない
    assert run_cli(cli, "approve-event-candidate", "--candidate-id", cid, "--checked", "official_url").exit_code == 0
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "approval_without_schedule_check" in r.output and csvp.read_bytes() == before


def test_three_products_registered_together_from_one_announcement(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    before = csvp.read_bytes()
    r = register(cli, cid, spec)                                                       # 既定は dry-run
    assert r.exit_code == 0 and "見込みだけ" in r.output and "登録案: 3件" in r.output
    assert csvp.read_bytes() == before and ledger(led)[cid]["status"] == st.APPROVED
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 0, r.output
    new = rows_of(csvp)[-3:]
    assert len(rows_of(csvp)) == len(list(csv.DictReader(io.StringIO(before.decode())))) + 3
    assert [r["product"] for r in new] == [BOX, EEVEE, FUTURE]
    for row, it in zip(new, ITEMS):
        assert row["source_url"] == URL and row["retailer"] == "POKEMON_CENTER_ONLINE" and row["event_type"] == "LOTTERY"
        assert row["application_start"] == START and row["application_end"] == END     # 同じ告知・同じ受付開始
        assert row["human_confirmed"] == "true"
        assert row["winner_announcement_at"] == it["winner_announcement_at"]
        assert row["purchase_start"] == it["purchase_start"] and row["purchase_end"] == it["purchase_end"]
        assert row["shipping_period"] == it["shipping_period"]
        assert "本人認証済み枠" in row["eligibility"] and "本人未認証枠" in row["eligibility"]   # 応募枠の違いを保つ
        assert row["payment_method_requirement"] == PAY
        # 公式で確かめられなかった値は推測しない（空のまま）
        for blank in ("retail_price", "membership_required", "app_required", "identity_verification_required",
                      "purchase_history_required", "entry_url"):
            assert row[blank] == "", blank
    rec = ledger(led)[cid]
    assert rec["status"] == st.REGISTERED and rec["registered_to"] == rg.EVENT_TARGET
    assert len(rec["registered_ids"]) == 3 and rec["registered_id"] == rec["registered_ids"][0]
    assert len(set(rec["registered_ids"])) == 3                                        # 登録 ID に商品が含まれる
    # 読み込み側で3件とも有効なイベントになる
    from src.tcg.lottery import manual
    events, errors = manual.load_manual_lotteries(csvp)
    assert errors == []
    mine = [e for e in events if e["source_url"] == URL]
    assert len(mine) == 3 and {e["product_name"] for e in mine} == {BOX, EEVEE, FUTURE}


def test_same_product_cannot_be_registered_twice_but_other_products_can(env):
    cli, led, csvp, spec, tmp = env[0], env[1], env[2], env[3], env[4]
    cid = add_and_approve(cli, led)
    assert register(cli, cid, spec, "--confirm").exit_code == 0
    after = csvp.read_bytes()
    ledger_after = led.read_bytes()
    r = register(cli, cid, spec, "--confirm")                                          # 同じ3商品をもう一度
    assert r.exit_code == 1 and r.output.count("duplicate_event") >= 3
    assert csvp.read_bytes() == after and led.read_bytes() == ledger_after
    for it in ITEMS:                                                                   # 1商品ずつでも拒否
        r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--product", it["product"], "--start",
                    START, "--end", END, "--official-page-checked", "--confirm")
        assert r.exit_code == 1 and "duplicate_event" in r.output
    assert csvp.read_bytes() == after
    # 同じ告知・同じ受付開始でも、別の商品（4商品目）は同じ候補から登録できる
    fourth = {"product": "ポケモンカードゲーム MEGA「30th CELEBRATION テスト用の別商品」", "start": START, "end": END}
    fourth_spec = tmp if False else spec.parent / "fourth.json"
    fourth_spec.write_text(json.dumps([fourth], ensure_ascii=False), encoding="utf-8")
    r = register(cli, cid, fourth_spec, "--confirm")
    assert r.exit_code == 0, r.output
    assert len(rows_of(csvp)) == len(list(csv.DictReader(io.StringIO(after.decode())))) + 1
    rec = ledger(led)[cid]
    assert rec["status"] == st.REGISTERED and len(rec["registered_ids"]) == 4
    assert rec["registered_id"] == rec["registered_ids"][0]                            # 最初の登録 ID は変わらない


def test_batch_with_one_duplicate_writes_nothing_even_for_new_products(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    first = spec.parent / "first.json"
    first.write_text(json.dumps([ITEMS[0]], ensure_ascii=False), encoding="utf-8")
    assert register(cli, cid, first, "--confirm").exit_code == 0
    n_rows, ledger_bytes = csvp.read_bytes(), led.read_bytes()
    r = register(cli, cid, spec, "--confirm")           # BOX は登録済み、EEVEE・FUTURE は新しい
    assert r.exit_code == 1 and "1件目" in r.output and "duplicate_event" in r.output
    assert csvp.read_bytes() == n_rows and led.read_bytes() == ledger_bytes              # 新しい2商品も書かない


def test_duplicate_inside_one_request_is_rejected(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    dup = spec.parent / "dup.json"
    dup.write_text(json.dumps([ITEMS[0], dict(ITEMS[0])], ensure_ascii=False), encoding="utf-8")
    before = csvp.read_bytes()
    r = register(cli, cid, dup, "--confirm")
    assert r.exit_code == 1 and "duplicate_event" in r.output and csvp.read_bytes() == before


def test_registration_after_application_closed_is_rejected(env):
    cli, led, csvp, spec, clock = env
    cid = add_and_approve(cli, led)
    clock["now"] = NOW_AFTER
    before, lb = csvp.read_bytes(), led.read_bytes()
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and r.output.count("schedule_already_ended") == 3
    assert csvp.read_bytes() == before and led.read_bytes() == lb


@pytest.mark.parametrize("mutate,why", [
    (lambda i: i[2].update(start="2026-12-01T14:00:00"), "schedule_required_iso8601_with_tz"),
    (lambda i: i[2].update(winner_announcement_at="2026-12-17 15:00"), "time_required_iso8601_jst:winner_announcement_at"),
    (lambda i: i[2].update(purchase_end="2026-12-17T00:00:00+09:00"), "purchase_end_before_purchase_start"),
    (lambda i: i[2].update(membership_required="yes"), "bool_required_true_false:membership_required"),
    (lambda i: i[2].update(entry_url="https://blog.example.com/x"), "entry_url_not_official"),
    (lambda i: i[2].update(retail_price="高い"), "retail_price_not_number"),
    (lambda i: i[2].update(unknown_column="x"), "unknown_field:unknown_column"),
    (lambda i: i[2].update(end="2026-11-30T16:59:00+09:00"), "schedule_end_before_start"),
    (lambda i: i[2].pop("end"), "missing_field:end"),
])
def test_one_bad_item_blocks_the_whole_batch_and_names_it(env, mutate, why):
    cli, led, csvp, _spec, _clock = env
    cid = add_and_approve(cli, led)
    items = copy.deepcopy(ITEMS)
    mutate(items)
    bad = _spec.parent / "bad.json"
    bad.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    before, lb = csvp.read_bytes(), led.read_bytes()
    r = register(cli, cid, bad, "--confirm")
    assert r.exit_code == 1 and why in r.output and "3件目" in r.output and FUTURE in r.output
    assert csvp.read_bytes() == before and led.read_bytes() == lb                        # 先の2商品も書かない
    assert ledger(led)[cid]["status"] == st.APPROVED


def test_failure_while_writing_leaves_csv_and_ledger_untouched(env, monkeypatch):
    import src.utils.atomic_write as aw
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    before, lb = csvp.read_bytes(), led.read_bytes()

    def boom(path, text, *a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(aw, "write_text_atomic", boom)
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "元のままです" in r.output
    assert csvp.read_bytes() == before and led.read_bytes() == lb                        # 1行も書かれていない


def test_failure_saving_ledger_restores_csv(env, monkeypatch):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    before = csvp.read_bytes()

    def boom(path, store):
        raise OSError("ledger write failed")
    monkeypatch.setattr(st, "save", boom)
    r = register(cli, cid, spec, "--confirm")
    assert r.exit_code == 1 and "正本は元に戻しました" in r.output
    assert csvp.read_bytes() == before                                                   # 3行とも戻る


def test_spec_and_single_options_cannot_be_mixed_and_one_is_required(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--spec", str(spec), "--product", BOX,
                "--official-page-checked", "--confirm")
    assert r.exit_code == 1 and "同時に使えません" in r.output
    r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--product", BOX, "--official-page-checked")
    assert r.exit_code == 1 and "そろえるか" in r.output
    r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--spec", str(spec.parent / "none.json"),
                "--official-page-checked")
    assert r.exit_code == 1 and "読めません" in r.output


def test_official_page_check_flag_is_required(env):
    cli, led, csvp, spec, _clock = env
    cid = add_and_approve(cli, led)
    before = csvp.read_bytes()
    r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--spec", str(spec), "--confirm")
    assert r.exit_code == 1 and "official_page_not_checked" in r.output and csvp.read_bytes() == before


# ── 既存の単一商品の登録・互換 ───────────────────────────────────────────────

def test_existing_single_product_registration_still_works_and_keeps_the_old_shape(env):
    cli, led, csvp, _spec, _clock = env
    cid = add_and_approve(cli, led)
    r = run_cli(cli, "register-event-candidate", "--candidate-id", cid, "--product", BOX, "--start", START,
                "--end", END, "--official-page-checked", "--confirm")
    assert r.exit_code == 0, r.output
    new = rows_of(csvp)[-1]
    assert new["product"] == BOX and new["source_url"] == URL and new["human_confirmed"] == "true"
    for col in ("winner_announcement_at", "purchase_start", "purchase_end", "eligibility"):
        assert new[col] == ""                                                            # 渡していない列は推測しない
    rec = ledger(led)[cid]
    assert rec["status"] == st.REGISTERED and "registered_ids" not in rec                # 1件だけは従来の形
    assert rec["registered_id"].startswith(f"POKEMON_CENTER_ONLINE|{URL}|{START}")


def test_plan_event_dedupe_rules_by_product_url_and_start():
    rec = dict(status=st.APPROVED, candidate_id="tcg-ann-x", source="POKEMON_CENTER_ONLINE", kind="LOTTERY",
               tcg="POKEMON", official_url=URL,
               review={"decision": st.APPROVED, "evidence_checked": ["schedule", "official_url"]})
    text = ""
    base = dict(official_page_checked=True, now=NOW_DURING)
    p1 = rg.plan_event(rec, text, product=BOX, start=START, end=END, **base)
    assert p1["errors"] == []
    # 同じ告知・同じ開始でも別商品は登録できる
    p2 = rg.plan_event(rec, p1["new_text"], product=EEVEE, start=START, end=END, **base)
    assert p2["errors"] == []
    # 表記の揺れ（全角・空白・大文字小文字）があっても同一商品は拒否
    p3 = rg.plan_event(rec, p1["new_text"], product=BOX.replace(" ", "　").lower(), start=START, end=END, **base)
    assert "duplicate_event" in p3["errors"]
    # 同じ告知の同一商品は、開始が違っても拒否（延期・訂正は CSV の既存行を直す）
    p4 = rg.plan_event(rec, p1["new_text"], product=BOX, start="2026-12-02T14:00:00+09:00", end=END, **base)
    assert "duplicate_event" in p4["errors"]
    # 自動で集めた抽選（同じ店・同じ商品・同じ開始）とも重ねない。別の商品なら重ならない
    collected = [{"retailer": "POKEMON_CENTER_ONLINE", "source_url": URL, "product_name": BOX,
                  "application_start": START}]
    assert "duplicate_event" in rg.plan_event(rec, "", product=BOX, start=START, end=END, existing_events=collected,
                                              **base)["errors"]
    assert rg.plan_event(rec, "", product=FUTURE, start=START, end=END, existing_events=collected,
                         **base)["errors"] == []
    # 登録 ID は商品ごとに違い、最初の2区切り（店|URL）は従来どおり（照合の互換）
    assert p1["registered_id"] != p2["registered_id"]
    assert p1["registered_id"].split("|")[:2] == p2["registered_id"].split("|")[:2] == ["POKEMON_CENTER_ONLINE", URL]


def test_legacy_three_part_registered_id_and_reconcile_still_match():
    s = st.empty()
    legacy = f"POKEMON_CENTER_ONLINE|{URL}|{START}"
    multi = [f"POKEMON_CENTER_ONLINE|{URL}|{START}|{k}" for k in ("a", "b", "c")]
    s["candidates"]["old"] = {"status": st.REGISTERED, "registered_id": legacy}
    s["candidates"]["new"] = {"status": st.REGISTERED, "registered_id": multi[0], "registered_ids": multi}
    key = lambda r: "|".join(str(r.get("registered_id") or "").split("|")[:2])         # noqa: E731
    assert st.reconcile_registered(s, {f"POKEMON_CENTER_ONLINE|{URL}"}, now=NOW_DURING,
                                   reopen_status=st.ANNOUNCEMENT_REVIEW_REQUIRED, key=key) == 0


def test_second_registration_for_the_same_candidate_passes_the_sync_check():
    """承認だけの main の台帳と、1回目の登録を手元で済ませた台帳は、同じ候補の登録の項目だけの違いとして通る。"""
    main = st.empty()
    plan = rg.plan_announcement(URL, TITLE, main, now=NOW_DURING)
    cid = plan["candidate_id"]
    main["candidates"][cid] = dict(plan["record"], status=st.APPROVED,
                                   review={"decision": st.APPROVED, "evidence_checked": ["schedule", "official_url"]})
    local = copy.deepcopy(main)
    st.mark_registered(local, cid, now=NOW_DURING, target=rg.EVENT_TARGET, registered_id="r|u|s|p1")
    assert rg.ledgers_match_except(main, local, cid) is True
    other = copy.deepcopy(local)
    other["candidates"]["tcg-ann-zzz"] = {"status": st.APPROVED}                          # ほかの候補の違いは通さない
    assert rg.ledgers_match_except(main, other, cid) is False


def test_real_ledger_and_csv_are_never_touched():
    for p, h in REAL_HASH.items():
        assert hashlib.sha256(p.read_bytes()).hexdigest() == h, p
    assert "20261127" not in REAL_LEDGER.read_text(encoding="utf-8")
    assert "20261127" not in REAL_CSV.read_text(encoding="utf-8")


# ── 監査の指摘（PR #6）: 種類違いの同じ告知・--spec の要素の型 ──────────────────────

def test_same_url_with_other_kind_does_not_create_a_second_candidate(env):
    """LOTTERY で追加した URL を PREORDER で再追加しても、候補は増えず既存の ID・状態・履歴は変わらない。"""
    cli, led, _csvp, spec, _clock = env
    cid = add_and_approve(cli, led)                       # LOTTERY で追加して承認
    before = led.read_bytes()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--kind", "PREORDER", "--confirm")
    assert r.exit_code == 0 and "すでに台帳にあります" in r.output and cid in r.output
    assert led.read_bytes() == before                                                  # 状態・履歴とも書き換えない
    assert list(ledger(led)) == [cid] and ledger(led)[cid]["kind"] == "LOTTERY"
    assert ledger(led)[cid]["status"] == st.APPROVED and ledger(led)[cid]["decisions"]
    # dry-run でも同じ（新しい候補を作る見込みを出さない）
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--kind", "PREORDER")
    assert "すでに台帳にあります" in r.output and "追加する候補" not in r.output


def test_other_kind_is_also_blocked_at_confirm_time_after_a_concurrent_add(env):
    """計画のあとで別に入った候補（種類違い）があるとき、確定（write_announcement）も同じ条件で何もしない。"""
    _cli, led, _csvp, _spec, _clock = env
    store = st.empty() if hasattr(st, "empty") else {"candidates": {}}
    plan = rg.plan_announcement(URL, TITLE, store, now=NOW_DURING, kind="PREORDER")
    assert plan["action"] == "add"
    other = rg.plan_announcement(URL, TITLE, store, now=NOW_DURING, kind="LOTTERY")
    assert rg.write_announcement(led, other) is True                                    # 先に LOTTERY が入る
    before = led.read_bytes()
    assert rg.write_announcement(led, plan) is False                                    # PREORDER の確定は何もしない
    assert led.read_bytes() == before and len(ledger(led)) == 1


def test_different_announcement_urls_still_get_separate_candidates(env):
    cli, led, _csvp, _spec, _clock = env
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--confirm").exit_code == 0
    other = "https://www.pokemoncenter-online.com/news/?id=20261128"
    assert run_cli(cli, "add-event-candidate", "--url", other, "--title", TITLE, "--kind", "PREORDER",
                   "--confirm").exit_code == 0
    assert len(ledger(led)) == 2


@pytest.mark.parametrize("bad", ["商品名の文字列", ["a", "b"], 5, None])
def test_non_object_spec_item_is_rejected_with_its_number_and_nothing_changes(env, bad):
    cli, led, csvp, _spec, _clock = env
    cid = add_and_approve(cli, led)
    items = copy.deepcopy(ITEMS)
    items.insert(1, bad)                                           # 2件目がオブジェクトでない
    p = _spec.parent / "mixed.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    before, lb = csvp.read_bytes(), led.read_bytes()
    r = register(cli, cid, p, "--confirm")
    assert r.exit_code == 1 and "2件目" in r.output and "item_not_object" in r.output
    assert "Traceback" not in r.output and not isinstance(r.exception, (AttributeError, TypeError))
    assert csvp.read_bytes() == before and led.read_bytes() == lb                        # CSV・台帳とも無変更
    assert ledger(led)[cid]["status"] == st.APPROVED
    # dry-run でも同じ番号で止まる
    r = register(cli, cid, p)
    assert r.exit_code == 1 and "2件目" in r.output and "item_not_object" in r.output


# ── 監査の指摘（PR #6 2回目）: 手動追加と自動発見で、PCO の同じ個別告知を1候補にする ──────────────

def _auto_world(tmp_path, kind="LOTTERY"):
    """自動発見の入力（PCO の個別告知。日程は本文に無い）。"""
    from tests.test_phase27_discovery import NOW as AUTO_NOW, tcg_world
    an = {"title": TITLE, "retailer": "POKEMON_CENTER_ONLINE", "source_url": URL, "tcg": "POKEMON",
          "published_at": "2026-11-27T00:00:00+09:00"}
    return tcg_world(tmp_path, announcements=[an]), AUTO_NOW


def test_manual_preorder_then_auto_lottery_stays_one_candidate(env, tmp_path):
    from src.discovery import tcg
    cli, led, _csvp, _spec, _clock = env
    assert run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--kind", "PREORDER",
                   "--confirm").exit_code == 0
    cid = next(iter(ledger(led)))
    assert run_cli(cli, "approve-event-candidate", "--candidate-id", cid, "--checked", "schedule",
                   "--checked", "official_url").exit_code == 0
    before = copy.deepcopy(ledger(led)[cid])
    d, now = _auto_world(tmp_path)
    rep = tcg.run(d, led.parent, now=now)                                # 自動発見は LOTTERY として見つける
    cands = ledger(led)
    assert list(cands) == [cid]                                           # 候補は1つのまま
    got = cands[cid]
    assert got["kind"] == "PREORDER" and got["status"] == st.APPROVED     # 既存の種類・状態を変えない
    assert got["decisions"] == before["decisions"] and got["title"] == before["title"]
    assert got["candidate_id"] == cid and got["discovered_at"] == before["discovered_at"]
    assert rep["review_required"] == 0                                    # 新しい確認待ちとして数えない


def test_auto_lottery_then_manual_preorder_stays_one_candidate(env, tmp_path):
    from src.discovery import tcg
    cli, led, _csvp, _spec, _clock = env
    d, now = _auto_world(tmp_path)
    tcg.run(d, led.parent, now=now)
    (cid,) = ledger(led)
    assert ledger(led)[cid]["kind"] == "LOTTERY"
    before = led.read_bytes()
    r = run_cli(cli, "add-event-candidate", "--url", URL, "--title", TITLE, "--kind", "PREORDER", "--confirm")
    assert r.exit_code == 0 and "すでに台帳にあります" in r.output and cid in r.output
    assert led.read_bytes() == before and list(ledger(led)) == [cid]
    # もう一度自動発見しても増えない
    tcg.run(d, led.parent, now=now)
    assert list(ledger(led)) == [cid]


def test_non_pco_candidates_keep_current_behavior(env, tmp_path):
    """PCO 以外は、同じ URL でも種類が違えば従来どおり別の候補（ID の式だけで決まる）。"""
    from src.discovery import tcg
    _cli, led, *_ = env
    other = "https://www.example-store.co.jp/news/?id=20261127"
    assert tcg.find_pco_announcement({}, "BICCAMERA", other) is None
    s = st.empty()
    a = tcg.announcement_candidate_id("BICCAMERA", other, "LOTTERY")
    b = tcg.announcement_candidate_id("BICCAMERA", other, "PREORDER")
    assert a != b
    st.upsert(s, a, {"source": "BICCAMERA", "kind": "LOTTERY", "official_url": other}, status=st.ANNOUNCEMENT_REVIEW_REQUIRED,
              now=NOW_DURING)
    assert tcg.find_pco_announcement(s["candidates"], "BICCAMERA", other) is None
    # PCO でも個別告知でない URL（トップなど）は対象外
    assert not tcg.is_pco_news_url("https://www.pokemoncenter-online.com/")
    assert tcg.is_pco_news_url(URL)
