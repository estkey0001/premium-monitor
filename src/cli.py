"""CLIエントリーポイント。

Phase 1: init-db / seed / list-products / list-sources / test-log-notifier
Phase 2: test-collector / latest-observations / price-history
Phase 3: score-latest / list-alerts / dispatch-alerts / test-discord / test-telegram
Phase 3.5: test-official / official-prices / update-retail-price / scan-new-products
           list-product-candidates / approve-product-candidate / reject-product-candidate
Phase 5: run-once / run-stock-check / run-price-check / run-product-scan
          dispatch-pending / start-scheduler / scheduler-status
Phase 6: generate-posts / list-publish-queue / show-publish-item
          approve-publish-item / reject-publish-item / generate-weekly-report
Phase 7A: scan-category / compare-market / list-market-snapshots
           list-premium-candidates / approve-premium-candidate
Phase 7B-2: list-beginner-candidates / list-advanced-candidates
             compare-market --user-level
Phase 8: validate-data / recalc-market-scores / validate-publish-text
Phase 9A: scan-beginner-deals / list-beginner-deals / compare-buyback
           refresh-buyback-prices / import-buyback-csv
Phase 10: generate-note-report / generate-lp-copy / generate-line-messages
           generate-community-messages / simulate-profit
"""

import importlib
import json
import logging
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

JST = timezone(timedelta(hours=9))

import click
import yaml
from dotenv import load_dotenv

from src.db.database import Database
from src.db.repository import Repository
from src.models.product import ProductModel
from src.models.source import SourceModel, ProductSourceConfigModel
from src.models.alert import AlertModel
from src.notifiers.log_notifier import LogNotifier
from src.notifiers.discord_notifier import DiscordNotifier
from src.notifiers.telegram_notifier import TelegramNotifier
from src.collectors.rate_limiter import RateLimiter

# プロジェクトルート
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# ロギング設定
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("premium_monitor.cli")


# =========================================
# ヘルパー
# =========================================

def _load_yaml(filename: str) -> dict:
    path = PROJECT_ROOT / "config" / filename
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _get_db() -> Database:
    settings = _load_yaml("settings.yaml")
    return Database(db_path=settings["system"]["db_path"])


SOURCE_ALIASES = {
    "kakaku": "src_kakaku", "yodobashi": "src_yodobashi",
    "map_camera": "src_map_camera", "mapcamera": "src_map_camera",
    "biccamera": "src_biccamera", "sofmap": "src_sofmap",
    "janpara": "src_janpara", "iosys": "src_iosys",
    "ebay": "src_ebay", "mercari": "src_mercari", "kitamura": "src_kitamura",
    # 公式ストア
    "ricoh": "src_ricoh_imaging", "ricoh_imaging": "src_ricoh_imaging",
    "fujifilm": "src_fujifilm_official", "fuji": "src_fujifilm_official",
    "apple": "src_apple_jp", "apple_jp": "src_apple_jp",
    "sony": "src_sony_store", "nintendo": "src_nintendo_store",
    "playstation": "src_playstation_official", "ps": "src_playstation_official",
    "canon": "src_canon_official", "nikon": "src_nikon_direct",
}

PRODUCT_ALIASES = {
    # GR IV系（最新・優先）
    "gr4": "prod_gr4", "griv": "prod_gr4",
    "gr4_hdf": "prod_gr4_hdf", "griv_hdf": "prod_gr4_hdf",
    "gr4_mono": "prod_gr4_mono", "griv_mono": "prod_gr4_mono",
    # GR III系（旧モデル）
    "gr3x": "prod_gr3x", "gr3_hdf": "prod_gr3_hdf", "gr3": "prod_gr3",
    # FUJIFILM
    "x100vi": "prod_x100vi",
    # Nikon・Canon（Phase 17: 買取商店のカメラの新品の買取）
    "z8": "prod_z8", "r5ii": "prod_r5ii",
    # iPhone 17
    "iphone17pro256": "prod_iphone17pro_256", "iphone17pro": "prod_iphone17pro_256",
    "iphone17pro512": "prod_iphone17pro_512",
    "iphone17pm256": "prod_iphone17pm_256", "iphone17pm": "prod_iphone17pm_256",
    "iphone17pm512": "prod_iphone17pm_512",
    "iphone17_256": "prod_iphone17_256", "iphone17": "prod_iphone17_256", "iphoneair_256": "prod_iphoneair_256", "iphoneduo_256": "prod_iphoneduo_256",
    # iPhone 16
    "iphone16pro256": "prod_iphone16pro_256", "iphone16pro": "prod_iphone16pro_256",
    "iphone16pm": "prod_iphone16pm_256", "iphone16pm_256": "prod_iphone16pm_256",
    "iphone16pm_512": "prod_iphone16pm_512",
    # Mac
    "macbook_air_m4_13": "prod_macbook_air_m4_13", "mba_m4": "prod_macbook_air_m4_13",
    "macbook_air_m4_15": "prod_macbook_air_m4_15",
    "macbook_pro_m4_14": "prod_macbook_pro_m4_14", "mbp_m4": "prod_macbook_pro_m4_14",
    "mac_mini_m4": "prod_mac_mini_m4",
    # iPad
    "ipad_pro_m4_11": "prod_ipad_pro_m4_11", "ipad_pro_m4_13": "prod_ipad_pro_m4_13",
    "ipad_air_m3": "prod_ipad_air_m3",
    # Apple Watch
    "apple_watch_s11": "prod_apple_watch_s11", "apple_watch_ultra3": "prod_apple_watch_ultra3",
    # AirPods
    "airpods_pro3": "prod_airpods_pro3", "airpods_max": "prod_airpods_max",
    # ゲーム機
    "ps5_pro": "prod_ps5_pro", "switch2": "prod_switch2",
}

COLLECTOR_MAP = {
    "src_kakaku": "src.collectors.price.kakaku_com.KakakuComCollector",
    "src_yodobashi": "src.collectors.stock.yodobashi.YodobashiCollector",
    "src_map_camera": "src.collectors.price.map_camera.MapCameraCollector",
    # 公式ストア
    "src_ricoh_imaging": "src.collectors.official.ricoh.RicohOfficialCollector",
    "src_fujifilm_official": "src.collectors.official.fujifilm.FujifilmOfficialCollector",
    "src_apple_jp": "src.collectors.official.apple.AppleOfficialCollector",
    "src_canon_official": "src.collectors.official.canon.CanonOfficialCollector",
    "src_nikon_direct": "src.collectors.official.nikon.NikonOfficialCollector",
    "src_sony_store": "src.collectors.official.sony.SonyOfficialCollector",
    # 買取・中古
    "src_janpara": "src.collectors.buyback.janpara.JanparaCollector",
    "src_iosys": "src.collectors.buyback.iosys.IosysCollector",
    "src_sofmap": "src.collectors.buyback.sofmap.SofmapCollector",
    # 量販店
    "src_biccamera": "src.collectors.stock.biccamera.BiccameraCollector",
    # 海外・フリマ・中古専門
    # eBay の検索結果の HTML・メルカリは規約上スクレイピングで取らない（eBay の成約は Marketplace Insights API、
    # メルカリは手動の確認だけ）ので、CLI からも呼べないようにした（Phase 12 監査 M8・H5）
    "src_kitamura": "src.collectors.price.kitamura.KitamuraCollector",
}


def _resolve_source_id(alias: str) -> str:
    if alias.startswith("src_"):
        return alias
    return SOURCE_ALIASES.get(alias, f"src_{alias}")


def _resolve_product_id(alias: str) -> str:
    if alias.startswith("prod_"):
        return alias
    return PRODUCT_ALIASES.get(alias, f"prod_{alias}")


def _load_collector(source_id, source, repo):
    class_path = COLLECTOR_MAP.get(source_id)
    if not class_path:
        raise ValueError(f"No collector for {source_id}. Available: {list(COLLECTOR_MAP)}")
    mod_path, cls_name = class_path.rsplit(".", 1)
    mod = importlib.import_module(mod_path)
    settings = _load_yaml("settings.yaml")
    return getattr(mod, cls_name)(
        source=source, repository=repo,
        user_agent=settings["http"]["user_agent"],
        timeout=settings["http"]["default_timeout_sec"],
    )


def _build_notifiers() -> list:
    """設定+環境変数からNotifier群を構築。未設定のものはskip。"""
    ncfg = _load_yaml("notifications.yaml").get("notifications", {})
    settings = _load_yaml("settings.yaml")
    notifiers = []

    # Log（常に有効）
    lc = ncfg.get("log", {})
    notifiers.append(LogNotifier(
        enabled=lc.get("enabled", True),
        send_ranks=lc.get("send_ranks", ["S", "A", "B", "C"]),
        log_dir=str(PROJECT_ROOT / settings["system"]["log_dir"]),
    ))

    # Discord
    dc = ncfg.get("discord", {})
    webhook = os.environ.get(dc.get("webhook_url_env", "DISCORD_WEBHOOK_URL"), "")
    notifiers.append(DiscordNotifier(
        webhook_url=webhook,
        enabled=dc.get("enabled", False) or bool(webhook),
        send_ranks=dc.get("send_ranks", ["S", "A"]),
    ))

    # Telegram
    tc = ncfg.get("telegram", {})
    bot_token = os.environ.get(tc.get("bot_token_env", "TELEGRAM_BOT_TOKEN"), "")
    chat_id = os.environ.get(tc.get("chat_id_env", "TELEGRAM_CHAT_ID"), "")
    notifiers.append(TelegramNotifier(
        bot_token=bot_token,
        chat_id=chat_id,
        enabled=tc.get("enabled", False) or bool(bot_token and chat_id),
        send_ranks=tc.get("send_ranks", ["S"]),
    ))

    return notifiers


def _build_dispatcher(repo):
    from src.pipeline.scorer import Scorer
    from src.pipeline.dedup import DedupChecker
    from src.pipeline.alert_dispatcher import AlertDispatcher
    return AlertDispatcher(
        repository=repo,
        scorer=Scorer(repository=repo),
        dedup=DedupChecker(repository=repo),
        notifiers=_build_notifiers(),
    )


# =========================================
# CLI
# =========================================

@click.group()
def cli():
    """プレ値商品監視システム CLI"""
    pass


# 発見の候補の判断の選択肢（Phase 28。正本は src/discovery/store.py）
from src.discovery.store import EVIDENCE_KINDS as _DISCOVERY_EVIDENCE  # noqa: E402
from src.discovery.store import REJECT_REASONS as _DISCOVERY_REJECT_REASONS  # noqa: E402


# ---- Phase 1 ----

@cli.command("init-db")
def init_db():
    """データベースを初期化する。"""
    click.echo("Initializing database...")
    db = _get_db()
    try:
        db.init_schema()
        click.echo(f"Database initialized: {db.db_path}")
    finally:
        db.close()


@cli.command("seed")
def seed():
    """config/のYAMLからシードデータを投入する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)

        for p in _load_yaml("products.yaml").get("products", []):
            repo.upsert_product(ProductModel(
                id=p["id"], genre=p["genre"], name=p["name"],
                brand=p.get("brand", ""), model_number=p.get("model_number", ""),
                # JAN（公式ページで確かめた値だけを登録する。src/market/official_registry.IDENTITY_EVIDENCE。Phase 15）
                jan_code=p.get("jan_code") or None,
                retail_price=p.get("retail_price", 0), keywords=p.get("keywords", []),
            ))

        for s in _load_yaml("sources.yaml").get("sources", []):
            repo.upsert_source(SourceModel(
                id=s["id"], name=s["name"], source_type=s["source_type"],
                base_url=s["base_url"], collector_module=s["collector_module"],
                rate_limit_sec=s.get("rate_limit_sec", 60), requires_js=s.get("requires_js", False),
            ))

        for c in _load_yaml("product_source_configs.yaml").get("product_source_configs", []):
            repo.upsert_product_source_config(ProductSourceConfigModel(
                id=f"psc_{c['product_id']}_{c['source_id']}",
                product_id=c["product_id"], source_id=c["source_id"],
                target_url=c.get("target_url", ""),
            ))

        click.echo(f"Products: {repo.count_products()}, Sources: {repo.count_sources()}")
        click.echo("Seed complete!")
    finally:
        db.close()


@cli.command("list-products")
@click.option("--genre", "-g", default=None)
def list_products(genre):
    """商品一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        products = repo.list_products(genre=genre)
        if not products:
            click.echo("No products. Run 'seed' first.")
            return
        click.echo(f"\n{'='*70}\n 商品一覧 ({len(products)} 件)\n{'='*70}")
        cur = None
        for p in products:
            if p.genre != cur:
                cur = p.genre
                click.echo(f"\n  [{cur.upper()}]")
            price = f"¥{p.retail_price:,}" if p.retail_price else "---"
            click.echo(f"    {p.id:<28} {p.name:<30} {price:>12}")
        click.echo(f"\n{'='*70}\n")
    finally:
        db.close()


@cli.command("list-sources")
@click.option("--type", "-t", "source_type", default=None)
def list_sources(source_type):
    """情報源一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        sources = repo.list_sources(source_type=source_type)
        if not sources:
            click.echo("No sources. Run 'seed' first.")
            return
        click.echo(f"\n{'='*80}\n 情報源一覧 ({len(sources)} 件)\n{'='*80}")
        cur = None
        for s in sources:
            if s.source_type != cur:
                cur = s.source_type
                click.echo(f"\n  [{cur}]")
            flags = (" [JS]" if s.requires_js else "") + (" [collector]" if s.id in COLLECTOR_MAP else "")
            click.echo(f"    {s.id:<25} {s.name:<20} rate={s.rate_limit_sec:>3}s{flags}")
        click.echo(f"\n{'='*80}\n")
    finally:
        db.close()


@cli.command("test-log-notifier")
def test_log_notifier():
    """LogNotifierの動作テスト。"""
    settings = _load_yaml("settings.yaml")
    n = LogNotifier(enabled=True, send_ranks=["S", "A", "B", "C"],
                    log_dir=str(PROJECT_ROOT / settings["system"]["log_dir"]))
    click.echo(f"Connection: {'OK' if n.test_connection() else 'FAIL'}")
    dummy = AlertModel(
        id="test", observation_id="test", product_id="test",
        alert_rank="S", alert_type="price_premium",
        title="テスト通知", body="テスト本文",
        estimated_profit=45000, score=0.85, confidence=0.90,
    )
    n.send(dummy, product=ProductModel(id="test", genre="camera", name="テスト商品", retail_price=139700))
    click.echo("Test alert sent to log.")


# ---- Phase 2 ----

@cli.command("test-collector")
@click.option("--source", "-s", required=True)
@click.option("--product", "-p", required=True)
@click.option("--skip-rate-limit", is_flag=True)
def test_collector(source, product, skip_rate_limit):
    """実サイトからデータを取得するテスト。"""
    sid, pid = _resolve_source_id(source), _resolve_product_id(product)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        prod = repo.get_product(pid)
        src = repo.get_source(sid)
        config = repo.get_product_source_config(pid, sid)
        if not all([prod, src, config]):
            click.echo(f"Not found: product={pid} source={sid}. Run 'seed'.")
            sys.exit(1)

        if skip_rate_limit:
            RateLimiter().reset()

        click.echo(f"\n{src.name} x {prod.name}")
        click.echo(f"URL: {config.target_url}")
        collector = _load_collector(sid, src, repo)
        obs = collector.collect(prod, config)

        if obs is None:
            click.echo("Result: FAILED")
            sys.exit(1)

        click.echo(f"  Price:    ¥{obs.price:,}" if obs.price else "  Price:    ---")
        click.echo(f"  Buyback:  ¥{obs.buyback_price:,}" if obs.buyback_price else "  Buyback:  ---")
        click.echo(f"  Stock:    {obs.is_in_stock}")
        click.echo(f"  Conf:     {obs.confidence:.0%}")
        click.echo(f"  ID:       {obs.id}\n")
    finally:
        db.close()


@cli.command("latest-observations")
@click.option("--product", "-p", default=None)
@click.option("--limit", "-n", default=20)
def latest_observations(product, limit):
    """最新の観測データ一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        pid = _resolve_product_id(product) if product else None
        obs_list = repo.list_observations(product_id=pid, limit=limit)
        if not obs_list:
            click.echo("No observations.")
            return
        click.echo(f"\n{'='*90}\n 観測データ ({len(obs_list)} 件)\n{'='*90}")
        click.echo(f"  {'日時':<18} {'商品':<22} {'情報源':<18} {'種別':<8} {'価格':>10} {'在庫':<4} {'信頼度':>5}")
        click.echo(f"  {'─'*84}")
        for o in obs_list:
            p = f"¥{o.price:,}" if o.price else "---"
            s = "○" if o.is_in_stock is True else ("×" if o.is_in_stock is False else "?")
            c = f"{o.confidence:.0%}" if o.confidence else "---"
            click.echo(f"  {o.observed_at.strftime('%Y-%m-%d %H:%M'):<18} {o.product_id:<22} {o.source_id:<18} {o.observation_type:<8} {p:>10} {s:<4} {c:>5}")
        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("price-history")
@click.option("--product", "-p", required=True)
@click.option("--type", "-t", "price_type", default=None)
@click.option("--limit", "-n", default=30)
def price_history(product, price_type, limit):
    """商品の価格推移を表示する。"""
    pid = _resolve_product_id(product)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        prod = repo.get_product(pid)
        if not prod:
            click.echo(f"Product not found: {pid}")
            sys.exit(1)
        records = repo.list_price_history(product_id=pid, price_type=price_type, limit=limit)
        if not records:
            click.echo("No price history.")
            return
        click.echo(f"\n{'='*80}\n 価格推移: {prod.name} (定価: ¥{prod.retail_price:,})\n{'='*80}")
        click.echo(f"  {'日時':<18} {'情報源':<18} {'種別':<10} {'価格':>12} {'定価差':>12}")
        click.echo(f"  {'─'*72}")
        for r in records:
            diff = r.price - prod.retail_price if prod.retail_price else 0
            ds = f"+¥{diff:,}" if diff > 0 else f"¥{diff:,}" if diff < 0 else "±0"
            click.echo(f"  {r.recorded_at.strftime('%Y-%m-%d %H:%M'):<18} {r.source_id:<18} {r.price_type:<10} ¥{r.price:>10,} {ds:>12}")
        click.echo(f"\n{'='*80}\n")
    finally:
        db.close()


# ---- Phase 3 ----

@cli.command("score-latest")
def score_latest():
    """未処理のobservationsをスコアリングしてアラートを生成する（通知は送らない）。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        dispatcher = _build_dispatcher(repo)
        alerts = dispatcher.score_latest()

        if not alerts:
            click.echo("No unscored observations.")
            return

        click.echo(f"\n{'='*90}\n スコアリング結果 ({len(alerts)} 件)\n{'='*90}")
        for a in alerts:
            profit = f"¥{a.estimated_profit:,}" if a.estimated_profit is not None else "---"
            click.echo(
                f"  [{a.alert_rank}] {a.alert_type:<20} {a.title:<38} "
                f"profit={profit:>12} score={a.score:.2f}"
            )

        by_rank = {}
        for a in alerts:
            by_rank[a.alert_rank] = by_rank.get(a.alert_rank, 0) + 1
        click.echo(f"\n  Summary: {by_rank}")
        click.echo(f"{'='*90}\n")
    finally:
        db.close()


@cli.command("list-alerts")
@click.option("--rank", "-r", default=None, help="S/A/B/C")
@click.option("--limit", "-n", default=30)
def list_alerts(rank, limit):
    """生成済みアラート一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        alerts = repo.list_alerts(rank=rank, limit=limit)
        if not alerts:
            click.echo("No alerts. Run 'score-latest' first.")
            return

        click.echo(f"\n{'='*105}\n アラート一覧 ({len(alerts)} 件)\n{'='*105}")
        click.echo(
            f"  {'日時':<18} {'Rank':<5} {'Type':<20} {'タイトル':<35} "
            f"{'利益':>12} {'Score':>6} {'送信先':<10}"
        )
        click.echo(f"  {'─'*100}")
        for a in alerts:
            profit = f"¥{a.estimated_profit:,}" if a.estimated_profit is not None else "---"
            sent = ",".join(a.sent_channels) if a.sent_channels else "---"
            click.echo(
                f"  {a.created_at.strftime('%Y-%m-%d %H:%M'):<18} "
                f"[{a.alert_rank}]  {a.alert_type:<20} {a.title[:33]:<35} "
                f"{profit:>12} {a.score:>6.2f} {sent:<10}"
            )
        click.echo(f"\n{'='*105}\n")
    finally:
        db.close()


@cli.command("dispatch-alerts")
def dispatch_alerts():
    """未送信のS/Aアラートを通知送信する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        dispatcher = _build_dispatcher(repo)
        dispatched = dispatcher.dispatch_alerts()

        if not dispatched:
            click.echo("No alerts to dispatch (all sent, dedup, or B/C only).")
            return

        click.echo(f"\nDispatched {len(dispatched)} alerts:")
        for a in dispatched:
            click.echo(f"  [{a.alert_rank}] {a.title} → {a.sent_channels}")
    finally:
        db.close()


@cli.command("test-discord")
def test_discord():
    """Discord Webhook接続テスト。"""
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "")
    if not webhook:
        click.echo("DISCORD_WEBHOOK_URL not set in .env → skip")
        return
    n = DiscordNotifier(webhook_url=webhook, enabled=True)
    ok = n.test_connection()
    click.echo(f"Discord: {'OK' if ok else 'FAIL'}")


@cli.command("test-telegram")
def test_telegram():
    """Telegram Bot接続テスト。"""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        click.echo("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set in .env → skip")
        return
    n = TelegramNotifier(bot_token=token, chat_id=chat_id, enabled=True)
    ok = n.test_connection()
    click.echo(f"Telegram: {'OK' if ok else 'FAIL'}")


# ---- Phase 3.5: 公式価格 ----

@cli.command("test-official")
@click.option("--source", "-s", required=True, help="公式サイト (例: ricoh, fujifilm, apple)")
@click.option("--product", "-p", required=True, help="商品 (例: gr3x, x100vi, iphone16pm)")
@click.option("--skip-rate-limit", is_flag=True)
def test_official(source, product, skip_rate_limit):
    """公式サイトから定価・在庫・抽選情報を取得するテスト。"""
    sid, pid = _resolve_source_id(source), _resolve_product_id(product)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        prod = repo.get_product(pid)
        src = repo.get_source(sid)
        config = repo.get_product_source_config(pid, sid)
        if not all([prod, src, config]):
            click.echo(f"Not found: product={pid} source={sid}. Run 'seed'.")
            sys.exit(1)
        if skip_rate_limit:
            RateLimiter().reset()
        click.echo(f"\n[Official] {src.name} x {prod.name}")
        click.echo(f"URL: {config.target_url}")
        collector = _load_collector(sid, src, repo)
        obs = collector.collect(prod, config)
        if obs is None:
            click.echo("Result: FAILED")
            sys.exit(1)
        click.echo(f"  Official Price: ¥{obs.price:,}" if obs.price else "  Official Price: N/A (オープン価格等)")
        click.echo(f"  Stock:          {obs.is_in_stock}")
        click.echo(f"  Lottery:        {obs.lottery_status}" if obs.lottery_status else "  Lottery:        N/A")
        click.echo(f"  Confidence:     {obs.confidence:.0%}")
        if obs.raw_text:
            try:
                raw = json.loads(obs.raw_text)
                for k, v in raw.get("raw", raw).items():
                    if k not in ("url",) and v:
                        click.echo(f"  {k}: {v}")
            except Exception:
                pass
        # 定価更新候補チェック
        if obs.price and obs.price != prod.retail_price:
            click.echo(f"\n  ⚠ 定価更新候補: 現在DB=¥{prod.retail_price:,} → 公式=¥{obs.price:,}")
        click.echo("")
    finally:
        db.close()


@cli.command("official-prices")
def official_prices():
    """全商品の公式価格取得状況を一覧表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        products = repo.list_products()
        click.echo(f"\n{'='*90}\n 公式価格一覧\n{'='*90}")
        click.echo(
            f"  {'商品':<28} {'DB定価':>12} {'公式定価':>12} {'取得元':<18} {'在庫':<8} {'抽選':<6} {'更新候補'}"
        )
        click.echo(f"  {'─'*86}")
        for p in products:
            db_price = f"¥{p.retail_price:,}" if p.retail_price else "---"
            off_price = f"¥{p.official_price:,}" if p.official_price else "---"
            src = p.official_price_source or "---"
            stock = p.official_stock_status or "---"
            lottery = "抽選中" if p.is_lottery else "---"
            candidate = "★" if p.retail_price_update_candidate else ""
            click.echo(
                f"  {p.name[:26]:<28} {db_price:>12} {off_price:>12} {src:<18} {stock:<8} {lottery:<6} {candidate}"
            )
        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("update-retail-price")
@click.option("--product", "-p", required=True)
@click.option("--source", "-s", required=True, help="公式ソース (例: ricoh)")
@click.option("--confirm", is_flag=True, help="確認なしで更新する")
def update_retail_price(product, source, confirm):
    """公式価格でretail_priceを更新する。"""
    pid, sid = _resolve_product_id(product), _resolve_source_id(source)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        prod = repo.get_product(pid)
        if not prod:
            click.echo(f"Product not found: {pid}")
            sys.exit(1)
        # 最新のofficial_price observationを取得
        obs_list = repo.list_observations(product_id=pid, source_id=sid, limit=5)
        official_obs = [o for o in obs_list if o.observation_type == "official_price" and o.price]
        if not official_obs:
            click.echo(f"No official price observation found for {pid} from {sid}")
            sys.exit(1)
        latest = official_obs[0]
        click.echo(f"\n  Product:       {prod.name}")
        click.echo(f"  Current price: ¥{prod.retail_price:,}" if prod.retail_price else "  Current price: 未設定")
        click.echo(f"  Official:      ¥{latest.price:,}")
        click.echo(f"  Source:        {sid}")
        click.echo(f"  Observed at:   {latest.observed_at}")
        if prod.retail_price == latest.price:
            click.echo("\n  Already up to date.")
            return
        if not confirm:
            click.echo(f"\n  ¥{prod.retail_price:,} → ¥{latest.price:,} に更新しますか？")
            click.echo("  --confirm フラグを付けて再実行してください。")
            return
        repo.update_product_official_price(
            pid, latest.price, sid, latest.observed_at
        )
        click.echo(f"\n  ✓ Updated: ¥{latest.price:,}")
    finally:
        db.close()


# ---- Phase 3.5+: 新製品候補 ----

@cli.command("scan-new-products")
@click.option("--source", "-s", default=None, help="ソース限定 (例: ricoh)")
@click.option("--skip-rate-limit", is_flag=True)
def scan_new_products(source, skip_rate_limit):
    """公式サイトをスキャンして新製品候補を検出する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.pipeline.product_scanner import ProductScanner
        scanner = ProductScanner(repository=repo)

        if skip_rate_limit:
            RateLimiter().reset()

        # RICOH公式スキャン（サンドボックスではモック不可なので手動トリガー前提）
        click.echo("Scanning for new product candidates...")

        # 既存observationsのraw_textから候補を検出
        observations = repo.list_observations(limit=50)
        total_found = 0
        for obs in observations:
            if obs.observation_type == "official_price" and obs.raw_text:
                candidates = scanner.scan_from_html(
                    obs.raw_text, obs.source_id, "", brand="RICOH"
                )
                saved = scanner.save_candidates(candidates)
                total_found += saved

        click.echo(f"Found {total_found} new candidates.")
        if total_found == 0:
            click.echo("(Run test-official first to collect data for scanning)")
    finally:
        db.close()


@cli.command("list-product-candidates")
@click.option("--status", "-s", default=None, help="pending / approved / rejected")
def list_product_candidates(status):
    """新製品候補一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        candidates = repo.list_product_candidates(status=status)
        if not candidates:
            click.echo("No product candidates found.")
            return
        click.echo(f"\n{'='*90}\n 新製品候補 ({len(candidates)} 件)\n{'='*90}")
        click.echo(f"  {'Status':<10} {'Brand':<10} {'Name':<35} {'Keyword':<15} {'Price':>10} {'Source':<15}")
        click.echo(f"  {'─'*86}")
        for c in candidates:
            price = f"¥{c.estimated_price:,}" if c.estimated_price else "---"
            click.echo(
                f"  {c.status:<10} {c.brand:<10} {c.product_name[:33]:<35} "
                f"{c.detected_keyword:<15} {price:>10} {c.source_id:<15}"
            )
            click.echo(f"    ID: {c.id}")
        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("approve-product-candidate")
@click.option("--candidate-id", required=True)
@click.option("--product-id", default=None, help="紐付けるproduct ID（新規作成する場合は省略）")
@click.option("--checked", "checked", multiple=True, type=click.Choice(_DISCOVERY_EVIDENCE),
              help="公式ページで確かめた証拠（複数可）。正本への登録には official_url が要る")
def approve_candidate(candidate_id, product_id, checked):
    """新製品候補を承認する（「正しい商品だと人が確かめた」だけ。正本には登録しない。登録は register-product-candidate）。"""
    _check_discovery_decision(candidate_id, "approve", checked=checked)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_product_candidate_status(candidate_id, "approved", product_id)
        click.echo(f"Approved: {candidate_id}")
        if product_id:
            click.echo(f"  Linked to: {product_id}")
        else:
            click.echo("  (No product linked. Add manually with products.yaml + seed)")
        _record_discovery_decision(candidate_id, "approve", product_id, checked=checked)
    finally:
        db.close()


def _discovery_dir() -> Path:
    import os as _os
    return Path(_os.environ.get("DISCOVERY_DIR") or PROJECT_ROOT / "exports" / "discovery")


def _check_discovery_decision(candidate_id: str, decision: str, *, reason: str = "", checked=(), events=False):
    """台帳にある候補への判断を、DB を変える前に確かめる（受け付けられなければ何も変えずに止める）。"""
    from src.discovery import store as _st
    path = _discovery_dir() / (_st.EVENT_FILE if events else _st.PRODUCT_FILE)
    rec = _st.load(path)["candidates"].get(candidate_id)
    if rec is None:
        return
    errs = _st.check_decision(rec, decision, reason=reason, evidence_checked=checked)
    if errs:
        click.echo(f"  中止: {','.join(errs)}（台帳・DB とも変えていません）", err=True)
        raise SystemExit(1)


def _record_discovery_decision(candidate_id: str, decision: str, product_id=None, *, reason: str = "", checked=(),
                               events=False) -> None:
    """発見の候補の台帳（exports/discovery/）に人の判断を記録する（Phase 27・28）。

    正本（config/products.yaml・products の表）には追加しない。台帳の変更は git に push しない（人がコミットする）。
    """
    from datetime import datetime as _dt
    from src.discovery import store as _st
    from src.tcg.models import JST as _JST
    path = _discovery_dir() / (_st.EVENT_FILE if events else _st.PRODUCT_FILE)
    try:
        rec = _st.decide(path, candidate_id, decision, now=_dt.now(tz=_JST), product_id=product_id, reason=reason,
                         evidence_checked=checked)
    except ValueError as e:
        click.echo(f"  中止: {e}（台帳を変えていません）", err=True)
        raise SystemExit(1)
    if rec is None:
        return
    click.echo(f"  発見の候補の台帳に記録しました（{rec['status']}）。正本（config/products.yaml）には追加していません。")
    if decision == "approve":
        if not checked:
            click.echo("  確かめた証拠（--checked）の記録がありません。正本に登録するには --checked official_url を付けて"
                       "承認し直してください。")
        cmd = "register-event-candidate" if events else "register-product-candidate"
        click.echo(f"  正本に入れるときは、まず見込みを確かめてください: python -m src.cli {cmd} --candidate-id "
                   f"{candidate_id}（既定は dry-run。書くのは --confirm のときだけ。commit / push はしない）")


@cli.command("reject-product-candidate")
@click.option("--candidate-id", required=True)
@click.option("--reason", default="", type=click.Choice(("",) + _DISCOVERY_REJECT_REASONS),
              help="却下の理由（duplicate / not_target / variant_only / bad_parse / unsupported / obsolete）。"
                   "発見の台帳にある候補では必須")
def reject_candidate(candidate_id, reason):
    """新製品候補を却下する（理由とともに台帳に残す。同じ候補を見つけ直しても確認待ちに戻さない）。"""
    from src.discovery import store as _st
    if not reason and candidate_id in _st.load(_discovery_dir() / _st.PRODUCT_FILE)["candidates"]:
        click.echo("  中止: 発見の候補の却下には --reason が要ります（台帳・DB とも変えていません）", err=True)
        raise SystemExit(1)
    _check_discovery_decision(candidate_id, "reject", reason=reason)
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_product_candidate_status(candidate_id, "rejected")
        click.echo(f"Rejected: {candidate_id}")
        _record_discovery_decision(candidate_id, "reject", reason=reason)
    finally:
        db.close()


@cli.command("approve-event-candidate")
@click.option("--candidate-id", required=True)
@click.option("--checked", "checked", multiple=True, type=click.Choice(_DISCOVERY_EVIDENCE),
              help="公式ページで確かめた証拠（複数可）。手で確認した抽選への登録には schedule が要る")
def approve_event_candidate(candidate_id, checked):
    """TCG の告知の候補を承認する（台帳に記録するだけ。日程は入れない・受付中にしない）。"""
    from src.discovery import store as _st
    if candidate_id not in _st.load(_discovery_dir() / _st.EVENT_FILE)["candidates"]:
        click.echo("  中止: 告知の候補が台帳にありません", err=True)
        raise SystemExit(1)
    _check_discovery_decision(candidate_id, "approve", checked=checked, events=True)
    _record_discovery_decision(candidate_id, "approve", checked=checked, events=True)


@cli.command("reject-event-candidate")
@click.option("--candidate-id", required=True)
@click.option("--reason", required=True, type=click.Choice(_DISCOVERY_REJECT_REASONS))
def reject_event_candidate(candidate_id, reason):
    """TCG の告知の候補を却下する（理由とともに台帳に残す）。"""
    from src.discovery import store as _st
    if candidate_id not in _st.load(_discovery_dir() / _st.EVENT_FILE)["candidates"]:
        click.echo("  中止: 告知の候補が台帳にありません", err=True)
        raise SystemExit(1)
    _check_discovery_decision(candidate_id, "reject", reason=reason, events=True)
    _record_discovery_decision(candidate_id, "reject", reason=reason, events=True)


def _registration_in_sync(canon, ledger, candidate_id) -> tuple[bool, str]:
    """書く前に、手元の正本が main と同じで、手元の台帳が main の台帳と「この候補の記録だけ」違うかを確かめる。

    承認は手元の台帳だけを変える（push しなくてよい）ので、その候補の記録の違いは許す。ほかの候補が違えば
    （CI の生成コミットより古い手元の台帳）書かない（古い台帳で main を上書きしない）。
    """
    import json as _json
    import subprocess as _sp
    from src.discovery import register as _rg
    from src.notifiers import outbox as _ob
    ok, why = _ob.main_ledger_matches(Path(canon), PROJECT_ROOT)        # fetch もここで行う
    if not ok:
        return False, f"{Path(canon).name}: {why}"
    try:
        rel = Path(ledger).resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return False, "台帳がリポジトリの中にありません"
    r = _sp.run(["git", "show", f"origin/main:{rel}"], cwd=PROJECT_ROOT, capture_output=True, text=True,
                encoding="utf-8")
    if r.returncode != 0:
        return False, "main の台帳を読めません"
    try:
        local = _json.loads(Path(ledger).read_text(encoding="utf-8"))
        main = _json.loads(r.stdout)
    except (OSError, ValueError):
        return False, "台帳を読めません"
    if not _rg.ledgers_match_except(main, local, candidate_id):
        return False, ("手元の台帳が main の台帳と、この候補以外でも違います（ほかの候補を手元で承認した・CI の生成で台帳が"
                       "新しくなった・main でこの候補が変わった。承認と登録は1件ずつ続けて行い、git pull で合わせて"
                       "承認をやり直してから実行してください）")
    return True, ""


def _registration_mode(dry_run: bool, confirm: bool) -> bool:
    if dry_run and confirm:
        click.echo("  中止: --dry-run と --confirm は同時に付けられません", err=True)
        raise SystemExit(1)
    return bool(confirm)


@cli.command("register-product-candidate")
@click.option("--candidate-id", required=True)
@click.option("--dry-run", "dry_run", is_flag=True, help="見込みだけ表示する（既定）")
@click.option("--confirm", is_flag=True, help="正本（config/products.yaml）に書く。commit / push はしない")
def register_product_candidate(candidate_id, dry_run, confirm):
    """承認済みの Apple の候補を1件だけ正本に登録する（Phase 28）。既定は dry-run（何も書かない）。

    承認（APPROVED・公式ページの確認の記録）・新しさ（STALE でない）・公式の証拠（URL・部品番号・容量・価格）・
    重複なし（ID・機種 + 容量・部品番号）がそろうときだけ。TCG は既存の正本に入れない。
    """
    from datetime import datetime as _dt
    from src.discovery import register as _rg
    from src.discovery import store as _st
    from src.tcg.models import JST as _JST
    write = _registration_mode(dry_run, confirm)
    now = _dt.now(tz=_JST)
    led = _discovery_dir() / _st.PRODUCT_FILE
    canon = PROJECT_ROOT / "config" / "products.yaml"
    store = _st.load(led)
    rec = store["candidates"].get(candidate_id)
    if rec is None:
        click.echo("  中止: 候補が台帳にありません", err=True)
        raise SystemExit(1)
    old = canon.read_text(encoding="utf-8")
    plan = _rg.plan_product(rec, old, now=now)
    click.echo(f"  候補: {candidate_id} {rec.get('product_name')}（{rec.get('status')}）")
    click.echo(f"  新しい product_id: {plan['product_id'] or '（作れない）'}")
    if plan["errors"]:
        click.echo(f"  中止: {','.join(plan['errors'])}（正本・台帳とも変えていません）", err=True)
        raise SystemExit(1)
    for k, v in plan["entry"].items():
        click.echo(f"    {k}: {v}")
    click.echo("  正本の差分:")
    click.echo(plan["diff"])
    click.echo("  監視への影響:")
    for ln in _rg.monitoring_impact(plan["entry"]):
        click.echo(f"    - {ln}")
    if not write:
        click.echo("  （見込みだけ表示しました。正本に書くときは --confirm を付けて再実行してください）")
        return
    ok, why = _registration_in_sync(canon, led, candidate_id)
    if not ok:
        click.echo(f"  中止: {why}", err=True)
        raise SystemExit(1)
    try:
        _rg.write_product(canon, old, plan)
    except (OSError, ValueError) as e:
        click.echo(f"  中止: {e}（正本は元のままです）", err=True)
        raise SystemExit(1)
    _st.mark_registered(store, candidate_id, now=now, target=_rg.PRODUCT_TARGET, registered_id=plan["product_id"])
    _save_ledger_or_restore(led, store, canon, old)
    _print_registration_followup([_rg.PRODUCT_TARGET, f"exports/discovery/{_st.PRODUCT_FILE}"], plan["product_id"])


def _event_now():
    """告知の候補の追加・登録の「今」（JST）。テストで固定できるようにここに集める。"""
    from datetime import datetime as _dt
    from src.tcg.models import JST as _JST
    return _dt.now(tz=_JST)


@cli.command("add-event-candidate")
@click.option("--url", required=True, help="ポケモンセンターオンラインの公式の個別告知 URL（https://www.pokemoncenter-online.com/news/?id=<ID>）")
@click.option("--title", required=True, help="告知のタイトル（公式ページに書かれたとおり）")
@click.option("--kind", default="LOTTERY", type=click.Choice(("LOTTERY", "PREORDER")), show_default=True)
@click.option("--dry-run", "dry_run", is_flag=True, help="見込みだけ表示する（既定）")
@click.option("--confirm", is_flag=True, help="告知の候補の台帳（exports/discovery/event_candidates.json）に書く。commit / push はしない")
def add_event_candidate(url, title, kind, dry_run, confirm):
    """PCO の公式の告知を、人が告知の候補の台帳に追加する（発見エンジンが見つけられなかった告知のため）。

    入れるのは URL とタイトルだけ（確認待ち）。日程・商品は入れず、承認（approve-event-candidate）と登録
    （register-event-candidate）は既存の手順で行う。台帳にある告知は何も変えない。既定は dry-run。
    """
    from src.discovery import register as _rg
    from src.discovery import store as _st
    write = _registration_mode(dry_run, confirm)
    now = _event_now()
    led = _discovery_dir() / _st.EVENT_FILE
    plan = _rg.plan_announcement(url, title, _st.load(led), now=now, kind=kind)
    if plan["errors"]:
        click.echo(f"  中止: {','.join(plan['errors'])}（台帳は変えていません）", err=True)
        raise SystemExit(1)
    cid = plan["candidate_id"]
    if plan["action"] == "exists":
        click.echo(f"  この告知はすでに台帳にあります: {cid}（状態 {plan['existing_status']}）。何も変えていません。")
        return
    click.echo(f"  追加する候補: {cid}  {title}")
    click.echo(f"    {url}（{plan['record']['status']}。日程・商品は未入力。受付中には数えません）")
    if not write:
        click.echo("  （見込みだけ表示しました。台帳に書くときは --confirm を付けて再実行してください）")
        return
    try:
        added = _rg.write_announcement(led, plan)
    except (OSError, ValueError, TypeError) as e:
        click.echo(f"  中止: {e}（台帳は元のままです）", err=True)
        raise SystemExit(1)
    if not added:
        click.echo("  すでに台帳にあるため何も変えていません。")
        return
    click.echo("  台帳に追加しました（commit / push はしていません）。次の手順:")
    click.echo("    1. 公式ページで日程・商品を確かめる")
    click.echo(f"    2. python -m src.cli approve-event-candidate --candidate-id {cid} --checked schedule --checked official_url")
    click.echo(f"    3. python -m src.cli register-event-candidate --candidate-id {cid} --spec <登録案.json> --official-page-checked"
               "（まず dry-run。確定は --confirm）")


def _load_event_spec(path: str) -> list[dict]:
    """--spec の JSON（{"items": [...]} または配列）を読む。読めなければ止める。"""
    import json as _json
    try:
        data = _json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        click.echo(f"  中止: --spec を読めません（{e}）", err=True)
        raise SystemExit(1)
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        click.echo("  中止: --spec は {\"items\": [...]} か配列の JSON にしてください", err=True)
        raise SystemExit(1)
    return items


@cli.command("register-event-candidate")
@click.option("--candidate-id", required=True)
@click.option("--product", default=None, help="公式ページに書かれた商品名（運営者が確かめた値）。1商品だけを登録するとき")
@click.option("--start", "start", default=None, help="受付開始（公式ページで確かめた値。ISO8601・時差つき）")
@click.option("--end", "end", default=None, help="受付終了（公式ページで確かめた値。ISO8601・時差つき）")
@click.option("--spec", "spec", default=None, type=click.Path(dir_okay=False),
              help="同じ告知の複数の商品の登録案（JSON）。全件を検証してから1回で書く。--product / --start / --end とは併用しない")
@click.option("--official-page-checked", is_flag=True, help="公式ページで日程を人が確かめた（無ければ登録しない）")
@click.option("--dry-run", "dry_run", is_flag=True, help="見込みだけ表示する（既定）")
@click.option("--confirm", is_flag=True, help="手で確認した抽選の CSV に書く。commit / push はしない")
def register_event_candidate(candidate_id, product, start, end, spec, official_page_checked, dry_run, confirm):
    """承認済みの TCG の告知を、運営者が確かめた日程で手で確認した抽選（data/tcg_verified_lotteries.csv）に登録する。

    1商品は --product / --start / --end、同じ告知の複数の商品は --spec（JSON）。日程は推測しない（渡された値だけ）。
    先着・再販は CSV の種類に無いので登録しない。複数の商品は全件を検証してから1回で書く（一部だけ書かない）。
    既定は dry-run。
    """
    from src.discovery import register as _rg
    from src.discovery import store as _st
    from src.tcg.lottery import manual as _manual
    write = _registration_mode(dry_run, confirm)
    single = [product, start, end]
    if spec and any(v is not None for v in single):
        click.echo("  中止: --spec と --product / --start / --end は同時に使えません", err=True)
        raise SystemExit(1)
    if not spec and any(v is None for v in single):
        click.echo("  中止: --product・--start・--end をそろえるか、--spec を指定してください", err=True)
        raise SystemExit(1)
    items = _load_event_spec(spec) if spec else [{"product": product, "start": start, "end": end}]
    now = _event_now()
    led = _discovery_dir() / _st.EVENT_FILE
    store = _st.load(led)
    rec = store["candidates"].get(candidate_id)
    if rec is None:
        click.echo("  中止: 告知の候補が台帳にありません", err=True)
        raise SystemExit(1)
    path = _manual.MANUAL_CSV
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    try:                                                   # 自動で集めた抽選とも重ねない
        import json as _json
        collected = _json.loads((PROJECT_ROOT / "exports" / "tcg" / "lotteries.json").read_text(encoding="utf-8"))
        collected = collected.get("items") or []
    except (OSError, ValueError, AttributeError):
        collected = []
    plan = _rg.plan_events(rec, old, items, official_page_checked=official_page_checked, now=now,
                           existing_events=collected)
    click.echo(f"  候補: {candidate_id} {rec.get('title')}（{rec.get('status')}）  登録案: {len(items)}件")
    if plan["errors"]:
        for e in plan["errors"]:
            click.echo(f"  中止: {e}", err=True)
        click.echo("  （CSV・台帳とも変えていません。1件でも誤りがあるので、どの商品も登録していません）", err=True)
        raise SystemExit(1)
    click.echo("  CSV の差分:")
    click.echo(plan["diff"])
    from src.tcg.models import parse_dt as _pdt
    if any((_pdt(i["start"]) or now) <= now for i in items):
        click.echo("  注意: 受付はもう始まっています。登録すると直後から受付中・公式確認済みとして LP に出ます"
                   "（日程を公式ページでもう一度確かめてから --confirm）。")
    click.echo("  受付中かどうかは、この日程と今の時刻から決まります（登録で受付中にはしません）。外部には送信しません"
               "（公式確認済みとして LP の抽選の表示・抽選の通知の候補には入ります）。")
    if not write:
        click.echo("  （見込みだけ表示しました。CSV に書くときは --confirm を付けて再実行してください）")
        return
    ok, why = _registration_in_sync(path, led, candidate_id)
    if not ok:
        click.echo(f"  中止: {why}", err=True)
        raise SystemExit(1)
    try:
        _rg.write_events(path, old, plan)
    except (OSError, ValueError) as e:
        click.echo(f"  中止: {e}（CSV は元のままです）", err=True)
        raise SystemExit(1)
    for rid in plan["registered_ids"]:
        _st.mark_registered(store, candidate_id, now=now, target=_rg.EVENT_TARGET, registered_id=rid)
    _save_ledger_or_restore(led, store, path, old)
    _print_registration_followup([_rg.EVENT_TARGET, f"exports/discovery/{_st.EVENT_FILE}"],
                                 " / ".join(plan["registered_ids"]))


def _save_ledger_or_restore(led, store, target, old_text) -> None:
    """台帳の保存に失敗したら、書いた正本を元に戻して止める（正本と台帳をずらさない）。"""
    from src.discovery import store as _st
    from src.utils.atomic_write import write_text_atomic
    try:
        _st.save(led, store)
    except (OSError, TypeError, ValueError) as e:
        write_text_atomic(target, old_text)
        click.echo(f"  中止: 台帳を保存できません（{e}）。正本は元に戻しました", err=True)
        raise SystemExit(1)


def _print_registration_followup(files, registered_id) -> None:
    """登録の後にすること（commit / push は人が行う。戻すときは正本の差分を戻す）。"""
    click.echo(f"  登録しました: {registered_id}（commit / push はしていません）")
    click.echo("  差分を確かめてから、この2つのファイルだけをコミットし、CI の実行中でないことを確かめて push してください:")
    click.echo(f"    git diff -- {' '.join(files)}")
    click.echo(f"    git commit -m \"発見の候補を正本に登録: {registered_id}\" -- {' '.join(files)}")
    click.echo("    git push origin tcg-push:main")
    click.echo(f"  取り消すとき: コミット前は git checkout -- {' '.join(files)}／コミット後は正本（{files[0]}）の"
               "その差分だけを戻してコミットする（台帳は CI の生成で変わるので戻さない。次の discover が台帳の候補を"
               "確認待ちに戻す）")


@cli.command("rank-product-candidates")
@click.option("--fetch-buyback", is_flag=True, help="既存の買取の取得元（買取商店）のまとめのページと上位の機種の価格表を取得する")
@click.option("--max-family-pages", default=1, type=click.IntRange(0, 2), help="価格表を読む機種の数（既定 1・最大 2）")
def rank_product_candidates(fetch_buyback, max_family_pages):
    """確認待ちの Apple の候補に優先順位の点を付ける（Phase 30。運営者向け。登録・承認はしない）。

    点は決まった計算式（src/discovery/priority.py）。売値は既存の買取の取得元の実際の行だけ（推測しない）。
    結果は exports/discovery/priority.json（取得したときだけ書く。取得の時刻つき。CI では実行しない。commit / push は
    しない: 管理画面に出すときは人が差分を見てコミットする）。
    """
    from datetime import datetime as _dt
    from src.collectors.buyback_kaitori_shouten import parse_rows
    from src.discovery import priority as _pr
    from src.discovery import store as _st
    from src.tcg.models import JST as _JST
    from src.utils.atomic_write import write_json_atomic
    now = _dt.now(tz=_JST)
    out = _discovery_dir()
    cands = _st.load(out / _st.PRODUCT_FILE)["candidates"]
    ev = {"index_url": _pr.INDEX_URL, "index_status": "not_fetched", "families": {}, "rows": [], "fetches": []}
    if fetch_buyback:
        # 別のプロセス（前回の実行）からの間隔も守る（取得の間隔の記録はプロセスの中だけなので、前回の取得の時刻で確かめる）
        try:
            import json as _json
            prev = _json.loads((out / "priority.json").read_text(encoding="utf-8"))
            fetches = (prev.get("evidence") or {}).get("fetches") or []
            last = max(_dt.fromisoformat(f["fetched_at"]) for f in fetches)
            # ブロックされた後は 24時間取り直さない（回避しない）
            limit = 86400 if any(f.get("status") == "blocked" for f in fetches) else _PRIORITY_MIN_INTERVAL_SEC
            wait = limit - (now - last).total_seconds()
        except (OSError, ValueError, KeyError, TypeError):
            wait = 0
        if wait > 0:
            click.echo(f"  中止: 前回の取得から間隔があいていません（ブロックの後は24時間・通常は {_PRIORITY_MIN_INTERVAL_SEC}秒。"
                       f"あと {int(wait) + 1}秒）", err=True)
            raise SystemExit(1)
        def get(url, kind):
            html, err = _priority_fetch(url)
            st_ = "ok" if html else ("blocked" if err in _PRIORITY_BLOCKED else "failed")
            ev["fetches"].append({"url": url, "kind": kind, "status": st_, "reason": err or "",
                                  "fetched_at": _dt.now(tz=_JST).isoformat(timespec="seconds")})
            return html, st_
        html, ev["index_status"] = get(_pr.INDEX_URL, "index")
        if html:
            summary = [list(r) for r in parse_rows(html)]
            ev["rows"] = [r + ["index"] for r in summary]
            for fam, url in _pr.index_families(html).items():
                ev["families"][fam] = {"category_url": url, "listed_in_index": True, "status": None}
            # 点の高い機種から、価格表を max_family_pages 件だけ読む（全色・全容量を確かめる）
            order = []
            for r in _pr.rank(cands, ev, now=now)["ranked"]:
                f = _pr.family_key(r["model"])
                if f in ev["families"] and f not in order:
                    order.append(f)
            for i, f in enumerate(order[:max_family_pages]):
                page, st_ = get(ev["families"][f]["category_url"], "category")
                ev["families"][f]["status"] = st_
                if page:
                    ev["rows"] += [list(r) + ["category"] for r in parse_rows(page)]
                if st_ != "ok":
                    # ブロック・失敗したら同じ取得元をそれ以上読まない（ブロックは記録を残す。回避・再試行しない）
                    for g in order[i + 1:max_family_pages]:
                        ev["families"][g]["status"] = "blocked" if st_ == "blocked" else "not_fetched"
                    break
    res = _pr.rank(cands, ev, now=now)
    # 公開のリポジトリに入るので、取得元の行は丸ごと残さない（候補に一致した行は各候補の buyback_rows に残る）
    saved_ev = {k: v for k, v in ev.items() if k != "rows"}
    saved_ev["rows_count"] = len(ev["rows"])
    rep = {"generated_at": now.isoformat(timespec="seconds"), "evidence": saved_ev, **res,
           "note": "運営者向けの優先順位（顧客向けの利益ではない）。売値は取得した実際の行だけ。登録は人が1件ずつ"}
    if fetch_buyback:
        write_json_atomic(out / "priority.json", rep)     # 取得なしの実行では前回の取得の記録を上書きしない
    click.echo(f"{'順位':>3} {'候補':<20} {'商品':<26} {'公式':>9} {'買取':>9} {'差':>8} {'点':>4} 理由")
    for r in res["ranked"]:
        click.echo(f"{r['rank']:>3} {r['candidate_id']:<20} {r['product_name']:<26} "
                   f"{(r['official_price'] or 0):>9,} {(r['buyback_sell'] or 0):>9,} "
                   f"{(r['spread'] if r['spread'] is not None else 0):>8,} {r['score']:>4} "
                   f"{r['buyback_state']} {','.join(r['reasons'])}")
    click.echo(f"  除外 {len(res['excluded'])}件（登録済み・一致・STALE など）。取得 {len(ev['fetches'])}回。"
               "登録はしていません（承認 → 見込み → 登録を1件ずつ）")
    click.echo("  priority.json を書きました（管理画面の「候補の確認の順番」に出す。人が差分を見てコミットする）"
               if fetch_buyback else "  （取得なしなので priority.json は書いていません）")


from src.collectors.polite import CUTOFF_IMMEDIATE as _PRIORITY_BLOCKED  # noqa: E402  ブロック・規約上の拒否（共通の正本）


_PRIORITY_MIN_INTERVAL_SEC = 90       # 買取商店の取得の間隔（config/sources.yaml の src_kaitori_shouten と同じ）


def _priority_fetch(url: str):
    """取得の共通の作法（robots.txt・間隔・正直な User-Agent・リダイレクトをたどらない）で1回取得する。

    間隔は取得元の設定（src_kaitori_shouten の rate_limit_sec）で先に待つ（共通の既定 60秒より長い）。
    """
    import sys as _sys
    from src.collectors import polite
    if str(PROJECT_ROOT / "scripts") not in _sys.path:
        _sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    import recheck_official
    if url.startswith("https://www.kaitorishouten-co.jp/"):
        polite.polite_wait(url, "src_kaitori_shouten")
    return recheck_official._fetch(url)


@cli.command("discover")
@click.option("--skip-apple", is_flag=True, help="Apple 公式を読まない（TCG の生成物だけで候補を作る）")
def discover(skip_apple):
    """新商品・新しいイベントの発見の候補を作る（Phase 27。読むだけ・正本に登録しない・送信しない）。

    Apple 公式（iPhone）の販売中の商品と正本を照合し、正本に無い機種・容量を PENDING_REVIEW の候補にする。
    TCG の生成物から、日程の無い告知・予約 / 先着 / 再販の告知・発売の予定・公式の一覧の商品を候補にする。
    台帳は exports/discovery/。失敗しても正本は変えない（報告だけ）。
    """
    import json as _json
    import os as _os
    from datetime import datetime as _dt
    from src.discovery import apple as _apple
    from src.discovery import store as _st
    from src.discovery import tcg as _tcg
    from src.tcg.models import JST as _JST
    from src.utils.atomic_write import write_json_atomic
    now = _dt.now(tz=_JST)
    out = Path(_os.environ.get("DISCOVERY_DIR") or PROJECT_ROOT / "exports" / "discovery")
    rep = {"generated_at": now.isoformat(timespec="seconds"), "apple": {}, "tcg": {}, "errors": []}
    if not skip_apple:
        try:
            a = _apple.run(out, PROJECT_ROOT / "config" / "products.yaml", now=now)
            rep["apple"] = {k: v for k, v in a.items() if k != "store"}
        except Exception as exc:  # noqa: BLE001
            rep["errors"].append(f"apple:{type(exc).__name__}")       # 発見の失敗は報告だけ（正本は変えない）
    try:
        rep["tcg"] = _tcg.run(PROJECT_ROOT / "exports" / "tcg", out, now=now)
    except Exception as exc:  # noqa: BLE001
        rep["errors"].append(f"tcg:{type(exc).__name__}")
    pcs, evs = _st.load(out / _st.PRODUCT_FILE), _st.load(out / _st.EVENT_FILE)
    try:
        rep["reopened"] = _reconcile_registered(out, pcs, evs, now)   # 登録を戻した候補を確認待ちに（Phase 28）
    except Exception as exc:  # noqa: BLE001
        rep["errors"].append(f"reconcile:{type(exc).__name__}")
    pc, ec = _st.counts(pcs), _st.counts(evs)
    apple_c = [c for c in pcs["candidates"].values() if c.get("source") == _apple.SOURCE]
    rep["metrics"] = {
        "product_candidates": sum(1 for c in pcs["candidates"].values() if c.get("status") != _st.MATCHED_EXISTING),
        "new_product_candidates": sum(1 for c in pcs["candidates"].values() if c.get("status") in _st.OPEN_REVIEW),
        "pending_review": pc[_st.PENDING_REVIEW], "review_required": pc[_st.REVIEW_REQUIRED],
        "matched_existing": pc[_st.MATCHED_EXISTING], "approved": pc[_st.APPROVED], "rejected": pc[_st.REJECTED],
        "registered": pc[_st.REGISTERED], "stale": pc[_st.STALE],
        "unknown_official_products": sum(len(c.get("part_numbers") or []) for c in apple_c
                                         if c.get("status") in _st.OPEN_REVIEW),
        "apple_candidates": sum(1 for c in apple_c if c.get("status") in _st.OPEN_REVIEW),
        "tcg_products": sum(1 for c in pcs["candidates"].values() if c.get("genre") == "tcg"),
        "event_candidates": len(evs["candidates"]),
        "review_required_announcements": ec[_st.ANNOUNCEMENT_REVIEW_REQUIRED],
        "matched_events": ec[_st.MATCHED_EVENT], "stale_events": ec[_st.STALE],
        "approved_events": ec[_st.APPROVED], "registered_events": ec[_st.REGISTERED]}
    rep["sources"] = (rep.get("tcg") or {}).get("sources") or {}
    write_json_atomic(out / "latest.json", rep)
    try:
        n = _st.mirror_to_db(pcs, Path(_get_db().db_path))    # 既存の product_candidates の表に写す
    except Exception:  # noqa: BLE001
        n = 0
    m, s = rep["metrics"], rep["sources"]
    lines = [f"Product discovery: new {m['apple_candidates']} (Apple) / pending {m['pending_review']} / "
             f"review required {m['review_required']} / matched {m['matched_existing']} / approved {m['approved']} / "
             f"registered {m['registered']} / rejected {m['rejected']} / unknown SKU {m['unknown_official_products']}",
             f"TCG discovery: events {m['event_candidates']} / review required {m['review_required_announcements']} / "
             f"products {m['tcg_products']} / blocked {s.get('blocked')} / robots unreachable {s.get('robots_unreachable')} / "
             f"implemented {s.get('implemented')} of {s.get('configured')}",
             f"Apple: list {rep['apple'].get('list_status', 'skipped')} / checked {rep['apple'].get('checked', [])} / "
             f"errors {rep['apple'].get('errors', {})}",
             f"canonical changes: 0 / external sends: 0 / db mirror: {n}"]
    if any((rep.get("reopened") or {}).values()):
        lines.append(f"registered but not in canonical (reopened): {rep['reopened']}")
    if rep["errors"]:
        lines.append(f"errors: {rep['errors']}")
    for ln in lines:
        click.echo(ln)
    summary = _os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("### 新商品・新しいイベントの発見（Phase 27）\n\n" + "\n".join(f"- {ln}" for ln in lines) + "\n")
        except OSError:
            pass
    click.echo(_json.dumps({"errors": rep["errors"]}, ensure_ascii=False))


def _reconcile_registered(out: Path, pcs: dict, evs: dict, now) -> dict:
    """台帳の REGISTERED を正本（products.yaml・手で確認した抽選の CSV）と照らし合わせる（取得の成否に依らない）。"""
    import csv as _csv
    from src.discovery import store as _st
    from src.tcg.lottery import manual as _manual
    ids = {str(p.get("id")) for p in (_load_yaml("products.yaml") or {}).get("products") or [] if isinstance(p, dict)}
    from src.discovery import register as _rg0
    # 無い・読めない・形式不正の CSV は rows=None（登録状態を変えない）。正常なヘッダだけの CSV は []（全部外れた）
    rows, _csv_state = _rg0.read_manual_rows(_manual.MANUAL_CSV)
    # 告知は店・URL・商品で照らし合わせる（延期で CSV の開始日時を直しても確認待ちに戻さない。同じ告知の商品が一部だけ
    # 外れたら、残りの商品は登録済みのまま。すべて外れたら確認待ちに戻す）
    from src.discovery import register as _rg
    n_p = _st.reconcile_registered(pcs, ids, now=now, reopen_status=_st.PENDING_REVIEW)
    ev = _rg.reconcile_event_registrations(evs, rows, now=now, reopen_status=_st.ANNOUNCEMENT_REVIEW_REQUIRED)
    n_e = ev["reopened"]
    if n_p:
        _st.save(out / _st.PRODUCT_FILE, pcs)
    if n_e or ev["pruned"]:
        _st.save(out / _st.EVENT_FILE, evs)
    return {"products": n_p, "events": n_e, "events_pruned": ev["pruned"]}


# ---- Phase 5: 自動巡回 ----


@cli.command("discover-engine")
@click.option("--apply", is_flag=True, help="台帳と .private/discovery/ に書く（既定は dry-run）")
@click.option("--bootstrap", is_flag=True, help="初回の取得元でも Lead を作る（既定は基準づくりだけ）")
@click.option("--config", "config_path", type=click.Path(path_type=Path), default=None)
@click.option("--registry", "use_registry", is_flag=True,
              help="公式ソースのレジストリのお知らせ一覧も読む（robots.txt の確認だけで、利用規約は未確認の取得元を含む）")
@click.option("--search", "search_spec", default=None,
              help="商品起点の検索の Provider。今は fixture:<JSON のパス>（通信しないサンプル）だけ。外部の検索 API は未接続")
@click.option("--queries-only", is_flag=True, help="商品起点のクエリの数と段の内訳だけを出す（検索も取得もしない）")
@click.option("--max-queries", type=int, default=75, show_default=True, help="1 回の実行で使うクエリの上限（超えた分は次の日へ）")
def discover_engine(apply, bootstrap, config_path, use_registry, search_spec, queries_only, max_queries):
    """発見のエンジン（公式ドメインの sitemap・RSS・一覧の差分だけ。検索 API・LLM は使わない）。候補を作るだけで公開・登録しない。件数だけを出す。"""
    import json as _json
    from datetime import datetime as _dt
    from src.discovery.engine.run import run_engine
    from src.tcg.models import JST as _JST
    from src.discovery.engine.search import queries as _q
    now = _dt.now(tz=_JST)
    reg = _json.loads((PROJECT_ROOT / "exports" / "tcg" / "pokemon_registry.json").read_text(encoding="utf-8"))
    lots = _json.loads((PROJECT_ROOT / "exports" / "tcg" / "lotteries.json").read_text(encoding="utf-8"))
    qs = _q.build_queries(_q.select_products(reg.get("products") or [], lots.get("items") or [], today=now.date()),
                          today=now.date())
    use, later = _q.apply_budget(qs, max_per_day=max_queries, today=now.date())
    if queries_only:
        from collections import Counter as _C
        click.echo(_json.dumps({"queries_total": len(qs), "use_today": len(use), "carried_over": len(later),
                                "by_tier": dict(_C(q.tier for q in qs)), "by_purpose": dict(_C(q.purpose for q in qs))},
                               ensure_ascii=False, indent=2))
        return
    provider = None
    if search_spec:
        kind, _, path = search_spec.partition(":")
        if kind != "fixture" or not path:
            raise click.BadParameter("--search は fixture:<パス> だけ（外部の検索 API は未接続）")
        from src.discovery.engine.search.fixture import FixtureSearchProvider
        provider = FixtureSearchProvider(path)
    rep = run_engine(now=now, apply=apply, bootstrap=bootstrap, config_path=config_path,
                     use_registry=use_registry, search_provider=provider, queries=use if provider else None)
    click.echo(_json.dumps({k: v for k, v in rep.items() if not k.startswith("_")}, ensure_ascii=False, indent=2))

@cli.command("run-once")
def run_once():
    """全体を1回実行（official→stock→price→score→dispatch→scan）。"""
    from src.orchestrator import Orchestrator
    click.echo("=== run-once START ===")
    orch = Orchestrator()
    results = orch.run_once()
    orch.close()
    click.echo(f"\n=== run-once DONE ===")
    click.echo(f"  Official:    {results['official']} observations")
    click.echo(f"  Stock:       {results['stock']} observations")
    click.echo(f"  Price:       {results['price']} observations")
    click.echo(f"  Scored:      {results['scored']} alerts")
    click.echo(f"  Dispatched:  {results['dispatched']} alerts sent")
    click.echo(f"  Candidates:  {results['candidates']} new")
    click.echo(f"  Errors:      {results['errors']}")


@cli.command("run-stock-check")
def run_stock_check():
    """在庫・抽選系Collectorのみ実行。"""
    from src.orchestrator import Orchestrator
    click.echo("Running stock check...")
    orch = Orchestrator()
    r = orch.run_stock_check()
    orch.close()
    click.echo(f"  Success: {r['success']}, Errors: {r['errors']}, Skipped: {r['skipped']}")


@cli.command("run-price-check")
def run_price_check():
    """価格・相場系Collectorのみ実行。"""
    from src.orchestrator import Orchestrator
    click.echo("Running price check...")
    orch = Orchestrator()
    r = orch.run_price_check()
    orch.close()
    click.echo(f"  Success: {r['success']}, Errors: {r['errors']}, Skipped: {r['skipped']}")


@cli.command("collect-official")
def collect_official():
    """公式ストアの定価・在庫を収集する（apple/ricoh/fujifilm/canon/nikon/sony）。

    source config(target_url) が未設定の商品×ソースは安全にスキップする。
    日次CIで公式定価を自動更新するためのエントリ（クラウドIPブロック時も継続）。
    """
    from src.orchestrator import Orchestrator, OFFICIAL_SOURCES
    click.echo("Collecting official prices...")
    orch = Orchestrator()
    r = orch.run_collectors(OFFICIAL_SOURCES & set(COLLECTOR_MAP.keys()))
    orch.close()
    click.echo(f"  Success: {r['success']}, Errors: {r['errors']}, Skipped: {r['skipped']}")


@cli.command("run-product-scan")
def run_product_scan():
    """新製品候補スキャンのみ実行。"""
    from src.orchestrator import Orchestrator
    click.echo("Running product scan...")
    orch = Orchestrator()
    n = orch.run_product_scan()
    orch.close()
    click.echo(f"  New candidates: {n}")


@cli.command("dispatch-pending")
def dispatch_pending():
    """未送信S/Aアラートを通知送信。"""
    from src.orchestrator import Orchestrator
    click.echo("Dispatching pending alerts...")
    orch = Orchestrator()
    n = orch.run_dispatch()
    orch.close()
    click.echo(f"  Dispatched: {n} alerts")


@cli.command("start-scheduler")
def start_scheduler_cmd():
    """APSchedulerを起動して常駐する（Ctrl+Cで停止）。"""
    from src.scheduler import start_scheduler
    click.echo("Starting scheduler (Ctrl+C to stop)...")
    click.echo("Jobs: stock(15min), price(60min), score(15min), dispatch(5min), scan(3h)")
    start_scheduler()


@cli.command("scheduler-status")
def scheduler_status():
    """スケジューラの実行状態を表示する。"""
    from src.scheduler import get_scheduler_status
    status = get_scheduler_status()

    running = status.get("scheduler_running", False)
    click.echo(f"\n{'='*60}")
    click.echo(f" Scheduler: {'🟢 RUNNING' if running else '🔴 STOPPED'}")
    click.echo(f" Updated:   {status.get('updated_at', 'N/A')}")
    click.echo(f"{'='*60}")

    jobs = status.get("jobs", {})
    if jobs:
        click.echo(f"\n  {'Job':<20} {'Status':<10} {'Last Run':<25} Details")
        click.echo(f"  {'─'*70}")
        for name, info in jobs.items():
            if name.startswith("_"):
                continue
            s = info.get("status", "?")
            icon = "✅" if s == "success" else "❌" if s == "error" else "⏳"
            click.echo(
                f"  {name:<20} {icon} {s:<8} {info.get('last_run', 'N/A'):<25} "
                f"{info.get('details', '')}"
            )
    else:
        click.echo("\n  No job history. Run 'start-scheduler' or 'run-once' first.")

    # ヘルスチェック
    click.echo(f"\n  Source Health:")
    db = _get_db()
    try:
        db.init_schema()
        rows = db.connection.execute(
            """SELECT h.source_id, h.consecutive_errors, h.auto_disabled,
                      h.last_success_at, h.last_error_at
               FROM source_health h
               INNER JOIN sources s ON s.id = h.source_id
               ORDER BY h.source_id"""
        ).fetchall()
        if rows:
            for r in rows:
                icon = "⚠️" if r["auto_disabled"] else ("❌" if r["consecutive_errors"] >= 3 else "✅")
                click.echo(
                    f"    {icon} {r['source_id']:<25} errors={r['consecutive_errors']} "
                    f"disabled={'Yes' if r['auto_disabled'] else 'No'}"
                )
        else:
            click.echo("    No health data yet.")
    finally:
        db.close()

    click.echo(f"\n{'='*60}\n")


# ---- Phase 6: 速報コンテンツ ----

@cli.command("generate-posts")
def generate_posts():
    """S/Aアラートからチャネル別投稿テンプレートを生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.publish.template_generator import TemplateGenerator
        gen = TemplateGenerator(repository=repo)

        items = gen.generate_from_alerts()
        items += gen.generate_from_candidates()

        for item in items:
            repo.insert_publish_item(item)

        click.echo(f"Generated {len(items)} posts:")
        by_ch = {}
        for i in items:
            by_ch[i.channel] = by_ch.get(i.channel, 0) + 1
        for ch, n in sorted(by_ch.items()):
            click.echo(f"  {ch}: {n}")
    finally:
        db.close()


@cli.command("list-publish-queue")
@click.option("--channel", "-c", default=None, help="x/threads/line/discord/note")
@click.option("--status", "-s", default=None, help="draft/approved/published/rejected")
@click.option("--limit", "-n", default=20)
def list_publish_queue(channel, status, limit):
    """投稿キュー一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        items = repo.list_publish_queue(channel=channel, status=status, limit=limit)
        if not items:
            click.echo("No items in publish queue.")
            return
        click.echo(f"\n{'='*90}\n 投稿キュー ({len(items)} 件)\n{'='*90}")
        for i in items:
            icon = {"draft": "📝", "approved": "✅", "published": "📤", "rejected": "❌"}.get(i.status, "❓")
            click.echo(f"  {icon} [{i.channel:>8}] [{i.rank or '-'}] {i.title[:50]}")
            click.echo(f"    ID: {i.id}  status: {i.status}  {i.generated_at.strftime('%Y-%m-%d %H:%M')}")
        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("show-publish-item")
@click.option("--item-id", required=True)
def show_publish_item(item_id):
    """投稿アイテムの詳細を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        item = repo.get_publish_item(item_id)
        if not item:
            click.echo(f"Item not found: {item_id}")
            sys.exit(1)
        click.echo(f"\n{'='*60}")
        click.echo(f"ID:      {item.id}")
        click.echo(f"Channel: {item.channel}")
        click.echo(f"Rank:    {item.rank or '---'}")
        click.echo(f"Status:  {item.status}")
        click.echo(f"Title:   {item.title}")
        click.echo(f"Tags:    {item.hashtags}")
        click.echo(f"{'='*60}")
        click.echo(item.body)
        click.echo(f"{'='*60}\n")
    finally:
        db.close()


@cli.command("approve-publish-item")
@click.option("--item-id", required=True)
def approve_publish_item(item_id):
    """投稿アイテムを承認する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_publish_item_status(item_id, "approved")
        click.echo(f"✅ Approved: {item_id}")
    finally:
        db.close()


@cli.command("reject-publish-item")
@click.option("--item-id", required=True)
def reject_publish_item(item_id):
    """投稿アイテムを却下する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_publish_item_status(item_id, "rejected")
        click.echo(f"❌ Rejected: {item_id}")
    finally:
        db.close()


@cli.command("generate-weekly-report")
def generate_weekly_report():
    """過去7日間の週間レポートを生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.publish.report_generator import ReportGenerator
        gen = ReportGenerator(repository=repo)
        item = gen.generate_weekly_report()
        repo.insert_publish_item(item)
        click.echo(f"Weekly report generated:")
        click.echo(f"  ID: {item.id}")
        click.echo(f"  Title: {item.title}")
        click.echo(f"  Channel: {item.channel}")
        click.echo(f"\nPreview (first 500 chars):")
        click.echo(item.body[:500])
        click.echo("...")
    finally:
        db.close()


# ---- Phase 7A: 市場横断比較 ----

@cli.command("scan-category")
@click.option("--category", "-c", required=True, help="camera/apple/game/pc/all")
def scan_category(category):
    """カテゴリ内全商品の市場比較を実行し、プレ値候補を検出する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.category_scanner import CategoryScanner
        scanner = CategoryScanner(repository=repo)
        result = scanner.scan(category=category)

        click.echo(f"\n{'='*90}")
        click.echo(f" カテゴリスキャン: {category}")
        click.echo(f" 商品数: {result['total_products']} / プレ値候補: {result['premium_candidates']}")
        click.echo(f"{'='*90}")

        for snap in result["snapshots"]:
            prem = f"+{snap.premium_gap_percent}%" if snap.premium_gap_percent else "---"
            method = snap.sale_method or "---"
            click.echo(
                f"  {snap.product_name[:30]:<32} "
                f"official=¥{snap.official_price_jpy or 0:>8,} "
                f"used=¥{snap.domestic_used_price_jpy or 0:>8,} "
                f"buyback=¥{snap.domestic_buyback_price_jpy or 0:>8,} "
                f"prem={prem:>7} method={method:<10} "
                f"score={snap.overall_score:.2f}"
            )

        if result["detected"]:
            click.echo(f"\n  {'─'*80}")
            click.echo(f"  プレ値候補:")
            for d in result["detected"]:
                snap = d["snapshot"]
                click.echo(f"    ★ {snap.product_name} (score={snap.overall_score:.2f})")
                for r in d["reasons"]:
                    click.echo(f"      - {r}")

        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("compare-market")
@click.option("--product", "-p", default=None, help="商品 (例: gr4)")
@click.option("--candidate-id", default=None, help="候補ID")
@click.option("--user-level", "-u", default=None, help="beginner/advanced")
def compare_market(product, candidate_id, user_level):
    """商品の市場横断比較を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.comparator import MarketComparator
        comp = MarketComparator(repository=repo)

        if product:
            pid = _resolve_product_id(product)
            prod = repo.get_product(pid)
            if not prod:
                click.echo(f"Product not found: {pid}")
                sys.exit(1)
            snap = comp.compare_product(prod)
        elif user_level:
            # user_levelのみ指定 → 該当レベルの全snapshots表示
            snaps = repo.list_market_snapshots(user_level=user_level, limit=30)
            if not snaps:
                click.echo(f"No snapshots for user_level={user_level}. Run 'scan-category --category all' first.")
                return
            level_label = "初心者向け" if user_level == "beginner" else "上級者向け"
            click.echo(f"\n{'='*110}")
            click.echo(f" 市場比較 [{level_label}] ({len(snaps)} 件)")
            click.echo(f"{'='*110}")
            click.echo(
                f"  {'商品':<30} {'定価':>10} {'買取':>10} {'中古':>10} {'利益':>10} "
                f"{'難易度':>6} {'初心者':>6} {'Level':<20} {'Action':<15}"
            )
            click.echo(f"  {'─'*105}")
            for s in snaps:
                profit = ""
                if s.official_price_jpy and s.domestic_buyback_price_jpy and s.domestic_buyback_price_jpy > s.official_price_jpy:
                    profit = f"+¥{s.domestic_buyback_price_jpy - s.official_price_jpy:,}"
                elif s.premium_gap_jpy:
                    profit = f"+¥{s.premium_gap_jpy:,}"
                click.echo(
                    f"  {s.product_name[:28]:<30} "
                    f"¥{s.official_price_jpy or 0:>8,} "
                    f"¥{s.domestic_buyback_price_jpy or 0:>8,} "
                    f"¥{s.domestic_used_price_jpy or 0:>8,} "
                    f"{profit:>10} "
                    f"{s.difficulty_score:>6.2f} "
                    f"{s.beginner_score:>6.2f} "
                    f"{s.user_level:<20} "
                    f"{s.recommended_action:<15}"
                )
            click.echo(f"\n{'='*110}\n")
            return
        else:
            click.echo("--product or --user-level required")
            sys.exit(1)

        click.echo(f"\n{'='*60}")
        click.echo(f" 市場比較: {snap.product_name}")
        click.echo(f"{'='*60}")
        click.echo(f"  カテゴリ:     {snap.category}")
        click.echo(f"  ブランド:     {snap.brand}")
        click.echo(f"  公式定価:     ¥{snap.official_price_jpy:,}" if snap.official_price_jpy else "  公式定価:     不明")
        click.echo(f"  国内中古:     ¥{snap.domestic_used_price_jpy:,}" if snap.domestic_used_price_jpy else "  国内中古:     データなし")
        click.echo(f"  国内買取:     ¥{snap.domestic_buyback_price_jpy:,}" if snap.domestic_buyback_price_jpy else "  国内買取:     データなし")
        click.echo(f"  海外(JPY):    ¥{snap.overseas_price_jpy:,}" if snap.overseas_price_jpy else "  海外:         データなし")
        click.echo(f"  プレ値差額:   +¥{snap.premium_gap_jpy:,} (+{snap.premium_gap_percent}%)" if snap.premium_gap_jpy else "  プレ値差額:   なし")
        click.echo(f"  在庫:         {snap.stock_status or '不明'}")
        click.echo(f"  販売方式:     {snap.sale_method}")
        click.echo(f"\n  --- スコア ---")
        click.echo(f"  premium:     {snap.premium_score:.2f}")
        click.echo(f"  scarcity:    {snap.scarcity_score:.2f}")
        click.echo(f"  liquidity:   {snap.liquidity_score:.2f}")
        click.echo(f"  overseas:    {snap.overseas_gap_score:.2f}")
        click.echo(f"  confidence:  {snap.source_confidence:.2f}")
        click.echo(f"  OVERALL:     {snap.overall_score:.2f}")
        click.echo(f"\n  --- 初心者/上級者評価 ---")
        click.echo(f"  beginner:    {snap.beginner_score:.2f}")
        click.echo(f"  difficulty:  {snap.difficulty_score:.2f}")
        click.echo(f"  beg_profit:  {snap.beginner_profit_score:.2f}")
        click.echo(f"  user_level:  {snap.user_level or '未分類'}")
        click.echo(f"  action:      {snap.recommended_action or '---'}")
        click.echo(f"\n{'='*60}\n")
    finally:
        db.close()


@cli.command("list-market-snapshots")
@click.option("--category", "-c", default=None)
@click.option("--limit", "-n", default=30)
def list_market_snapshots(category, limit):
    """市場比較スナップショット一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        snaps = repo.list_market_snapshots(category=category, limit=limit)
        if not snaps:
            click.echo("No snapshots. Run 'scan-category' first.")
            return
        click.echo(f"\n{'='*100}")
        click.echo(f"  {'Product':<30} {'Official':>10} {'Used':>10} {'Buyback':>10} {'Prem%':>7} {'Method':<10} {'Score':>6}")
        click.echo(f"  {'─'*95}")
        for s in snaps:
            prem = f"+{s.premium_gap_percent}%" if s.premium_gap_percent else "---"
            click.echo(
                f"  {s.product_name[:28]:<30} "
                f"¥{s.official_price_jpy or 0:>8,} "
                f"¥{s.domestic_used_price_jpy or 0:>8,} "
                f"¥{s.domestic_buyback_price_jpy or 0:>8,} "
                f"{prem:>7} {s.sale_method:<10} {s.overall_score:>6.2f}"
            )
        click.echo(f"\n{'='*100}\n")
    finally:
        db.close()


@cli.command("list-premium-candidates")
@click.option("--limit", "-n", default=30)
def list_premium_candidates(limit):
    """プレ値候補一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        snaps = repo.list_premium_candidates_with_snapshots(limit=limit)
        if not snaps:
            click.echo("No premium candidates. Run 'scan-category --category all' first.")
            return
        click.echo(f"\n{'='*100}")
        click.echo(f" プレ値候補 ({len(snaps)} 件)")
        click.echo(f"{'='*100}")
        for s in snaps:
            prem = f"+{s.premium_gap_percent}%" if s.premium_gap_percent else "---"
            click.echo(
                f"  ★ {s.product_name[:30]:<32} official=¥{s.official_price_jpy or 0:>8,} "
                f"prem={prem:>7} method={s.sale_method:<10} overall={s.overall_score:.2f}"
            )
        click.echo(f"\n{'='*100}\n")
    finally:
        db.close()


@cli.command("approve-premium-candidate")
@click.option("--candidate-id", required=True)
def approve_premium_candidate(candidate_id):
    """プレ値候補を承認する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_product_candidate_status(candidate_id, "approved")
        click.echo(f"✅ Approved: {candidate_id}")
    finally:
        db.close()


# ---- Phase 7B-2: 初心者向け/上級者向け候補 ----

@cli.command("list-beginner-candidates")
@click.option("--limit", "-n", default=30)
def list_beginner_candidates(limit):
    """初心者向けプレ値候補一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        snaps = repo.list_premium_candidates_with_snapshots(limit=limit, user_level="beginner")
        if not snaps:
            click.echo("初心者向け候補なし。'scan-category --category all' を実行してください。")
            return

        click.echo(f"\n{'='*110}")
        click.echo(f" 初心者向けプレ値候補 ({len(snaps)} 件)")
        click.echo(f"{'='*110}")
        click.echo(
            f"  {'商品':<30} {'定価':>10} {'買取':>10} {'想定利益':>10} "
            f"{'難易度':>6} {'初心者':>6} {'Level':<16} {'Action':<15}"
        )
        click.echo(f"  {'─'*105}")
        for s in snaps:
            profit = ""
            if s.official_price_jpy and s.domestic_buyback_price_jpy and s.domestic_buyback_price_jpy > s.official_price_jpy:
                profit = f"+¥{s.domestic_buyback_price_jpy - s.official_price_jpy:,}"
            icon = "🟢" if s.user_level == "beginner_easy" else "🟡"
            click.echo(
                f"  {icon} {s.product_name[:28]:<28} "
                f"¥{s.official_price_jpy or 0:>8,} "
                f"¥{s.domestic_buyback_price_jpy or 0:>8,} "
                f"{profit:>10} "
                f"{s.difficulty_score:>6.2f} "
                f"{s.beginner_score:>6.2f} "
                f"{s.user_level:<16} "
                f"{s.recommended_action:<15}"
            )
        click.echo(f"\n{'='*110}\n")
    finally:
        db.close()


@cli.command("list-advanced-candidates")
@click.option("--limit", "-n", default=30)
def list_advanced_candidates(limit):
    """上級者向けプレ値候補一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        snaps = repo.list_premium_candidates_with_snapshots(limit=limit, user_level="advanced")
        if not snaps:
            click.echo("上級者向け候補なし。'scan-category --category all' を実行してください。")
            return

        click.echo(f"\n{'='*110}")
        click.echo(f" 上級者向けプレ値候補 ({len(snaps)} 件)")
        click.echo(f"{'='*110}")
        click.echo(
            f"  {'商品':<30} {'定価':>10} {'中古':>10} {'プレ値差':>10} "
            f"{'難易度':>6} {'方式':<10} {'Level':<22} {'Action':<15}"
        )
        click.echo(f"  {'─'*105}")
        for s in snaps:
            prem = f"+¥{s.premium_gap_jpy:,}" if s.premium_gap_jpy else "---"
            method = s.sale_method or "---"
            icon = "🔴" if s.user_level == "expert_only" else "🟠"
            click.echo(
                f"  {icon} {s.product_name[:28]:<28} "
                f"¥{s.official_price_jpy or 0:>8,} "
                f"¥{s.domestic_used_price_jpy or 0:>8,} "
                f"{prem:>10} "
                f"{s.difficulty_score:>6.2f} "
                f"{method:<10} "
                f"{s.user_level:<22} "
                f"{s.recommended_action:<15}"
            )
        click.echo(f"\n{'='*110}\n")
    finally:
        db.close()


# ---- Phase 7B: CSVインポート・海外/フリマ表示 ----

@cli.command("import-market-csv")
@click.option("--file", "-f", "filepath", required=True, help="CSVファイルパス")
def import_market_csv(filepath):
    """市場価格CSVをインポートする。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.csv_importer import CSVImporter
        imp = CSVImporter(repository=repo)
        result = imp.import_file(str(PROJECT_ROOT / filepath) if not filepath.startswith("/") else filepath)
        click.echo(f"\nCSV Import Results:")
        click.echo(f"  Imported: {result['imported']}")
        click.echo(f"  Skipped:  {result['skipped']}")
        if result["errors"]:
            click.echo(f"  Errors:")
            for e in result["errors"]:
                click.echo(f"    {e}")
    finally:
        db.close()


@cli.command("list-overseas-prices")
@click.option("--limit", "-n", default=20)
def list_overseas_prices(limit):
    """海外価格一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        records = repo.list_price_history(price_type="overseas", limit=limit)
        if not records:
            click.echo("No overseas prices. Import via CSV or run eBay collector.")
            return
        click.echo(f"\n{'='*70}\n 海外価格 ({len(records)} 件)\n{'='*70}")
        for r in records:
            click.echo(f"  {r.recorded_at.strftime('%Y-%m-%d %H:%M'):<18} {r.product_id:<22} {r.source_id:<15} ¥{r.price:>10,}")
        click.echo(f"\n{'='*70}\n")
    finally:
        db.close()


@cli.command("list-flea-market-prices")
@click.option("--limit", "-n", default=20)
def list_flea_market_prices(limit):
    """フリマ/中古価格一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        records = repo.list_price_history(price_type="used", limit=limit)
        if not records:
            click.echo("No used prices.")
            return
        click.echo(f"\n{'='*70}\n 中古/フリマ価格 ({len(records)} 件)\n{'='*70}")
        for r in records:
            click.echo(f"  {r.recorded_at.strftime('%Y-%m-%d %H:%M'):<18} {r.product_id:<22} {r.source_id:<15} ¥{r.price:>10,}")
        click.echo(f"\n{'='*70}\n")
    finally:
        db.close()


# ---- Phase 8: 品質チェック・整備 ----

@cli.command("validate-data")
def validate_data_cmd():
    """データ整合性チェックを実行する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.pipeline.quality_checker import QualityChecker
        checker = QualityChecker(repository=repo)
        results = checker.validate_data()

        errors = [r for r in results if r["level"] == "error"]
        warnings = [r for r in results if r["level"] == "warning"]
        oks = [r for r in results if r["level"] == "ok"]

        click.echo(f"\n{'='*90}")
        click.echo(f" データ整合性チェック")
        click.echo(f"{'='*90}")

        if errors:
            click.echo(f"\n  ❌ ERRORS ({len(errors)} 件):")
            for r in errors:
                click.echo(f"    [{r['category']}] {r['message']}")

        if warnings:
            click.echo(f"\n  ⚠️  WARNINGS ({len(warnings)} 件):")
            for r in warnings:
                click.echo(f"    [{r['category']}] {r['message']}")

        if not errors and not warnings:
            click.echo(f"\n  ✅ データ整合性に問題なし")

        click.echo(f"\n  --- サマリ ---")
        click.echo(f"  Errors:   {len(errors)}")
        click.echo(f"  Warnings: {len(warnings)}")
        click.echo(f"  OK:       {len(oks)}")

        # beginner / advanced 品質チェックも実行
        beginner_results = checker.check_beginner_quality()
        advanced_results = checker.check_advanced_quality()

        b_issues = [r for r in beginner_results if r["level"] != "ok"]
        a_issues = [r for r in advanced_results if r["level"] != "ok"]

        if b_issues:
            click.echo(f"\n  ⚠️  初心者向け品質問題 ({len(b_issues)} 件):")
            for r in b_issues:
                click.echo(f"    {r['message']}")
                if r.get("should_downgrade"):
                    click.echo(f"      → beginner_watch への降格推奨")

        if a_issues:
            click.echo(f"\n  ⚠️  上級者向け品質問題 ({len(a_issues)} 件):")
            for r in a_issues:
                click.echo(f"    {r['message']}")

        b_ok = [r for r in beginner_results if r["level"] == "ok"]
        a_ok = [r for r in advanced_results if r["level"] == "ok"]
        if b_ok:
            click.echo(f"\n  ✅ 初心者向け品質OK: {len(b_ok)} 件")
        if a_ok:
            click.echo(f"  ✅ 上級者向け品質OK: {len(a_ok)} 件")

        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


@cli.command("recalc-market-scores")
@click.option("--fix-downgrade", is_flag=True, help="beginner_easy品質不足をbeginner_watchに降格する")
def recalc_market_scores(fix_downgrade):
    """既存market_snapshotsのスコアを再計算する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.comparator import MarketComparator
        comp = MarketComparator(repository=repo)

        snapshots = repo.list_all_market_snapshots_raw(limit=500)
        if not snapshots:
            click.echo("market_snapshotsなし。scan-category を実行してください。")
            return

        click.echo(f"\n{'='*90}")
        click.echo(f" スコア再計算: {len(snapshots)} 件")
        click.echo(f"{'='*90}")

        updated = 0
        for snap in snapshots:
            # product情報を取得してスコア再計算
            product = repo.get_product(snap.product_id) if snap.product_id else None
            if not product:
                continue

            new_snap = comp.compare_product(product)
            # 既存snapshotのスコアを更新
            repo.update_market_snapshot_scores(
                snap.id,
                premium_score=new_snap.premium_score,
                scarcity_score=new_snap.scarcity_score,
                liquidity_score=new_snap.liquidity_score,
                overseas_gap_score=new_snap.overseas_gap_score,
                source_confidence=new_snap.source_confidence,
                overall_score=new_snap.overall_score,
                beginner_score=new_snap.beginner_score,
                difficulty_score=new_snap.difficulty_score,
                beginner_profit_score=new_snap.beginner_profit_score,
                user_level=new_snap.user_level,
                recommended_action=new_snap.recommended_action,
            )
            updated += 1

            old_level = snap.user_level or "---"
            new_level = new_snap.user_level or "---"
            changed = " ← CHANGED" if old_level != new_level else ""
            click.echo(
                f"  {product.name[:30]:<32} "
                f"overall={new_snap.overall_score:.2f} "
                f"level={new_level:<22} "
                f"action={new_snap.recommended_action:<15}{changed}"
            )

        # beginner品質チェック & 降格
        if fix_downgrade:
            from src.pipeline.quality_checker import QualityChecker
            checker = QualityChecker(repository=repo)
            beginner_results = checker.check_beginner_quality()
            downgraded = 0
            for r in beginner_results:
                if r.get("should_downgrade"):
                    repo.update_market_snapshot_scores(
                        r["snapshot_id"],
                        user_level="beginner_watch",
                        recommended_action="check_buyback",
                    )
                    click.echo(f"  ↓ {r['product_name']}: beginner_easy → beginner_watch (降格)")
                    downgraded += 1
            if downgraded:
                click.echo(f"\n  降格: {downgraded} 件")

        click.echo(f"\n  再計算完了: {updated} 件更新")
        click.echo(f"{'='*90}\n")
    finally:
        db.close()


@cli.command("validate-publish-text")
def validate_publish_text_cmd():
    """投稿テンプレートの禁止表現チェック。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.pipeline.quality_checker import QualityChecker
        checker = QualityChecker(repository=repo)
        results = checker.validate_publish_text()

        errors = [r for r in results if r["level"] == "error"]
        oks = [r for r in results if r["level"] == "ok"]

        click.echo(f"\n{'='*90}")
        click.echo(f" 投稿テンプレート安全チェック")
        click.echo(f"{'='*90}")

        if errors:
            click.echo(f"\n  ❌ 禁止表現検出 ({len(errors)} 件):")
            for r in errors:
                click.echo(f"    item_id:  {r['item_id']}")
                click.echo(f"    channel:  {r['channel']}")
                click.echo(f"    phrase:   {r['forbidden_phrase']}")
                click.echo(f"    抜粋:     ...{r['excerpt']}...")
                click.echo("")
        else:
            for r in oks:
                click.echo(f"\n  ✅ {r['message']}")

        click.echo(f"\n{'='*90}\n")
    finally:
        db.close()


# ---- Phase 9A: 初心者向け案件・買取比較 ----

@cli.command("import-buyback-csv")
@click.option("--file", "-f", "filepath", required=True, help="買取価格CSVファイルパス")
def import_buyback_csv(filepath):
    """買取価格CSVをインポートする。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.buyback_csv_importer import BuybackCSVImporter
        imp = BuybackCSVImporter(repository=repo)
        path = str(PROJECT_ROOT / filepath) if not filepath.startswith("/") else filepath
        result = imp.import_file(path)
        click.echo(f"\nBuyback CSV Import:")
        click.echo(f"  Imported: {result['imported']}")
        click.echo(f"  Skipped:  {result['skipped']}")
        if result["errors"]:
            for e in result["errors"][:5]:
                click.echo(f"    {e}")
    finally:
        db.close()


@cli.command("import-sale-csv")
@click.option("--file", "-f", "filepath", required=True, help="販売価格CSVファイルパス")
def import_sale_csv(filepath):
    """販売価格CSVをインポートする（仕入れ候補店の価格）。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.sale_price_csv_importer import SalePriceCSVImporter
        imp = SalePriceCSVImporter(repository=repo)
        path = str(PROJECT_ROOT / filepath) if not filepath.startswith("/") else filepath
        result = imp.import_file(path)
        click.echo(f"\nSale Price CSV Import:")
        click.echo(f"  Imported: {result['imported']}")
        click.echo(f"  Skipped:  {result['skipped']}")
        if result["errors"]:
            for e in result["errors"][:5]:
                click.echo(f"  ⚠️  {e}")
    finally:
        db.close()


@cli.command("calculate-sedori-routes")
@click.option("--shipping", default=1000, help="送料（円、デフォルト:1000）")
@click.option("--transfer", default=300, help="振込手数料（円、デフォルト:300）")
@click.option("--travel", default=500, help="交通費（円、デフォルト:500）")
@click.option("--other", default=0, help="その他コスト（円、デフォルト:0）")
def calculate_sedori_routes(shipping, transfer, travel, other):
    """せどりルートを計算してDBに保存する。

    sale_prices（仕入れ候補）とbuyback_prices（売却先）の全組み合わせを
    計算し、net_profit > 0 のルートをsedori_routesに保存する。
    """
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.sedori_route_calculator import SedoriRouteCalculator
        calc = SedoriRouteCalculator(
            repository=repo,
            shipping_fee=shipping,
            transfer_fee=transfer,
            travel_fee=travel,
            other_costs=other,
        )
        result = calc.calculate_all()

        click.echo(f"\n{'='*70}")
        click.echo(f" せどりルート計算完了")
        click.echo(f"{'='*70}")
        click.echo(f"  スキャン商品数:   {result['products_scanned']} 件")
        click.echo(f"  計算ルート数:     {result['total_routes']} 件")
        click.echo(f"  保存ルート数:     {result['routes_saved']} 件")
        click.echo(f"  推定コスト:       ¥{shipping+transfer+travel+other:,}")
        if result["by_product"]:
            click.echo(f"\n  --- 商品別サマリ ---")
            for alias, info in sorted(
                result["by_product"].items(),
                key=lambda x: x[1]["best_net_profit"],
                reverse=True
            ):
                click.echo(
                    f"  {info['product_name'][:30]:<32} "
                    f"{info['route_count']:>3}ルート  "
                    f"最大実質利益: +¥{info['best_net_profit']:,}"
                )
        click.echo(f"{'='*70}\n")
    finally:
        db.close()


@cli.command("list-sedori-routes")
@click.option("--product", "-p", default=None, help="商品エイリアス (例: iphone17pro256)")
@click.option("--min-profit", default=0, help="最低実質利益（円）")
@click.option("--limit", "-n", default=20, help="表示件数")
def list_sedori_routes(product, min_profit, limit):
    """計算済みせどりルート一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        routes = repo.list_sedori_routes(
            product_alias=product,
            min_net_profit=min_profit,
            limit=limit,
        )

        click.echo(f"\n{'='*110}")
        click.echo(f" せどりルート一覧 ({len(routes)} 件)")
        click.echo(f"{'='*110}")

        if not routes:
            click.echo("  ルートなし。以下を実行してください:")
            click.echo("  python -m src.cli import-sale-csv --file data/manual_sale_prices.csv")
            click.echo("  python -m src.cli import-buyback-csv --file data/manual_buyback_prices.csv")
            click.echo("  python -m src.cli calculate-sedori-routes")
        else:
            click.echo(
                f"  {'#':>3} {'商品':<24} {'仕入れ店':<14} {'仕入れ価格':>10} "
                f"{'売却店':<14} {'買取価格':>10} {'粗利':>8} {'推定C':>7} {'実質利益':>9} {'利益率':>6}"
            )
            click.echo(f"  {'─'*108}")
            for r in routes:
                rate = f"{r.profit_rate:.1%}"
                click.echo(
                    f"  {r.rank:>3} {r.product_name[:22]:<24} "
                    f"{r.buy_shop_name[:12]:<14} ¥{r.buy_price:>8,} "
                    f"{r.sell_shop_name[:12]:<14} ¥{r.sell_price:>8,} "
                    f"+¥{r.gross_profit:>5,} -¥{r.estimated_costs:>4,} "
                    f"+¥{r.net_profit:>6,} {rate:>6}"
                )
        click.echo(f"{'='*110}\n")
    finally:
        db.close()


@cli.command("compare-sedori-routes")
@click.option("--product", "-p", required=True, help="商品エイリアス (例: iphone17pro256)")
def compare_sedori_routes(product):
    """指定商品のせどりルートを再計算して比較する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.sedori_route_calculator import SedoriRouteCalculator
        calc = SedoriRouteCalculator(repository=repo)
        routes = calc.calculate_for_alias(product)

        click.echo(f"\n{'='*80}")
        click.echo(f" せどりルート比較: {product} ({len(routes)} ルート)")
        click.echo(f"{'='*80}")

        if not routes:
            click.echo(f"  利益が出るルートがありません。")
            click.echo(f"  販売価格・買取価格データを確認してください。")
        else:
            for r in routes[:10]:
                click.echo(f"\n  ── ルート #{r.rank} ──────────────────────────────")
                click.echo(f"  仕入れ: {r.buy_shop_name}  ¥{r.buy_price:,}  ({r.buy_condition})")
                click.echo(f"  売却:   {r.sell_shop_name}  ¥{r.sell_price:,}")
                click.echo(f"  粗利:   +¥{r.gross_profit:,}")
                click.echo(f"  コスト: -¥{r.estimated_costs:,}  (送料¥{r.shipping_fee:,} / 振込¥{r.transfer_fee:,} / 交通費¥{r.travel_fee:,})")
                click.echo(f"  実質:   +¥{r.net_profit:,}  ({r.profit_rate:.1%})")
                if r.buy_url:
                    click.echo(f"  仕入れURL: {r.buy_url}")
                if r.sell_url:
                    click.echo(f"  売却URL:   {r.sell_url}")
        click.echo(f"\n{'='*80}\n")
    finally:
        db.close()


@cli.command("scan-beginner-deals")
@click.option("--category", "-c", default=None, help="カテゴリ (iphone/game_console/camera/all)")
def scan_beginner_deals(category):
    """初心者向け案件をスキャンする。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.beginner_deal_scanner import BeginnerDealScanner
        scanner = BeginnerDealScanner(repository=repo)
        deals = scanner.scan_all(category=category if category != "all" else None)

        click.echo(f"\n{'='*110}")
        click.echo(f" 初心者向け案件スキャン ({len(deals)} 件)")
        click.echo(f"{'='*110}")

        if not deals:
            click.echo("  案件なし。買取価格データをインポートしてください。")
            click.echo("  python -m src.cli import-buyback-csv --file data/manual_buyback_prices.csv")
        else:
            click.echo(
                f"  {'商品':<32} {'定価':>10} {'最高買取':>10} {'粗利':>10} "
                f"{'コスト':>8} {'実質利益':>10} {'利益率':>6} {'Level':<16} {'買取店':<14}"
            )
            click.echo(f"  {'─'*108}")
            for d in deals:
                rate = f"{d.net_profit_rate:.1%}" if d.net_profit_rate else "---"
                click.echo(
                    f"  {d.product_name[:30]:<32} "
                    f"¥{d.official_price_jpy or 0:>8,} "
                    f"¥{d.best_buyback_price or 0:>8,} "
                    f"+¥{d.gross_profit_jpy:>7,} "
                    f"-¥{d.estimated_costs_jpy:>5,} "
                    f"+¥{d.net_profit_jpy:>7,} "
                    f"{rate:>6} "
                    f"{d.user_level:<16} "
                    f"{d.best_buyback_shop:<14}"
                )

        beginner = [d for d in deals if d.user_level in ("beginner_easy", "beginner_watch")]
        advanced = [d for d in deals if d.user_level in ("advanced_high_profit", "expert_only")]
        click.echo(f"\n  beginner: {len(beginner)} | advanced: {len(advanced)}")
        click.echo(f"{'='*110}\n")
    finally:
        db.close()


@cli.command("scan-primary-to-secondary")
def scan_primary_to_secondary():
    """一次流通→二次流通 利益案件スキャン (PrimaryToSecondaryScanner)"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.primary_to_secondary_scanner import PrimaryToSecondaryScanner
        scanner = PrimaryToSecondaryScanner(repo)
        deals = scanner.scan_all()
        easy = [d for d in deals if d.user_level == "beginner_easy"]
        watch = [d for d in deals if d.user_level == "beginner_watch"]
        monitoring = [d for d in deals if d.user_level == "monitoring"]
        click.echo(f"primary_to_secondary scan: {len(deals)} deals")
        click.echo(f"  beginner_easy: {len(easy)}")
        click.echo(f"  beginner_watch: {len(watch)}")
        click.echo(f"  monitoring: {len(monitoring)}")
        for d in easy[:5]:
            click.echo(f"  [EASY] {d.product_name}: net=¥{d.net_profit_jpy:,} rate={d.net_profit_rate:.1%}")
    finally:
        db.close()


@cli.command("list-beginner-deals")
@click.option("--min-profit", "-m", default=0, help="最低利益額")
@click.option("--category", "-c", default=None)
@click.option("--limit", "-n", default=30)
def list_beginner_deals(min_profit, category, limit):
    """初心者向け案件一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        deals = repo.list_beginner_deals(
            user_level="beginner", category=category,
            min_profit=min_profit, limit=limit,
        )
        if not deals:
            click.echo("初心者向け案件なし。'scan-beginner-deals' を実行してください。")
            return

        click.echo(f"\n{'='*120}")
        click.echo(f" 初心者向け案件 ({len(deals)} 件)")
        click.echo(f"{'='*120}")
        click.echo(
            f"  {'商品':<32} {'定価':>10} {'買取':>10} {'実質利益':>10} {'利益率':>6} "
            f"{'Level':<16} {'Action':<15} {'買取店':<14} {'条件':<16}"
        )
        click.echo(f"  {'─'*118}")
        for d in deals:
            icon = "🟢" if d.user_level == "beginner_easy" else "🟡"
            rate = f"{d.net_profit_rate:.1%}" if d.net_profit_rate else "---"
            click.echo(
                f"  {icon} {d.product_name[:29]:<30} "
                f"¥{d.official_price_jpy or 0:>8,} "
                f"¥{d.best_buyback_price or 0:>8,} "
                f"+¥{d.net_profit_jpy:>7,} "
                f"{rate:>6} "
                f"{d.user_level:<16} "
                f"{d.recommended_action:<15} "
                f"{d.best_buyback_shop:<14} "
                f"{d.buyback_condition:<16}"
            )
        click.echo(f"\n{'='*120}\n")
    finally:
        db.close()


@cli.command("compare-buyback")
@click.option("--product", "-p", default=None, help="商品 (例: iphone17pro256)")
@click.option("--category", "-c", default=None, help="カテゴリ (例: iphone)")
def compare_buyback(product, category):
    """買取価格を複数店舗で比較する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.beginner_deal_scanner import BeginnerDealScanner
        scanner = BeginnerDealScanner(repository=repo)

        if product:
            pid = _resolve_product_id(product)
            prod = repo.get_product(pid)
            if not prod:
                click.echo(f"Product not found: {pid}")
                sys.exit(1)
            products = [prod]
        elif category:
            products = [p for p in repo.list_products() if p.genre == category]
        else:
            click.echo("--product or --category required")
            sys.exit(1)

        for prod in products:
            official = prod.official_price or prod.retail_price or 0
            results = scanner.compare_buyback(prod)

            if not results:
                click.echo(f"\n  {prod.name}: 買取データなし")
                continue

            click.echo(f"\n{'='*90}")
            click.echo(f" 買取比較: {prod.name} (公式: ¥{official:,})")
            click.echo(f"{'='*90}")
            click.echo(
                f"  {'買取店':<18} {'買取価格':>10} {'条件':<18} {'粗利':>10} "
                f"{'実質利益':>10} {'利益率':>6}"
            )
            click.echo(f"  {'─'*85}")
            for r in results:
                rate = f"{r['net_rate']:.1%}" if r['net_rate'] > 0 else "---"
                gross = f"+¥{r['gross_profit']:,}" if r['gross_profit'] > 0 else "---"
                net = f"+¥{r['net_profit']:,}" if r['net_profit'] > 0 else "---"
                click.echo(
                    f"  {r['shop_name']:<18} "
                    f"¥{r['buyback_price']:>8,} "
                    f"{r['condition']:<18} "
                    f"{gross:>10} "
                    f"{net:>10} "
                    f"{rate:>6}"
                )
            click.echo(f"{'='*90}")

    finally:
        db.close()


@cli.command("refresh-buyback-prices")
@click.option("--product", "-p", default=None)
def refresh_buyback_prices(product):
    """買取価格を再取得する（Collector経由）。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)

        products = repo.list_products()
        if product:
            pid = _resolve_product_id(product)
            products = [p for p in products if p.id == pid]

        # 旧 collector は商品行の照合・異常値の隔離を通らずに DB へ直接書くので使わない
        # （BuybackPremiumJob.LEGACY_REFRESH_ENABLED と同じ扱い）。買取価格の取得は
        # `python scripts/update_buyback_prices.py` → `import-buyback-csv` の経路で行う
        from src.jobs.buyback_premium_job import BuybackPremiumJob
        if not BuybackPremiumJob.LEGACY_REFRESH_ENABLED:
            click.echo("refresh-buyback-prices は無効です。scripts/update_buyback_prices.py と "
                       "import-buyback-csv を使ってください。")
            return

        # Collectorで取得を試みる
        from src.collectors.buyback.mobile_ichiban import MobileIchibanCollector
        from src.collectors.buyback.kaitori_shouten import KaitoriShoutenCollector
        from src.collectors.buyback.iosys_buyback import IosysBuybackCollector

        collectors = [
            MobileIchibanCollector(),
            KaitoriShoutenCollector(),
            IosysBuybackCollector(),
        ]

        total = 0
        for prod in products:
            for coll in collectors:
                try:
                    result = coll.collect(prod)
                    if result:
                        repo.insert_buyback_price(result)
                        total += 1
                        click.echo(f"  {coll.SHOP_NAME} x {prod.name}: ¥{result.buyback_price:,}")
                except Exception as e:
                    logger.debug("Collector error: %s", e)

        click.echo(f"\n  取得完了: {total} 件")
        if total == 0:
            click.echo("  (Collectorでの自動取得はサイト構造に依存します)")
            click.echo("  CSVインポートを推奨: python -m src.cli import-buyback-csv --file data/manual_buyback_prices.csv")
    finally:
        db.close()


# ---- Phase 10: 販売導線コンテンツ生成 ----

@cli.command("generate-note-report")
@click.option("--type", "-t", "report_type", default="beginner", help="beginner/advanced/weekly")
def generate_note_report(report_type):
    """note販売用Markdown記事を生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.content.note_generator import NoteGenerator
        gen = NoteGenerator(repository=repo)
        result = gen.generate(report_type=report_type)

        click.echo(f"\n{'='*60}")
        click.echo(f" note記事生成: {report_type}")
        click.echo(f"{'='*60}")
        click.echo(f"  MD:   {result['md_path']}")
        click.echo(f"  TXT:  {result['txt_path']}")
        click.echo(f"  文字数: {result['char_count']:,}")
        if result["forbidden_found"]:
            click.echo(f"  ⚠️ 禁止表現を自動置換: {result['forbidden_found']}")
        else:
            click.echo(f"  ✅ 禁止表現なし")
        click.echo(f"\n--- プレビュー (先頭500文字) ---")
        click.echo(result["content"][:500])
        click.echo(f"...\n{'='*60}\n")
    finally:
        db.close()


@cli.command("generate-lp-copy")
def generate_lp_copy():
    """LP用コピー素材を生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.content.lp_generator import LPGenerator
        gen = LPGenerator(repository=repo)
        result = gen.generate()

        click.echo(f"\n{'='*60}")
        click.echo(f" LPコピー生成")
        click.echo(f"{'='*60}")
        click.echo(f"  出力: {result['path']}")
        click.echo(f"  文字数: {result['char_count']:,}")
        click.echo(f"  セクション: {list(result['sections'].keys())}")
        if result["forbidden_found"]:
            click.echo(f"  ⚠️ 禁止表現を自動置換: {result['forbidden_found']}")
        else:
            click.echo(f"  ✅ 禁止表現なし")
        click.echo(f"\n--- ヘッドライン ---")
        click.echo(result["sections"]["headline"])
        click.echo(f"\n{'='*60}\n")
    finally:
        db.close()


@cli.command("generate-line-messages")
def generate_line_messages():
    """LINE配信用テンプレートを生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.content.line_message_generator import LINEMessageGenerator
        gen = LINEMessageGenerator(repository=repo)
        result = gen.generate_all()

        click.echo(f"\n{'='*60}")
        click.echo(f" LINE配信文生成: {result['count']} 件")
        click.echo(f"{'='*60}")
        click.echo(f"  出力先: {result['exports_dir']}")
        if result["forbidden_found"]:
            click.echo(f"  ⚠️ 禁止表現を自動置換: {result['forbidden_found']}")
        else:
            click.echo(f"  ✅ 禁止表現なし")
        for key, msg in result["messages"].items():
            click.echo(f"\n  --- {key} ---")
            click.echo("  " + msg[:200].replace("\n", "\n  "))
            if len(msg) > 200:
                click.echo("  ...")
        click.echo(f"\n{'='*60}\n")
    finally:
        db.close()


@cli.command("generate-community-messages")
def generate_community_messages():
    """Discord/Telegram向けテンプレートを生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.content.community_message_generator import CommunityMessageGenerator
        gen = CommunityMessageGenerator(repository=repo)
        result = gen.generate_all()

        click.echo(f"\n{'='*60}")
        click.echo(f" Community配信文生成: {result['count']} 件")
        click.echo(f"{'='*60}")
        click.echo(f"  出力先: {result['exports_dir']}")
        if result["forbidden_found"]:
            click.echo(f"  ⚠️ 禁止表現を自動置換: {result['forbidden_found']}")
        else:
            click.echo(f"  ✅ 禁止表現なし")
        for key, msg in result["messages"].items():
            click.echo(f"\n  --- {key} ---")
            click.echo("  " + msg[:200].replace("\n", "\n  "))
            if len(msg) > 200:
                click.echo("  ...")
        click.echo(f"\n{'='*60}\n")
    finally:
        db.close()


@cli.command("simulate-profit")
@click.option("--product", "-p", required=True, help="商品 (例: iphone17pro256)")
@click.option("--buyback-shop", "-b", default=None, help="買取店 (例: mobile_ichiban)")
@click.option("--shipping", default=1000, help="送料 (デフォルト: 1000)")
@click.option("--transfer-fee", default=300, help="振込手数料 (デフォルト: 300)")
@click.option("--transport", default=500, help="移動コスト (デフォルト: 500)")
@click.option("--cc-fee-rate", default=0.0, help="クレカ手数料率 (デフォルト: 0.0)")
@click.option("--other-costs", default=0, help="その他コスト")
def simulate_profit(product, buyback_shop, shipping, transfer_fee, transport, cc_fee_rate, other_costs):
    """利益シミュレーションを実行する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.profit_simulator import ProfitSimulator

        pid = _resolve_product_id(product)
        shop_id = f"src_{buyback_shop}" if buyback_shop and not buyback_shop.startswith("src_") else buyback_shop

        sim = ProfitSimulator(repository=repo)
        result = sim.simulate(
            product_id=pid, shop_id=shop_id,
            shipping=shipping, transfer_fee=transfer_fee,
            transport=transport, cc_fee_rate=cc_fee_rate,
            other_costs=other_costs,
        )

        if not result:
            click.echo("商品が見つかりません。")
            sys.exit(1)
        if "error" in result:
            click.echo(f"  エラー: {result['error']}")
            sys.exit(1)

        # 保存
        path = sim.save_simulation(result)

        click.echo(f"\n{'='*70}")
        click.echo(f" 利益シミュレーション: {result['product_name']}")
        click.echo(f"{'='*70}")
        click.echo(f"  公式価格: ¥{result['official_price']:,}")
        click.echo(f"")
        click.echo(f"  --- コスト ---")
        cb = result["cost_breakdown"]
        click.echo(f"  送料:       ¥{cb['shipping']:,}")
        click.echo(f"  振込手数料: ¥{cb['transfer_fee']:,}")
        click.echo(f"  移動コスト: ¥{cb['transport']:,}")
        click.echo(f"  クレカ手数料: ¥{cb['cc_fee']:,}")
        click.echo(f"  その他:     ¥{cb['other']:,}")
        click.echo(f"  合計:       ¥{cb['total']:,}")
        click.echo(f"")
        click.echo(f"  --- 買取店別 ---")
        for s in result["shops"]:
            icon = "✅" if s["profitable"] else "❌"
            click.echo(
                f"  {icon} {s['shop_name']:<14} "
                f"買取¥{s['buyback_price']:>8,} "
                f"粗利{s['gross_profit']:>+8,} "
                f"実質{s['net_profit']:>+8,} "
                f"({s['net_profit_rate']:.1%})"
            )
        click.echo(f"")
        click.echo(f"  最適: {result['best_shop']} → 実質+¥{result['best_net_profit']:,} ({result['best_rate']:.1%})")
        click.echo(f"  保存: {path}")
        click.echo(f"{'='*70}\n")
    finally:
        db.close()


# ---- Phase 10修正: 統合ジョブ・買取監視 ----

@cli.command("run-buyback-premium-check")
def run_buyback_premium_check():
    """買取更新+プレ値計算を一括実行する（10工程統合ジョブ）。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.jobs.buyback_premium_job import BuybackPremiumJob
        job = BuybackPremiumJob(repository=repo)
        results = job.run()

        click.echo(f"\n{'='*70}")
        click.echo(f" 買取+プレ値統合ジョブ結果")
        click.echo(f"{'='*70}")
        click.echo(f"  買取更新:      {results['buyback_refreshed']} 件")
        click.echo(f"  履歴保存:      {results['history_saved']} 件")
        click.echo(f"  Snapshots:     {results['snapshots_updated']} 件")
        click.echo(f"  Beginner deals: {results['beginner_deals']} 件")
        click.echo(f"  Premium候補:   {results['premium_candidates']} 件")
        click.echo(f"  買取変動:      {results['buyback_changes']} 件")
        click.echo(f"  投稿候補:      {results['publish_items']} 件")
        click.echo(f"  LINE速報:      {results['line_alerts']} 件")
        click.echo(f"  実行時間:      {results['elapsed_sec']}秒")
        if results['errors']:
            click.echo(f"\n  ⚠️ エラー ({len(results['errors'])} 件):")
            for e in results['errors']:
                click.echo(f"    {e}")
        else:
            click.echo(f"\n  ✅ エラーなし")
        click.echo(f"{'='*70}\n")
    finally:
        db.close()


@cli.command("detect-buyback-changes")
def detect_buyback_changes():
    """買取価格の急騰・急落を検知する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.buyback_change_detector import BuybackChangeDetector
        detector = BuybackChangeDetector(repository=repo)
        changes = detector.detect_all()

        click.echo(f"\n{'='*70}")
        click.echo(f" 買取価格変動検知: {len(changes)} 件")
        click.echo(f"{'='*70}")
        if not changes:
            click.echo("  変動なし（閾値: ±¥5,000）")
        else:
            for c in changes:
                icon = "📈" if c["alert_type"] == "buyback_surge" else "📉"
                click.echo(
                    f"  {icon} {c['product_name']} @ {c['shop_name']}: "
                    f"¥{c['previous_price']:,} → ¥{c['current_price']:,} "
                    f"({c['price_change']:+,})"
                )
        click.echo(f"{'='*70}\n")
    finally:
        db.close()


@cli.command("recalc-beginner-deals")
def recalc_beginner_deals():
    """beginner_dealsを再計算する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.beginner_deal_scanner import BeginnerDealScanner
        scanner = BeginnerDealScanner(repository=repo)
        deals = scanner.scan_all()
        click.echo(f"\n  Beginner deals再計算: {len(deals)} 件")
        beginner = [d for d in deals if d.user_level in ("beginner_easy", "beginner_watch")]
        click.echo(f"  beginner_easy/watch: {len(beginner)} 件")
        for d in deals:
            if d.user_level in ("beginner_easy", "beginner_watch"):
                icon = "🟢" if d.user_level == "beginner_easy" else "🟡"
                click.echo(
                    f"    {icon} {d.product_name[:30]:<32} "
                    f"net=+¥{d.net_profit_jpy:>7,} ({d.net_profit_rate:.1%}) "
                    f"level={d.user_level}"
                )
    finally:
        db.close()


@cli.command("list-buyback-history")
@click.option("--product", "-p", default=None)
@click.option("--shop", "-s", default=None)
@click.option("--limit", "-n", default=30)
def list_buyback_history_cmd(product, shop, limit):
    """買取価格履歴を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        pid = _resolve_product_id(product) if product else None
        sid = f"src_{shop}" if shop and not shop.startswith("src_") else shop
        records = repo.list_buyback_history(product_id=pid, shop_id=sid, limit=limit)
        if not records:
            click.echo("買取履歴なし。")
            return
        click.echo(f"\n{'='*80}")
        click.echo(f" 買取価格履歴 ({len(records)} 件)")
        click.echo(f"{'='*80}")
        click.echo(f"  {'日時':<20} {'商品':<22} {'店舗':<14} {'価格':>10} {'条件':<16}")
        click.echo(f"  {'─'*78}")
        for r in records:
            click.echo(
                f"  {r['observed_at'][:19]:<20} {r['product_id']:<22} "
                f"{r['shop_name']:<14} ¥{r['price']:>8,} {r.get('condition',''):<16}"
            )
        click.echo(f"{'='*80}\n")
    finally:
        db.close()


# ---- Phase 10.5: LP日次自動更新 ----

@cli.command("generate-daily-lp")
@click.option("--date", "date_str", default=None, help="日付 (YYYY-MM-DD, デフォルト=今日)")
@click.option("--variant", "-v", default=None, help="A/Bテストバリアント (A/B/C)")
@click.option("--open", "open_file", is_flag=True, help="生成後にブラウザで開く")
def generate_daily_lp(date_str, variant, open_file):
    """日次LP HTMLを生成する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.content.daily_lp_generator import DailyLPGenerator
        gen = DailyLPGenerator(repository=repo)

        if date_str == "today":
            date_str = None

        # 今すぐ行動の通知（dry-run）はこのコマンドの生成だけで作る（Phase 19。ほかの生成では台帳に触れない）
        result = gen.generate(date_str=date_str, variant=variant, notifications=True)

        click.echo(f"\n{'='*60}")
        click.echo(f" 日次LP生成完了")
        click.echo(f"{'='*60}")
        click.echo(f"  日付:       {result['date']}")
        click.echo(f"  更新時刻:   {result['time']}")
        click.echo(f"  初心者案件: {result['beginner_count']} 件")
        click.echo(f"  上級者候補: {result['advanced_count']} 件")
        click.echo(f"  急変アラート: {result['alerts_count']} 件")
        click.echo(f"  文字数:     {result['char_count']:,}")
        if result["forbidden_found"]:
            click.echo(f"  ⚠️ 禁止表現を自動置換: {result['forbidden_found']}")
        else:
            click.echo(f"  ✅ 禁止表現なし")
        click.echo(f"")
        click.echo(f"  index.html: {result['index_path']}")
        click.echo(f"  日付HTML:   {result['dated_path']}")
        click.echo(f"  Markdown:   {result['md_path']}")
        click.echo(f"{'='*60}\n")

        if open_file:
            import webbrowser
            webbrowser.open(f"file://{result['index_path']}")
    finally:
        db.close()


@cli.command("preview-daily-lp")
def preview_daily_lp():
    """最新のLP HTMLのパスと概要を表示する。"""
    lp_dir = PROJECT_ROOT / "exports" / "lp" / "daily"
    index = lp_dir / "index.html"
    if not index.exists():
        click.echo("LP未生成。'generate-daily-lp' を実行してください。")
        return

    import os
    stat = os.stat(index)
    click.echo(f"\n  最新LP: {index}")
    click.echo(f"  サイズ: {stat.st_size:,} bytes")
    click.echo(f"  更新:   {datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')}")

    # HTML内から日付を抽出
    content = index.read_text(encoding="utf-8")
    click.echo(f"  文字数: {len(content):,}")
    click.echo(f"\n  ブラウザで開く: file://{index}\n")


# ---- Phase 11: LP公開・デプロイ ----

@cli.command("dispatch-notifications")
@click.option("--step", type=click.Choice(["prepare", "send"]), required=True,
              help="prepare: 配信の直前の確認（dry-run は計画・本番は SENDING を記録）/ send: 保存済みの SENDING を送る")
@click.option("--persisted-sha", default="", help="send: SENDING を保存した台帳の SHA-256（保存の手順が出す）")
@click.option("--attempt-id", default="", help="この実行の識別（既定は GITHUB_RUN_ID から）")
def dispatch_notifications(step, persisted_sha, attempt_id):
    """今すぐ行動の通知の outbox を配信の手順に進める（Phase 20。外部への送信は dry-run で止める）。"""
    import json as _json
    import os as _os
    from datetime import datetime as _dt
    from src.notifiers import actionable as _an
    from src.notifiers import adapters as _ad
    from src.notifiers import outbox as _ob
    from src.tcg.models import JST as _JST
    now = _dt.now(tz=_JST)
    out = Path(_os.environ.get("ACTIONABLE_NOTIFICATIONS_DIR")
               or PROJECT_ROOT / "exports" / "notifications" / "actionable")
    diag_dir = Path(_os.environ.get("OPPORTUNITY_DIAGNOSTICS_DIR")
                    or PROJECT_ROOT / "exports" / "opportunity_diagnostics")
    try:
        diag = _json.loads((diag_dir / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        diag = {}
    aid = attempt_id or _ob.attempt_id_from_env(now=now)
    adapters = _ad.default_adapters()                       # 既定: transport なし（送れない）
    if step == "prepare":
        # 配信の直前の確認の手順は Secrets を持たない。本番の方式にするかは設定を見ない関門の意図で決め（Phase 23）、
        # 送信の手順で設定を含めて確かめ直す。本番の方式の配信先は Telegram だけ・この実行で SENDING にするのは上限まで
        gate = _ad.product_live_intent()
        dry = _an.is_dry_run() or not gate["allowed"]
        # 本番の方式では受入の関門（Phase 26）を必ず通す: 受入状態が READY・選んだ候補に完全に一致・受入をまだ使っていない
        rep = _ob.run_prepare(out, diag, now=now, dry_run=dry, attempt_id=aid, adapters=adapters,
                              live_channels=None if dry else set(_ob.LIVE_CHANNELS),
                              send_limit=None if dry else gate["send_limit"], acceptance_env=_os.environ)
    else:
        # 本番の送信は最終の関門（adapters.real_send_gate。商品の通知）を全部通ったときだけ。閉じていれば送らない
        # （この実行の SENDING は送信の要求の前なので READY に戻す）
        gate = _ad.real_send_gate(purpose="product")
        dry = _an.is_dry_run() or not gate["allowed"]
        if gate["allowed"]:
            from src.notifiers.telegram_transport import make_telegram_transport
            adapters = {"telegram": _ad.TelegramAdapter(make_telegram_transport(_os.environ["TELEGRAM_BOT_TOKEN"],
                                                                                 _os.environ["TELEGRAM_CHAT_ID"]))}
        rep = _ob.run_send(out, now=now, dry_run=dry, attempt_id=aid, persisted_sha=persisted_sha, adapters=adapters,
                           real_send_allowed=gate["allowed"], limit=gate["send_limit"], acceptance_env=_os.environ)
        rep["canary"] = _telegram_canary(out, now=now, attempt_id=aid, product_gate=gate,
                                         product_requests=int(rep.get("requests") or 0))
    rep["real_send_gate"] = {k: bool(v) for k, v in gate["checks"].items()}
    keys = ("step", "skipped", "dry_run", "dispatch_planned", "dispatch_sending", "dispatch_held", "dispatch_sent",
            "dispatch_failed", "dispatch_blocked", "dispatch_unknown", "requests", "released", "send_limit", "acceptance",
            "acceptance_send", "counts", "real_send_gate", "canary")
    click.echo(_json.dumps({k: rep[k] for k in keys if k in rep}, ensure_ascii=False))


def _telegram_canary(out, *, now, attempt_id, product_gate=None, product_requests: int = 0) -> dict:
    """Telegram の接続の試験（canary）を、関門（purpose="canary"）を全部通ったときだけ1件送る（Phase 22）。

    送る前に SENDING を main に保存する（scripts/persist_notification_state.sh）。同じ試験の ID では二度と送らない。
    配信先の状態（値は含めない）を provider_status.json に書く。トークン・チャット ID は出力しない。
    """
    import os as _os
    import subprocess as _sp
    from src.notifiers import adapters as _ad
    from src.notifiers import outbox as _ob
    from src.utils.atomic_write import write_json_atomic
    canary_id = str(_os.environ.get("TELEGRAM_CANARY_ID") or _ob.DEFAULT_CANARY_ID).strip()
    if not _ob.valid_canary_id(canary_id):
        canary_id = "invalid"                    # 形の違う ID（秘密の値かもしれない）は台帳・出力に入れない（監査 L-3）
    gate = _ad.real_send_gate(purpose="canary")
    pg = product_gate if product_gate is not None else _ad.real_send_gate(purpose="product")
    res = {"gate": {k: bool(v) for k, v in gate["checks"].items()}, "canary_id": canary_id, "requests": 0}
    if pg["allowed"] or product_requests:
        # 商品の通知の実行では接続の試験を送らない（1回の実行で Telegram に送るのは最大1件。監査 M-1）
        res["canary"] = "skipped_product_run"
    elif gate["allowed"] and canary_id != "invalid":
        from src.notifiers.telegram_transport import make_telegram_transport
        adapter = _ad.TelegramAdapter(make_telegram_transport(_os.environ["TELEGRAM_BOT_TOKEN"],
                                                               _os.environ["TELEGRAM_CHAT_ID"]))

        def persist() -> str:
            r = _sp.run(["bash", str(PROJECT_ROOT / "scripts" / "persist_notification_state.sh")], cwd=PROJECT_ROOT,
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                return ""
            sha = [ln[4:] for ln in r.stdout.splitlines() if ln.startswith("sha=")]
            return sha[-1].strip() if sha else ""
        res.update(_ob.run_canary(out, now=now, attempt_id=attempt_id, canary_id=canary_id, adapter=adapter,
                                  persist=persist))
    else:
        res["canary"] = "disabled"
    store, _b = _ob.load(out / _ob.STORE_NAME)
    status = _ob.provider_status(store, configured=_ad.telegram_configured(), canary_gate=gate["allowed"],
                                 canary_id=canary_id)
    status["checked_at"] = now.isoformat(timespec="seconds")
    status["telegram"]["real_send_enabled"] = bool(gate["allowed"])      # 関門と同じ判定（レビュー L-3）
    status["telegram"]["product_real_send"] = bool(pg["allowed"])
    status["product"] = _ob.product_status(store, gate=pg, now=now, sent_this_run=product_requests)   # Phase 23
    write_json_atomic(out / "provider_status.json", status)
    return res


@cli.group("notification")
def notification_group():
    """今すぐ行動の通知の outbox の運営者向けの操作（届いたか不明の確認・解決・本番の送信の関門。Phase 21）。

    GitHub Pages の運営者向けの画面は静的（見るだけ）。解決はこのコマンドで台帳を書き換え、台帳だけをコミットして
    main に push する（生成物と混ぜない・CI の実行中は push しない）。
    """


def _notification_paths():
    import os as _os
    out = Path(_os.environ.get("ACTIONABLE_NOTIFICATIONS_DIR")
               or PROJECT_ROOT / "exports" / "notifications" / "actionable")
    diag_dir = Path(_os.environ.get("OPPORTUNITY_DIAGNOSTICS_DIR")
                    or PROJECT_ROOT / "exports" / "opportunity_diagnostics")
    return out, diag_dir


@notification_group.command("list-unknown")
def notification_list_unknown():
    """届いたか不明（UNKNOWN_DELIVERY）の配信の一覧（配信先の URL・トークンは出さない）。"""
    from src.notifiers import outbox as _ob
    out, _d = _notification_paths()
    store, baseline = _ob.load(out / _ob.STORE_NAME)
    rows = [] if baseline else _ob.list_unknown(store)
    if not rows:
        click.echo("届いたか不明の配信はありません。")
        return
    click.echo(f"届いたか不明の配信: {len(rows)}件")
    for r in rows:
        click.echo(f"  {r['notification_id']}  {r['provider']:<9} {r['product']}（{r['status_title']}）"
                   f"  送信 {r['attempted_at'] or '—'}  締切 {r['deadline'] or '—'}  理由 {r['reason'] or '—'}"
                   f"  方式 {r['mode']}")


@notification_group.command("resolve")
@click.argument("notification_id")
@click.argument("resolution", type=click.Choice(["delivered", "not-delivered", "cancel", "keep-unknown"]))
@click.option("--channel", default=None, help="配信先を1つに絞る（discord / telegram / log）。既定は不明のもの全部")
@click.option("--confirm", is_flag=True, help="確認なしで台帳を書き換える（付けないときは結果の見込みだけ表示）")
def notification_resolve(notification_id, resolution, channel, confirm):
    """届いたか不明の配信を、人が確かめた結果で解決する（delivered / not-delivered / cancel / keep-unknown）。

    - delivered: 送信済みにする（送り直さない） - not-delivered: 今も行動できて期限の内なら出し直せる状態、
      期限切れなら EXPIRED、利益が確定でない・行動できないなら CANCELLED - cancel: 送らない - keep-unknown: 記録だけ
    - 冪等性のキー・記録はそのまま（新しい通知を作らない）
    - main の台帳と手元の台帳が違うときは書き換えない（git pull で合わせてから）
    """
    import copy as _copy
    import json as _json
    from datetime import datetime as _dt
    from src.notifiers import outbox as _ob
    from src.tcg.models import JST as _JST
    out, diag_dir = _notification_paths()
    path = out / _ob.STORE_NAME
    ok, why = _ob.main_ledger_matches(path, PROJECT_ROOT)
    if not ok:
        click.echo(f"  中止: {why}", err=True)
        raise SystemExit(1)
    try:
        diag = _json.loads((diag_dir / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        diag = {}
    rows = ((diag or {}).get("actionability") or {}).get("products") or []
    now = _dt.now(tz=_JST)
    with _ob.locked(path):
        store, baseline = _ob.load(path)
        if baseline:
            click.echo("  中止: 通知の台帳がありません", err=True)
            raise SystemExit(1)
        trial = _copy.deepcopy(store)
        try:
            res = _ob.resolve(trial, notification_id, resolution, rows=rows, now=now, channel=channel)
        except (KeyError, LookupError, ValueError) as e:
            click.echo(f"  中止: {e}", err=True)
            raise SystemExit(1)
        click.echo(f"  {notification_id}: {resolution} → " + "・".join(f"{k} {v}" for k, v in res["channels"].items()))
        if not confirm:
            click.echo("  （見込みだけ表示しました。台帳を書き換えるときは --confirm を付けて再実行してください）")
            return
        _ob.save(path, trial)
    click.echo("  台帳を書き換えました。台帳だけをコミットして main に push してください（CI の実行中は push しない）:")
    try:
        shown = path.resolve().relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        shown = path
    # 台帳のファイルだけをコミットする（ほかの staged の変更を混ぜない）。push の前にブランチが origin/main と同じかを確かめる
    click.echo(f"    git commit -m \"通知の台帳: 届いたか不明の解決\" -- {shown}")
    click.echo("    git log --oneline origin/main..HEAD   # 台帳のコミットだけであることを確かめてから")
    click.echo("    git push origin tcg-push:main")


@notification_group.command("readiness")
def notification_readiness():
    """Phase 24 の受入の状態（Phase 25。検知と記録だけ。送信しない・変数を変えない）。

    LP の生成が書いた phase24_readiness.json を表示し、GitHub Actions では Summary にも書く（値・キーは出さない）。
    読めないときは「判定できない」（READY と推測しない）。
    """
    import json as _json
    import os as _os
    from src.notifiers import outbox as _ob
    from src.notifiers import readiness as _rd
    from src.tcg.models import JST as _JST
    out, diag_dir = _notification_paths()
    now = datetime.now(tz=_JST)
    prev = _rd.load(out)
    try:
        diag = _json.loads((diag_dir / "latest.json").read_text(encoding="utf-8"))
        store, baseline = _ob.load(out / _ob.STORE_NAME)
        # 送信の手順の後の今の台帳で確かめ直す（observe の時点の READY を、送った後も出し続けない。監査 M-1）
        d = _rd.failed(now, "no_store", prev=prev) if baseline else _rd.refresh(
            store, diag, _ob._load_report(out), now=now, attempt_id=_ob.attempt_id_from_env(now=now)
            if _os.environ.get("GITHUB_RUN_ID") else "", prev=prev)
        _rd.write(out, d)
    except Exception as exc:  # noqa: BLE001
        d = _rd.failed(now, type(exc).__name__, prev=prev)      # 判定できない（READY と推測しない）
    d = _rd.normalized(d)
    lines = _rd.summary_lines(d)
    for ln in lines:
        click.echo(ln)
    summary = _os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("### Phase 24 の受入状態（Phase 25）\n\n" + "\n".join(f"- {ln.strip()}" for ln in lines) + "\n")
        except OSError:
            pass


@notification_group.command("gate")
def notification_gate():
    """本番の送信の最終の関門の状態（各条件の可否だけ。設定の値は出さない）。"""
    from src.notifiers import adapters as _ad
    g = _ad.real_send_gate()
    click.echo(f"  本番の送信: {'有効にできる' if g['allowed'] else '無効（dry-run）'}")
    for k, v in g["checks"].items():
        click.echo(f"    {'✅' if v else '❌'} {k}")
    for p, why in g["config_problems"].items():
        click.echo(f"    設定の不足（{p}）: {', '.join(why)}")


@cli.command("build-public-lp")
def build_public_lp():
    """docs/ にLP公開ファイルをビルドする。"""
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from build_public_lp import build
    click.echo("\n  Building public LP...")
    build()


@cli.command("deploy-check-lp")
def deploy_check_lp():
    """LP公開前のデプロイチェックを実行する。"""
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from deploy_check import check
    results = check()
    errors = [r for r in results if r["level"] == "error"]
    warnings = [r for r in results if r["level"] == "warning"]
    oks = [r for r in results if r["level"] == "ok"]

    click.echo(f"\n{'='*60}")
    click.echo(f" Deploy Check ({len(results)} items)")
    # 実行日時（運営者向けのページが「いつのチェックか」を出すため。CI はこのコマンドの出力を保存する）
    from datetime import datetime as _dt_dc, timedelta as _td_dc, timezone as _tz_dc
    click.echo(f" 実行日時: {_dt_dc.now(_tz_dc(_td_dc(hours=9))).isoformat(timespec='seconds')}")
    click.echo(f"{'='*60}")
    for r in results:
        icon = {"ok": "✅", "warning": "⚠️", "error": "❌"}[r["level"]]
        click.echo(f"  {icon} [{r['check']}] {r['message']}")
    click.echo(f"\n  Errors: {len(errors)} | Warnings: {len(warnings)} | OK: {len(oks)}")
    if errors:
        click.echo(f"\n  ❌ Deploy check FAILED")
    else:
        click.echo(f"\n  ✅ Deploy check PASSED")
    click.echo(f"{'='*60}\n")
    # Task25: エラーがあれば必ず非ゼロで終了する（CI を fail-closed にする）。
    #   以前は FAILED と表示するだけで exit 0 だったため、CI が成功扱いになっていた。
    if errors:
        sys.exit(1)


# ---- Phase 12: 計測テスト ----

@cli.command("test-analytics-tag")
def test_analytics_tag():
    """GA/Meta Pixel タグの出力状態をテストする。"""
    import re as _re
    settings = _load_yaml("lp_settings.yaml") if (PROJECT_ROOT / "config" / "lp_settings.yaml").exists() else {}
    ga_id = (settings.get("analytics", {}).get("google_analytics_id") or "").strip()
    meta_pixel = (settings.get("analytics", {}).get("meta_pixel_id") or "").strip()

    click.echo(f"\n{'='*50}")
    click.echo(f" Analytics Tag テスト")
    click.echo(f"{'='*50}")
    click.echo(f"  GA ID:      '{ga_id}' → {'設定済み' if ga_id else '未設定'}")
    click.echo(f"  Meta Pixel: '{meta_pixel}' → {'設定済み' if meta_pixel else '未設定'}")

    # LP HTMLを確認
    lp_path = PROJECT_ROOT / "exports" / "lp" / "daily" / "index.html"
    if not lp_path.exists():
        click.echo(f"\n  LP未生成。generate-daily-lp を先に実行してください。")
        return

    html = lp_path.read_text(encoding="utf-8")
    has_ga_snippet = "googletagmanager.com/gtag" in html
    has_ga_config = f'gtag("config"' in html
    has_meta = "fbevents.js" in html
    has_data_track = "data-track" in html
    has_click_js = "addEventListener" in html

    click.echo(f"\n  LP内タグ状況:")
    if ga_id:
        click.echo(f"  {'✅' if has_ga_snippet else '❌'} GAスニペット出力: {has_ga_snippet}")
    else:
        click.echo(f"  {'✅' if not has_ga_snippet else '❌'} GAスニペット非出力: {not has_ga_snippet} (未設定→正常)")
    if meta_pixel:
        click.echo(f"  {'✅' if has_meta else '❌'} Meta Pixel出力: {has_meta}")
    else:
        click.echo(f"  {'✅' if not has_meta else '❌'} Meta Pixel非出力: {not has_meta} (未設定→正常)")

    click.echo(f"  {'✅' if has_data_track else '❌'} data-track属性: {has_data_track}")
    click.echo(f"  {'✅' if has_click_js else '❌'} クリック計測JS: {has_click_js}")

    # イベント名確認
    note_ev = settings.get("analytics", {}).get("note_click_event_name", "note_click")
    prod_ev = settings.get("analytics", {}).get("product_click_event_name", "product_click")
    click.echo(f"\n  イベント名:")
    _note_ev_key = 'data-track="' + note_ev + '"'
    _note_ev_detected = _note_ev_key in html or 'note_click' in html
    _note_ev_label = '検出' if _note_ev_detected else '未検出'
    click.echo(f"    note_click → '{note_ev}' ({_note_ev_label})")
    _prod_ev_key = 'data-track="product_click"'
    _prod_ev_detected = _prod_ev_key in html
    _prod_ev_label = '検出' if _prod_ev_detected else '未検出'
    click.echo(f"    product_click → '{prod_ev}' ({_prod_ev_label})")
    click.echo(f"{'='*50}\n")


@cli.command("test-note-cta")
def test_note_cta():
    """note CTA の表示状態をテストする。"""
    settings = _load_yaml("lp_settings.yaml") if (PROJECT_ROOT / "config" / "lp_settings.yaml").exists() else {}
    note_url = (settings.get("note_url") or "").strip()
    enabled = settings.get("enable_note_cta", False)

    click.echo(f"\n{'='*50}")
    click.echo(f" note CTA テスト")
    click.echo(f"{'='*50}")
    click.echo(f"  enable_note_cta: {enabled}")
    click.echo(f"  note_url:        '{note_url}' → {'設定済み' if note_url else '未設定'}")

    lp_path = PROJECT_ROOT / "exports" / "lp" / "daily" / "index.html"
    if not lp_path.exists():
        click.echo(f"\n  LP未生成。generate-daily-lp を先に実行してください。")
        return

    html = lp_path.read_text(encoding="utf-8")
    has_note_btn = f'data-track="note_click"' in html
    has_preparing = "準備中" in html or "公開予定" in html
    has_empty_link = 'href="#"' in html and 'note_click' in html

    click.echo(f"\n  LP内CTA状況:")
    if enabled and note_url:
        click.echo(f"  {'✅' if has_note_btn else '❌'} noteボタン（リンク付き）: {has_note_btn}")
        click.echo(f"  {'✅' if not has_preparing else '⚠️'} 「準備中」非表示: {not has_preparing}")
    elif enabled and not note_url:
        click.echo(f"  {'✅' if not has_note_btn else '❌'} noteボタン非表示: {not has_note_btn} (URL未設定→正常)")
        click.echo(f"  {'✅' if has_preparing else '❌'} 「準備中」表示: {has_preparing}")
    else:
        click.echo(f"  note CTA無効 → 表示なし（正常）")

    click.echo(f"  {'✅' if not has_empty_link else '❌'} 空リンクなし: {not has_empty_link}")
    click.echo(f"{'='*50}\n")


# ---- Phase 13: 本番前チェック ----

@cli.command("validate-price-links")
@click.option("--fix-csv", is_flag=True, help="検証結果をCSVのlink_verifiedに反映")
@click.option("--timeout", default=10, help="タイムアウト秒数 (default: 10)")
@click.option("--show-complement", is_flag=True, default=True,
              help="補完可能URLを表示 (default: True)")
def validate_price_links(fix_csv: bool, timeout: int, show_complement: bool):
    """買取URLのリンク検証を実行する（強化版）。

    チェック項目:
      1. 価格ありでURLが空の行を検出
      2. link_resolverで補完可能か確認
      3. URLが実際に開けるか（HTTP HEAD）
      4. 403/404/DNS/timeout → link_verified=false
      5. LP表示可否を報告
    """
    import csv as _csv
    from src.market.link_resolver import get_resolver

    try:
        import requests
    except ImportError:
        click.echo("ERROR: requests未インストール。pip install requests")
        sys.exit(1)

    _resolver = get_resolver()
    results = {"ok": [], "ng": [], "skip": [], "empty_with_price": [], "complemented": []}

    def check_url(url: str, label: str) -> str:
        if not url or url in ("#", ""):
            return "skip"
        try:
            resp = requests.head(url, timeout=timeout, allow_redirects=True,
                                 headers={"User-Agent": __import__("src.collectors.polite", fromlist=["HONEST_UA"]).HONEST_UA})
            if resp.status_code in (200, 301, 302, 403):
                results["ok"].append({"url": url, "label": label, "status": resp.status_code})
                return "ok"
            else:
                results["ng"].append({"url": url, "label": label, "status": resp.status_code})
                return "ng"
        except Exception as e:
            results["ng"].append({"url": url, "label": label, "error": str(e)})
            return "ng"

    W = 62
    click.echo(f"\n{'='*W}")
    click.echo(f"  買取価格リンク検証（強化版）")
    click.echo(f"{'='*W}")

    # ── 1. CSV 読み込み ──────────────────────────────────
    buyback_csv = PROJECT_ROOT / "data" / "manual_buyback_prices.csv"
    if not buyback_csv.exists():
        click.echo("  ⚠️  manual_buyback_prices.csv が見つかりません")
        return

    with open(buyback_csv, encoding="utf-8") as f:
        reader = _csv.DictReader(f)
        rows = list(reader)
        fieldnames = list(reader.fieldnames or [])

    click.echo(f"\n  📋 CSVチェック: {len(rows)} 行")
    click.echo(f"  {'─'*58}")

    seen_urls: set[str] = set()
    url_check_cache: dict[str, str] = {}

    for row in rows:
        url     = (row.get("url") or "").strip()
        shop    = row.get("buyback_shop", "")
        product = row.get("product_alias", "")
        price   = int(row.get("buyback_price", 0) or 0)
        verified = (row.get("link_verified") or "false").lower() == "true"

        # 2. 価格ありでURLが空 → link_resolverで補完できるか確認
        if price > 0 and not url:
            from src.market.buyback_csv_importer import SHOP_MAP
            shop_id = SHOP_MAP.get(shop, f"src_{shop}")
            comp_url, comp_type = _resolver.resolve_buyback_url(
                shop_id=shop_id, genre="iphone", db_url="", link_verified=False
            )
            if comp_url:
                results["complemented"].append({
                    "product": product, "shop": shop,
                    "price": price, "comp_url": comp_url, "comp_type": comp_type
                })
                status_icon = "🔗"
                status_note = f"補完可({comp_type}): {comp_url}"
            else:
                results["empty_with_price"].append({
                    "product": product, "shop": shop, "price": price
                })
                status_icon = "⚠️ "
                status_note = "補完不可・確認導線なし"
            if show_complement:
                click.echo(f"  {status_icon} {shop:<20} {product:<18} ¥{price:,}")
                click.echo(f"       → {status_note}")
            continue

        # URL未設定行をスキップ
        if not url:
            continue

        # 3. 同一URLは1回だけ検証
        if url in url_check_cache:
            http_status = url_check_cache[url]
        else:
            http_status = check_url(url, f"{shop}:{product}")
            url_check_cache[url] = http_status
            seen_urls.add(url)

        icon = {"ok": "✅", "ng": "❌", "skip": "⏭️"}.get(http_status, "?")
        lp_shown = "LP表示: リンクあり" if (http_status == "ok" and verified) else \
                   "LP表示: リンクなし（未検証）" if http_status == "ok" else \
                   "LP表示: テキストのみ"
        click.echo(f"  {icon} [{http_status.upper():<4}] {shop:<18} {url[:40]}")
        click.echo(f"       → {lp_shown}")

    # ── 4. fix-csv モード ───────────────────────────────
    if fix_csv:
        ng_urls = {r["url"] for r in results["ng"]}
        ok_urls = {r["url"] for r in results["ok"]}
        if "link_verified" not in fieldnames:
            fieldnames.append("link_verified")
        updated = []
        for row in rows:
            url = (row.get("url") or "").strip()
            if url in ok_urls:
                row["link_verified"] = "true"
            elif url in ng_urls:
                row["link_verified"] = "false"
            updated.append(row)
        with open(buyback_csv, "w", encoding="utf-8", newline="") as f:
            writer = _csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(updated)
        click.echo(f"\n  ✅ link_verified を更新しました")

    # ── 5. サマリ ──────────────────────────────────────
    click.echo(f"\n  {'─'*58}")
    click.echo(f"  【結果サマリ】")
    click.echo(f"  OK（開通）:               {len(results['ok'])} 件")
    click.echo(f"  NG（404/DNS/timeout）:     {len(results['ng'])} 件")
    click.echo(f"  空URL（価格あり）:         {len(results['empty_with_price'])} 件")
    click.echo(f"  空URL→補完可:             {len(results['complemented'])} 件")

    if results["ng"]:
        click.echo(f"\n  ❌ NGリンク一覧:")
        for r in results["ng"]:
            click.echo(f"     {r['label']}: {r['url']}")
            click.echo(f"       ({r.get('status', r.get('error', ''))})")

    if results["empty_with_price"]:
        click.echo(f"\n  ⚠️  URL未設定（補完不可）一覧:")
        for r in results["empty_with_price"]:
            click.echo(f"     {r['shop']}: {r['product']} ¥{r['price']:,} → 確認導線なし")

    if results["complemented"]:
        click.echo(f"\n  🔗 URL未設定→補完可（link_resolverで表示される）:")
        for r in results["complemented"]:
            click.echo(f"     {r['shop']}: {r['product']} → {r['comp_url']} ({r['comp_type']})")

    click.echo(f"\n{'='*W}\n")


@cli.command("prelaunch-check")
def prelaunch_check():
    """本番公開前の最終チェックリストを実行する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.pipeline.prelaunch_checker import run_prelaunch_check, summarize
        results = run_prelaunch_check(repo=repo)
        s = summarize(results)

        click.echo(f"\n{'='*70}")
        click.echo(f" 本番前チェックリスト ({s['total']} 項目)")
        # 実行日時（運営者向けのページが「いつのチェックか」を出すため）
        from datetime import datetime as _dt_pc, timedelta as _td_pc, timezone as _tz_pc
        click.echo(f" 実行日時: {_dt_pc.now(_tz_pc(_td_pc(hours=9))).isoformat(timespec='seconds')}")
        click.echo(f"{'='*70}")

        for r in results:
            icon = {"ok": "✅", "warning": "⚠️", "error": "❌"}[r["level"]]
            click.echo(f"  {icon} [{r['check']}] {r['message']}")

        click.echo(f"\n  --- サマリ ---")
        click.echo(f"  Errors:   {s['errors']}")
        click.echo(f"  Warnings: {s['warnings']}")
        click.echo(f"  OK:       {s['ok']}")

        if s["ready"]:
            click.echo(f"\n  ✅ 公開準備完了！")
            click.echo(f"  次のステップ:")
            click.echo(f"    git add . && git commit -m 'Launch LP' && git push")
            click.echo(f"    → GitHub Pages URL を確認")
        else:
            click.echo(f"\n  ❌ 修正が必要な項目があります:")
            for step in s["next_steps"]:
                click.echo(f"    {step}")

        if s["warnings"] > 0 and s["errors"] == 0:
            click.echo(f"\n  ℹ️ Warningは公開を妨げませんが、設定すると運用が改善します。")

        click.echo(f"{'='*70}\n")
    finally:
        db.close()


# =========================================
# Phase 14: 新商品スキャナー コマンド
# =========================================

@cli.command("scan-new-product-opportunities")
def scan_new_product_opportunities():
    """新商品・新モデルの転売候補をスキャンしてproduct_candidatesに保存する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        from src.market.new_product_scanner import NewProductScanner
        scanner = NewProductScanner(repository=repo)
        result = scanner.scan()
        click.echo(f"\n新商品スキャン完了:")
        click.echo(f"  新規追加:     {result['new']} 件")
        click.echo(f"  スキップ:     {result['skipped']} 件（既存候補）")
        click.echo(f"  更新:         {result['updated']} 件")
        click.echo(f"  エラー:       {len(result['errors'])} 件")
        if result["errors"]:
            for err in result["errors"][:5]:
                click.echo(f"    - {err}")
    finally:
        db.close()


@cli.command("list-new-product-candidates")
@click.option("--status", default=None, help="pending/watching/approved/rejected")
@click.option("--category", default=None, help="iphone/camera/game_console等")
@click.option("--limit", default=20, type=int)
def list_new_product_candidates(status, category, limit):
    """新商品候補一覧を表示する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        candidates = repo.list_product_candidates(status=status, limit=200)

        # カテゴリフィルタ
        if category:
            candidates = [c for c in candidates if getattr(c, "category", c.genre) == category]

        # 転売期待スコア降順
        candidates.sort(key=lambda c: c.resale_potential_score, reverse=True)
        candidates = candidates[:limit]

        click.echo(f"\n{'='*100}")
        click.echo(f" 新商品候補一覧 ({len(candidates)}件)")
        click.echo(f"{'='*100}")
        click.echo(f"  {'STATUS':<10} {'CATEGORY':<14} {'BRAND':<10} {'PRODUCT_NAME':<38} {'RESALE':>7} {'DIFF':>6} {'SALE_METHOD':<12}")
        click.echo(f"  {'-'*10} {'-'*14} {'-'*10} {'-'*38} {'-'*7} {'-'*6} {'-'*12}")

        for c in candidates:
            cat = getattr(c, "category", c.genre) or c.genre
            resale = c.resale_potential_score
            diff = c.difficulty_score
            sale = getattr(c, "sale_method", "normal")
            price = getattr(c, "official_price", None) or c.estimated_price
            price_str = f"¥{price:,}" if price else "---"
            click.echo(
                f"  {c.status:<10} {cat:<14} {c.brand:<10} {c.product_name[:37]:<38} "
                f"{resale:>6.0%} {diff:>5.0%} {sale:<12}"
            )
            click.echo(f"    ID: {c.id} | 価格: {price_str} | {getattr(c, 'release_date', '') or '発売日未定'}")

        click.echo(f"\n{'='*100}\n")
    finally:
        db.close()


@cli.command("watch-product-candidate")
@click.option("--candidate-id", required=True, help="候補ID")
def watch_product_candidate(candidate_id):
    """新商品候補をwatching状態に変更する。"""
    db = _get_db()
    try:
        db.init_schema()
        repo = Repository(db)
        repo.update_product_candidate_status(candidate_id, "watching")
        click.echo(f"Watching: {candidate_id}")
    finally:
        db.close()


# =========================================
@cli.command("daily-lp-update")
@click.option("--variant", default="A", help="LPバリアント (A/B/C)")
@click.option("--skip-link-check", is_flag=True, help="リンク検証をスキップ（高速化）")
def daily_lp_update(variant: str, skip_link_check: bool):
    """毎日12時更新用ワンコマンド。

    以下を順番に実行する:
    1. validate-price-links（--skip-link-checkでスキップ可）
    2. import-buyback-csv
    3. import-market-csv
    4. run-buyback-premium-check
    5. generate-daily-lp
    6. build-public-lp
    7. deploy-check-lp
    8. prelaunch-check

    git commit / push は手動で行うこと。
    """
    from datetime import datetime, timezone, timedelta
    from pathlib import Path
    import traceback

    JST = timezone(timedelta(hours=9))
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    started_at = datetime.now(tz=JST)

    W = 60  # 区切り線幅
    click.echo(f"\n{'='*W}")
    click.echo(f" 📅 Daily LP Update — {started_at.strftime('%Y-%m-%d %H:%M JST')}")
    click.echo(f"{'='*W}")

    summary = {
        "link_ok": 0, "link_ng": 0,
        "buyback_imported": 0, "market_imported": 0,
        "beginner_easy": 0, "advanced": 0,
        "deploy_errors": 0, "deploy_warnings": 0,
        "failed_step": None,
        "steps": [],
    }

    def step(n: int, label: str):
        click.echo(f"\n  [Step {n}/8] {label}...")

    def ok(msg: str):
        summary["steps"].append(("ok", msg))
        click.echo(f"    ✅ {msg}")

    def warn(msg: str):
        summary["steps"].append(("warn", msg))
        click.echo(f"    ⚠️  {msg}")

    def fail(step_label: str, msg: str):
        summary["steps"].append(("error", msg))
        summary["failed_step"] = step_label
        click.echo(f"    ❌ {msg}")

    try:
        # ------------------------------------------------------------------
        # Step 1: validate-price-links
        # ------------------------------------------------------------------
        step(1, "リンク検証 (validate-price-links)")
        if skip_link_check:
            warn("--skip-link-check 指定のためスキップ")
        else:
            try:
                import requests  # noqa
                from pathlib import Path as _P
                import csv as _csv

                _buyback_csv = PROJECT_ROOT / "data" / "manual_buyback_prices.csv"
                _seen: set = set()
                _ok_count = 0
                _ng_urls: list = []
                if _buyback_csv.exists():
                    with open(_buyback_csv, encoding="utf-8") as _f:
                        _reader = _csv.DictReader(_f)
                        for _row in _reader:
                            _url = _row.get("url", "").strip()
                            if not _url or _url in _seen:
                                continue
                            _seen.add(_url)
                            try:
                                _r = requests.head(
                                    _url, timeout=8, allow_redirects=True,
                                    headers={"User-Agent": __import__("src.collectors.polite", fromlist=["HONEST_UA"]).HONEST_UA},
                                )
                                if _r.status_code in (200, 301, 302, 403):
                                    _ok_count += 1
                                else:
                                    _ng_urls.append((_url, str(_r.status_code)))
                            except Exception as _e:
                                _ng_urls.append((_url, "DNS/timeout"))
                summary["link_ok"] = _ok_count
                summary["link_ng"] = len(_ng_urls)
                if _ng_urls:
                    warn(f"リンク OK:{_ok_count} / NG:{len(_ng_urls)}")
                    for _u, _s in _ng_urls[:5]:
                        click.echo(f"       NG: {_u} ({_s})")
                else:
                    ok(f"全リンクOK ({_ok_count}件)")
            except ImportError:
                warn("requestsがインストールされていないためスキップ")

        # ------------------------------------------------------------------
        # Step 2: import-buyback-csv
        # ------------------------------------------------------------------
        step(2, "買取CSV インポート")
        try:
            _buyback_file = PROJECT_ROOT / "data" / "manual_buyback_prices.csv"
            if not _buyback_file.exists():
                warn("data/manual_buyback_prices.csv が見つからない — スキップ")
            else:
                _db2 = _get_db()
                _db2.init_schema()
                _repo2 = Repository(_db2)
                from src.market.buyback_csv_importer import BuybackCSVImporter
                _result = BuybackCSVImporter(_repo2).import_file(str(_buyback_file))
                _db2.close()
                summary["buyback_imported"] = _result["imported"]
                if _result["errors"]:
                    warn(f"インポート: {_result['imported']}件成功 / {_result['skipped']}件スキップ")
                    for _e in _result["errors"][:3]:
                        click.echo(f"       {_e}")
                else:
                    ok(f"買取CSV: {_result['imported']}件インポート")
        except Exception as _e:
            fail("import-buyback-csv", f"{_e}")
            raise

        # ------------------------------------------------------------------
        # Step 3: import-market-csv
        # ------------------------------------------------------------------
        step(3, "市場価格CSV インポート")
        try:
            _market_file = PROJECT_ROOT / "data" / "manual_market_prices.csv"
            if not _market_file.exists():
                warn("data/manual_market_prices.csv が見つからない — スキップ")
            else:
                _db3 = _get_db()
                _db3.init_schema()
                _repo3 = Repository(_db3)
                from src.market.market_csv_importer import MarketCSVImporter
                _result3 = MarketCSVImporter(_repo3).import_file(str(_market_file))
                _db3.close()
                summary["market_imported"] = _result3.get("imported", 0)
                _skip3 = _result3.get("skipped", 0)
                if _result3.get("errors"):
                    warn(f"市場CSV: {_result3['imported']}件成功 / {_skip3}件スキップ")
                else:
                    ok(f"市場CSV: {_result3['imported']}件インポート")
        except ImportError:
            warn("MarketCSVImporter が見つからない — スキップ")
        except Exception as _e:
            warn(f"市場CSVインポートエラー（続行）: {_e}")

        # ------------------------------------------------------------------
        # Step 4: run-buyback-premium-check
        # ------------------------------------------------------------------
        step(4, "買取+プレ値統合ジョブ")
        try:
            _db4 = _get_db()
            _db4.init_schema()
            _repo4 = Repository(_db4)
            from src.jobs.buyback_premium_job import BuybackPremiumJob
            _job = BuybackPremiumJob(repository=_repo4)
            _jr = _job.run()
            _db4.close()
            ok(f"snapshots={_jr['snapshots_updated']} deals={_jr['beginner_deals']} errors={len(_jr['errors'])}")
            if _jr["errors"]:
                for _e in _jr["errors"][:2]:
                    warn(f"  job error: {_e}")
        except Exception as _e:
            fail("run-buyback-premium-check", f"{_e}")
            raise

        # ------------------------------------------------------------------
        # Step 5: generate-daily-lp
        # ------------------------------------------------------------------
        step(5, f"LP生成 (variant={variant})")
        try:
            _db5 = _get_db()
            _db5.init_schema()
            _repo5 = Repository(_db5)
            from src.content.daily_lp_generator import DailyLPGenerator
            _lp = DailyLPGenerator(repository=_repo5)
            _lr = _lp.generate(variant=variant)
            _db5.close()
            summary["beginner_easy"] = _lr.get("beginner_count", 0)
            summary["advanced"] = _lr.get("advanced_count", 0)
            ok(f"LP生成完了: beginner={_lr['beginner_count']} advanced={_lr['advanced_count']}")
            if _lr.get("forbidden_found"):
                warn(f"禁止表現を自動置換: {_lr['forbidden_found']}")
        except Exception as _e:
            fail("generate-daily-lp", f"{_e}")
            raise

        # ------------------------------------------------------------------
        # Step 6: build-public-lp
        # ------------------------------------------------------------------
        step(6, "docs/ ビルド")
        try:
            import sys as _sys
            _scripts = str(PROJECT_ROOT / "scripts")
            if _scripts not in _sys.path:
                _sys.path.insert(0, _scripts)
            import importlib
            import build_public_lp as _bpl
            importlib.reload(_bpl)
            _bpl.build()
            ok("docs/ ビルド完了")
        except Exception as _e:
            fail("build-public-lp", f"{_e}")
            raise

        # ------------------------------------------------------------------
        # Step 7: deploy-check-lp
        # ------------------------------------------------------------------
        step(7, "デプロイチェック")
        try:
            import importlib
            import deploy_check as _dc
            importlib.reload(_dc)
            _cr = _dc.check()
            _errs = [r for r in _cr if r["level"] == "error"]
            _warns = [r for r in _cr if r["level"] == "warning"]
            summary["deploy_errors"] = len(_errs)
            summary["deploy_warnings"] = len(_warns)
            if _errs:
                fail("deploy-check-lp",
                     f"deploy-check FAILED: errors={len(_errs)} warnings={len(_warns)}")
                for r in _errs:
                    click.echo(f"       ❌ [{r['check']}] {r['message']}")
                raise RuntimeError("deploy-check failed")
            else:
                ok(f"deploy-check PASSED ({len(_cr)}項目 / warnings={len(_warns)})")
                for r in _warns:
                    click.echo(f"       ⚠️  [{r['check']}] {r['message']}")
        except RuntimeError:
            raise
        except Exception as _e:
            fail("deploy-check-lp", f"{_e}")
            raise

        # ------------------------------------------------------------------
        # Step 8: prelaunch-check
        # ------------------------------------------------------------------
        step(8, "本番前チェック")
        try:
            _db8 = _get_db()
            _db8.init_schema()
            _repo8 = Repository(_db8)
            from src.pipeline.prelaunch_checker import run_prelaunch_check, summarize as _summ
            _pr = run_prelaunch_check(repo=_repo8)
            _db8.close()
            _ps = _summ(_pr)
            if _ps["errors"] > 0:
                fail("prelaunch-check",
                     f"prelaunch FAILED: errors={_ps['errors']} warnings={_ps['warnings']}")
                raise RuntimeError("prelaunch-check failed")
            else:
                ok(f"prelaunch PASSED (errors={_ps['errors']} warnings={_ps['warnings']})")
        except RuntimeError:
            raise
        except Exception as _e:
            fail("prelaunch-check", f"{_e}")
            raise

    except Exception:
        pass  # 各ステップで fail() を呼び済み

    # ------------------------------------------------------------------
    # 結果サマリ
    # ------------------------------------------------------------------
    elapsed = (datetime.now(tz=JST) - started_at).total_seconds()
    click.echo(f"\n{'='*W}")
    click.echo(f" 📊 Daily LP Update — 結果サマリ")
    click.echo(f"{'='*W}")
    click.echo(f"  実行時間:          {elapsed:.1f}秒")
    click.echo(f"  買取CSVインポート: {summary['buyback_imported']}件")
    click.echo(f"  市場CSVインポート: {summary['market_imported']}件")
    click.echo(f"  リンクNG件数:      {summary['link_ng']}件")
    click.echo(f"  beginner_easy案件: {summary['beginner_easy']}件")
    click.echo(f"  advanced候補:      {summary['advanced']}件")
    click.echo(f"  deploy-check:      errors={summary['deploy_errors']} / warnings={summary['deploy_warnings']}")

    if summary["failed_step"]:
        click.echo(f"\n  ❌ 失敗ステップ: {summary['failed_step']}")
        click.echo(f"  上のエラーメッセージを確認して修正してください。")
        click.echo(f"{'='*W}\n")
        sys.exit(1)
    else:
        click.echo(f"\n  ✅ 全ステップ完了！")
        click.echo(f"\n  📌 次のステップ（git push は手動で）:")
        click.echo(f"     git add docs/ exports/lp/daily/")
        click.echo(f"     git commit -m \"Update daily LP {started_at.strftime('%Y-%m-%d')}\"")
        click.echo(f"     git push")
        if summary["link_ng"] > 0:
            click.echo(f"\n  ℹ️  NGリンク {summary['link_ng']}件 あり → link_verified=false として処理済み（LP非表示）")
        click.echo(f"{'='*W}\n")


# =========================================
# 買取価格比較コマンド
# =========================================

@cli.command("list-buyback-comparison")
@click.option("--product", default=None, help="商品エイリアス（例: iphone17pro256）")
@click.option("--category", default=None, help="カテゴリ（例: iphone, apple, game_console）")
@click.option("--limit", default=10, help="表示件数（デフォルト: 10）")
def list_buyback_comparison(product: str, category: str, limit: int):
    """商品別の買取価格複数店舗比較を表示する。

    例:
      python3 -m src.cli list-buyback-comparison --product iphone17pro256
      python3 -m src.cli list-buyback-comparison --category apple
    """
    from src.db.database import Database
    from src.db.repository import Repository

    db = Database(); db.init_schema()
    repo = Repository(db)

    # 商品絞り込み
    all_products = repo.list_products()
    if product:
        # エイリアス or product_id で検索
        # product_id は "prod_iphone17pro_256" 形式。"iphone17pro256" 等のエイリアスにも対応
        _alias_norm = product.lower().replace("_", "").replace("-", "")
        targets = [p for p in all_products
                   if p.id == product
                   or p.id.replace("prod_", "").replace("_", "") == _alias_norm
                   or _alias_norm in p.name.lower().replace(" ", "").replace("_", "")]
    elif category:
        # カテゴリ絞り込み（genre / category / brand）
        cat_map = {
            "apple": ["iphone", "mac", "ipad", "apple_watch", "airpods"],
            "iphone": ["iphone"],
            "game": ["game_console"],
            "game_console": ["game_console"],
            "camera": ["camera"],
        }
        genres = cat_map.get(category, [category])
        targets = [p for p in all_products if p.genre in genres]
    else:
        targets = all_products

    if not targets:
        click.echo(f"対象商品が見つかりません。")
        return

    W = 60
    for p in targets[:limit]:
        rows = repo.list_buyback_prices_by_product(p.id, limit=10)
        if not rows:
            continue
        official = p.official_price or p.retail_price or 0
        click.echo(f"\n{'─' * W}")
        click.echo(f"  {p.name}")
        click.echo(f"  公式価格：¥{official:,}" if official else "  公式価格：不明")
        click.echo(f"  {'─' * (W - 2)}")
        click.echo(f"  {'順位':<4} {'買取店':<20} {'買取価格':>10} {'参考差額':>10} {'検証':<6}")
        click.echo(f"  {'─' * (W - 2)}")
        prices = []
        for i, r in enumerate(rows, start=1):
            bp = r.get("buyback_price", 0)
            sname = r.get("shop_name", "")
            diff = bp - official if official else 0
            diff_str = f"+¥{diff:,}" if diff >= 0 else f"−¥{abs(diff):,}"
            verified = "✅" if r.get("link_verified") else "未検証"
            prices.append(bp)
            click.echo(f"  {i:<4} {sname:<20} ¥{bp:,}  {diff_str:>10}  {verified}")
        if prices:
            import statistics
            click.echo(f"  {'─' * (W - 2)}")
            click.echo(f"  最高値:   ¥{max(prices):,}")
            if len(prices) >= 2:
                click.echo(f"  中央値:   ¥{int(statistics.median(prices)):,}")
            click.echo(f"  参照店舗: {len(prices)} 店舗")
    click.echo(f"{'─' * W}\n")


@cli.command("refresh-beginner-buyback-ranking")
def refresh_beginner_buyback_ranking():
    """beginner_deals の買取ランキングを再計算して更新する。

    import-buyback-csv 後に実行することで、複数店舗の価格順・中央値・
    buyback_prices_json を最新状態に更新します。
    """
    from src.db.database import Database
    from src.db.repository import Repository
    from src.market.beginner_deal_scanner import BeginnerDealScanner

    click.echo("買取ランキング再計算中...")
    db = Database(); db.init_schema()
    repo = Repository(db)
    scanner = BeginnerDealScanner(repo)

    results = scanner.scan_all()
    active = [r for r in results if r is not None]

    if not active:
        click.echo("  更新対象の案件が見つかりませんでした。")
        return

    updated = 0
    for deal in active:
        try:
            repo.upsert_beginner_deal(deal)
            updated += 1
        except Exception as e:
            click.echo(f"  ⚠️  {deal.product_name}: {e}")

    click.echo(f"\n  ✅ {updated} 件の買取ランキングを更新しました。")

    # iphone17pro256 の結果をサマリ表示
    sample = [d for d in active if "iphone17pro256" in d.product_id or "iPhone 17 Pro 256" in d.product_name]
    if sample:
        d = sample[0]
        click.echo(f"\n  📱 iPhone 17 Pro 256GB サマリ:")
        click.echo(f"     最高買取:   ¥{d.best_buyback_price:,}（{d.best_buyback_shop}）")
        if d.median_buyback_price:
            click.echo(f"     中央値:     ¥{d.median_buyback_price:,}")
        click.echo(f"     参照店舗:   {d.buyback_shop_count} 店舗")
        click.echo(f"     実質利益:   ¥{d.net_profit_jpy:,}")
        if d.best_link_verified:
            click.echo(f"     買取リンク: ✅ 検証済み → {d.best_buyback_url}")
        else:
            click.echo(f"     買取リンク: 未検証（LP非表示）")


# =========================================
# 抽選・販売イベント管理
# =========================================

@cli.command("scan-lottery-events")
@click.option("--expire-days", default=30, help="N日以上前のアクティブイベントをexpiredに変更")
def scan_lottery_events(expire_days: int):
    """抽選・販売イベントを商品候補DBから検出してlottery_eventsへ登録する。

    product_candidates + products テーブルの is_lottery / sale_method / lottery_start_at /
    lottery_end_at を参照して lottery_events テーブルへ同期します。
    """
    import uuid
    from src.db.database import Database
    from src.db.repository import Repository

    db = Database()
    db.init_schema()
    repo = Repository(db)

    W = 55
    click.echo(f"\n{'─'*W}")
    click.echo(" 🎰 抽選・販売イベントスキャン")
    click.echo(f"{'─'*W}")

    inserted = 0
    updated  = 0

    # 1) product_candidates から抽選・限定販売を検出
    try:
        candidates = repo.list_product_candidates(status=None, limit=200)
    except Exception as e:
        candidates = []
        click.echo(f"  ⚠️ candidates取得エラー: {e}")

    for c in candidates:
        sm = getattr(c, "sale_method", "") or ""
        is_lottery = getattr(c, "is_lottery", False)
        lott_start = getattr(c, "lottery_start_at", "") or ""
        lott_end   = getattr(c, "lottery_end_at",   "") or ""

        if not (is_lottery or sm in ("lottery", "reservation", "limited")):
            continue

        eid = f"cand_{c.id}"
        existing = [e for e in (repo.list_lottery_events(limit=300) or []) if e.get("id") == eid]

        event = {
            "id": eid,
            "product_id": getattr(c, "product_id", None),
            "source_id": None,
            "product_name": getattr(c, "product_name", "不明"),
            "brand": getattr(c, "brand", ""),
            "title": getattr(c, "product_name", "不明"),
            "sale_method": sm if sm in ("lottery","reservation","limited","soldout","waiting") else "lottery",
            "entry_start_at": lott_start or None,
            "entry_end_at": lott_end or None,
            "result_announcement_at": None,
            "sale_start_at": lott_start or None,
            "url": getattr(c, "official_url", "") or "",
            "status": "active",
            "detected_at": datetime.now(JST).isoformat(),
            "raw_text": getattr(c, "notes", "") or "",
        }
        repo.upsert_lottery_event(event)
        if existing:
            updated += 1
        else:
            inserted += 1

    # 2) products テーブルから is_lottery=1 の商品を検出
    try:
        products = repo.list_products(active_only=True)
    except Exception as e:
        products = []
        click.echo(f"  ⚠️ products取得エラー: {e}")

    for p in products:
        if not getattr(p, "is_lottery", False):
            continue
        eid = f"prod_{p.id}"
        existing = [e for e in (repo.list_lottery_events(limit=300) or []) if e.get("id") == eid]
        event = {
            "id": eid,
            "product_id": p.id,
            "source_id": None,
            "product_name": p.name,
            "brand": getattr(p, "brand", ""),
            "title": p.name,
            "sale_method": "lottery",
            "entry_start_at": None,
            "entry_end_at": None,
            "result_announcement_at": None,
            "sale_start_at": None,
            "url": getattr(p, "official_url", "") or "",
            "status": "active",
            "detected_at": datetime.now(JST).isoformat(),
            "raw_text": "",
        }
        repo.upsert_lottery_event(event)
        if existing:
            updated += 1
        else:
            inserted += 1

    # 3) 古いイベントをexpire
    expired = repo.expire_old_lottery_events(days=expire_days)

    db.close()

    click.echo(f"  ✅ 新規登録: {inserted} 件")
    click.echo(f"  🔄 更新:     {updated} 件")
    click.echo(f"  ⌛ 期限切れ: {expired} 件（{expire_days}日超）")
    total = repo.count_lottery_events(status="active") if False else (inserted + updated - expired)
    click.echo(f"\n  完了。lottery_events テーブルにイベントが登録されました。\n")


@cli.command("list-lottery-events")
@click.option("--status",      default=None,  help="フィルタ: active / closed / announced / expired")
@click.option("--sale-method", default=None,  help="フィルタ: lottery / reservation / limited / soldout / waiting")
@click.option("--limit",       default=30,    help="最大表示件数")
def list_lottery_events(status: str, sale_method: str, limit: int):
    """登録済みの抽選・販売イベントを一覧表示する。"""
    from src.db.database import Database
    from src.db.repository import Repository

    db = Database()
    db.init_schema()
    repo = Repository(db)

    events = repo.list_lottery_events(status=status, sale_method=sale_method, limit=limit)
    db.close()

    if not events:
        click.echo("  （該当するイベントはありません）")
        return

    METHOD_MAP = {
        "lottery":     "🎰抽選",
        "reservation": "📅予約",
        "limited":     "⚡限定",
        "soldout":     "❌売切",
        "waiting":     "⏳待機",
    }
    STATUS_MAP = {
        "active":    "✅受付中",
        "closed":    "🔒締切",
        "announced": "📢発表済",
        "expired":   "⌛期限切",
    }

    W = 70
    click.echo(f"\n{'─'*W}")
    click.echo(f" 🎰 抽選・販売イベント一覧 ({len(events)}件)")
    click.echo(f"{'─'*W}")
    click.echo(f"  {'商品名':<28} {'方式':<8} {'状態':<10} {'締切/開始日':<16} URL")
    click.echo(f"  {'─'*26} {'─'*6} {'─'*8} {'─'*14} {'─'*20}")

    for e in events:
        name    = (e.get("product_name") or "")[:27]
        method  = METHOD_MAP.get(e.get("sale_method",""), e.get("sale_method",""))
        st      = STATUS_MAP.get(e.get("status",""), e.get("status",""))
        date_   = (e.get("entry_end_at") or e.get("sale_start_at") or "")[:10]
        url     = (e.get("url") or "")[:30]
        click.echo(f"  {name:<28} {method:<8} {st:<10} {date_:<16} {url}")

    click.echo(f"{'─'*W}\n")


@cli.command("compare-advanced-market")
@click.option("--product", "product_id", default=None, help="商品ID (例: sonyalpha7c2)")
@click.option("--limit", default=10, help="表示件数")
def compare_advanced_market(product_id: str, limit: int):
    """上級者向け：国内中古市場と海外相場の比較を表示する。

    market_snapshots テーブルの overseas 情報と domestic_used_price を並べて表示する。
    """
    from src.db.database import Database
    from src.db.repository import Repository

    db = Database()
    db.init_schema()
    repo = Repository(db)

    if product_id:
        snaps = repo.list_premium_candidates_with_snapshots(limit=limit, user_level=None)
        snaps = [s for s in snaps if getattr(s, "product_id", "") == product_id]
    else:
        snaps = repo.list_premium_candidates_with_snapshots(limit=limit, user_level="advanced")

    db.close()

    if not snaps:
        click.echo("  （該当する上級者向け案件はありません）")
        return

    W = 80
    click.echo(f"\n{'─'*W}")
    click.echo(f" 📊 上級者向け国内/海外相場比較 ({len(snaps)}件)")
    click.echo(f"{'─'*W}")
    click.echo(f"  {'商品名':<28} {'国内定価':>10} {'国内中古':>10} {'海外相場':>10} {'差額':>10} {'方式':<8}")
    click.echo(f"  {'─'*26} {'─'*8} {'─'*8} {'─'*8} {'─'*8} {'─'*6}")

    for s in snaps:
        name     = getattr(s, "product_name", "")[:27]
        official = getattr(s, "official_price_jpy", None)
        domestic = getattr(s, "domestic_used_price_jpy", None)
        overseas = getattr(s, "overseas_price_jpy", None)
        gap      = getattr(s, "premium_gap_jpy", None)
        sm       = getattr(s, "sale_method", "")
        method   = {"lottery":"抽選","soldout":"売切","discontinued":"終了","limited":"限定"}.get(sm, sm or "通常")

        off_str = f"¥{official:,}" if official else "—"
        dom_str = f"¥{domestic:,}" if domestic else "—"
        ovr_str = f"¥{overseas:,}" if overseas else "—"
        gap_str = f"{gap:+,}" if gap else "—"

        click.echo(f"  {name:<28} {off_str:>10} {dom_str:>10} {ovr_str:>10} {gap_str:>10} {method:<8}")

    click.echo(f"{'─'*W}\n")


@cli.command("list-advanced-opportunities")
@click.option("--min-gap", default=5000, help="最低価格差 (円)")
@click.option("--limit",   default=20,   help="表示件数")
def list_advanced_opportunities(min_gap: int, limit: int):
    """上級者向け案件（国内中古仕入れ→海外売却差益）の候補を一覧表示する。

    premium_gap_jpy が min-gap 以上の案件を表示します。
    """
    from src.db.database import Database
    from src.db.repository import Repository

    db = Database()
    db.init_schema()
    repo = Repository(db)

    all_snaps = repo.list_premium_candidates_with_snapshots(limit=200, user_level=None)
    snaps = [s for s in all_snaps if (getattr(s, "premium_gap_jpy", 0) or 0) >= min_gap]
    snaps = sorted(snaps, key=lambda s: getattr(s, "premium_gap_jpy", 0) or 0, reverse=True)[:limit]

    db.close()

    if not snaps:
        click.echo(f"  （価格差¥{min_gap:,}以上の案件はありません）")
        return

    W = 75
    click.echo(f"\n{'─'*W}")
    click.echo(f" 🔍 上級者向け案件一覧 (差額¥{min_gap:,}以上、{len(snaps)}件)")
    click.echo(f"{'─'*W}")

    for i, s in enumerate(snaps, 1):
        name    = getattr(s, "product_name", "")
        gap     = getattr(s, "premium_gap_jpy", 0) or 0
        dom     = getattr(s, "domestic_used_price_jpy", None)
        ovr     = getattr(s, "overseas_price_jpy", None)
        diff    = getattr(s, "difficulty_score", 0) or 0
        sm      = getattr(s, "sale_method", "") or ""
        method  = {"lottery":"🎰抽選","soldout":"❌売切","discontinued":"🚫終了","limited":"⚡限定"}.get(sm, "📦通常")

        click.echo(f"\n  [{i}] {name}  {method}")
        click.echo(f"       国内中古: {'¥'+str(f'{dom:,}') if dom else '不明':>12}  "
                   f"海外相場: {'¥'+str(f'{ovr:,}') if ovr else '不明':>12}  "
                   f"差額: {gap:+,}円")
        click.echo(f"       難易度スコア: {diff:.2f}")

    click.echo(f"\n{'─'*W}\n")


# =========================================
if __name__ == "__main__":
    cli()
