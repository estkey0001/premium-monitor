"""robots.txt準拠チェッカー。

対象URLがrobots.txtで許可されているかを確認する。
"""

import json
import logging
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

logger = logging.getLogger(__name__)

# デフォルトのUser-Agent
DEFAULT_USER_AGENT = "PremiumMonitor/1.0"

# robots.txt の取得結果（採用する運用。HTTP の状態ごとに、取得してよいか止めるかを決める）
#   loaded        : 200 で取得し解析できた → 解析結果で判定する
#   not_found     : 404・410（robots.txt が存在しない）→ robots.txt の制限は無いものとして扱う。
#                   ただしこれは「取得してよい」という許可ではない。データ利用の条件（公開許可台帳など）は別に満たす必要がある
#   unauthorized  : 401 → 停止
#   forbidden     : 403 → 停止
#   rate_limited  : 429 → 停止。Retry-After があれば尊重し、その時刻まで再取得しない（即時の再試行はしない）
#   unavailable   : 5xx・タイムアウト・DNS・TLS・通信の失敗 → 一時停止（取得しない。のちに再確認する）
#   unknown       : 上記以外（400・451・その他の 4xx・想定外の 3xx など）→ 判定不能として停止
ROBOTS_LOADED = "loaded"
ROBOTS_NOT_FOUND = "not_found"
ROBOTS_UNAUTHORIZED = "unauthorized"
ROBOTS_FORBIDDEN = "forbidden"
ROBOTS_RATE_LIMITED = "rate_limited"
ROBOTS_UNAVAILABLE = "unavailable"
ROBOTS_UNKNOWN = "unknown"
# 取得してよい状態は、この 2 つだけ（それ以外はすべて止める）
ROBOTS_PROCEED = frozenset({ROBOTS_LOADED, ROBOTS_NOT_FOUND})


def classify_status(code: int) -> str:
    """HTTP の状態から robots.txt の取得結果の区分を決める（比較の運用案と同じ表）。"""
    if code == 200:
        return ROBOTS_LOADED
    if code in (404, 410):
        return ROBOTS_NOT_FOUND
    if code == 401:
        return ROBOTS_UNAUTHORIZED
    if code == 403:
        return ROBOTS_FORBIDDEN
    if code == 429:
        return ROBOTS_RATE_LIMITED
    if 500 <= code <= 599:
        return ROBOTS_UNAVAILABLE
    return ROBOTS_UNKNOWN


def _retry_after_seconds(value) -> int | None:
    """Retry-After（秒数、または HTTP の日付）を、待つべき秒数にする。読めなければ None。"""
    if not value:
        return None
    v = str(value).strip()
    if v.isdigit():
        return int(v)
    try:
        from email.utils import parsedate_to_datetime
        from datetime import datetime, timezone
        d = parsedate_to_datetime(v)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return max(0, int((d - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return None


DEFAULT_429_COOLDOWN_S = 900        # 429 で Retry-After が無い・読めないときの待ち時間（秒）。この間は取り直さない
RETRY_STATE_PATH = Path(__file__).resolve().parent.parent.parent / ".private" / "robots_retry_after.json"


def _load_retry_state(path) -> dict:
    """別プロセスから引き継ぐ「再取得してよい時刻」。読めない・壊れている・形が違うときは空（= 引き継ぎなし。待たずに取るのではなく、新たに 1 回だけ確認する）。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in d.items() if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)} if isinstance(d, dict) else {}


def _save_retry_state(path, state: dict, now: float) -> None:
    """期限切れを除いて原子的に保存する（別プロセスが書き込み途中のファイルを読まない）。保存できなくても取得の判定は止めない（このプロセス内の記録は残る）。"""
    import os
    import tempfile
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in state.items() if v > now}, f)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        logger.warning("robots の Retry-After の記録を保存できなかった: %s", p)


class RobotsChecker:
    """robots.txtのルールを確認し、アクセス可否を判定する。"""

    def __init__(self, user_agent: str = DEFAULT_USER_AGENT, timeout: int = 10, retry_state_path=None):
        self.retry_state_path = RETRY_STATE_PATH if retry_state_path is None else retry_state_path
        self.user_agent = user_agent
        self.timeout = timeout
        self._parsers: dict[str, RobotFileParser | None] = {}
        # robots_url -> ROBOTS_LOADED / ROBOTS_NOT_FOUND / ROBOTS_UNKNOWN
        self._fetch_status: dict[str, str] = {}
        # robots_url -> 429 の Retry-After が示す、再取得してよい時刻（epoch 秒）。この時刻までは取得し直さない
        self._retry_after_until: dict[str, float] = {}

    def retry_after_seconds(self, url: str) -> int | None:
        """429 で Retry-After があったとき、あと何秒待つか（無ければ None）。"""
        import time
        ru = self._get_robots_url(url)
        until = max(self._retry_after_until.get(ru, 0.0), _load_retry_state(self.retry_state_path).get(ru, 0.0))     # 別プロセスの記録も含む
        return None if until <= time.time() else max(0, int(until - time.time()))

    def _get_robots_url(self, url: str) -> str:
        """URLからrobots.txtのURLを生成。"""
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}/robots.txt"

    def _fetch_parser(self, robots_url: str) -> RobotFileParser | None:
        """robots.txtを取得してパーサーを返す。取得失敗時はNone。"""
        import time
        until = max(self._retry_after_until.get(robots_url, 0.0), _load_retry_state(self.retry_state_path).get(robots_url, 0.0))   # 別プロセスの 429 も引き継ぐ
        if until > time.time():                                    # Retry-After の期限内は取りに行かない（期限が過ぎたら、下で 1 回だけ取り直す）
            self._retry_after_until[robots_url] = until
            self._fetch_status[robots_url] = ROBOTS_RATE_LIMITED
            return None
        if robots_url in self._parsers and not (self._fetch_status.get(robots_url) == ROBOTS_RATE_LIMITED):
            return self._parsers[robots_url]

        parser = RobotFileParser()
        parser.set_url(robots_url)
        try:
            response = requests.get(
                robots_url,
                timeout=self.timeout,
                headers={"User-Agent": self.user_agent},
            )
            status = classify_status(response.status_code)
            self._fetch_status[robots_url] = status
            if status == ROBOTS_LOADED:
                parser.parse(response.text.splitlines())
                self._parsers[robots_url] = parser
                logger.debug("robots.txt loaded: %s", robots_url)
                return parser
            if status == ROBOTS_RATE_LIMITED:
                wait = _retry_after_seconds((getattr(response, "headers", None) or {}).get("Retry-After"))
                wait = DEFAULT_429_COOLDOWN_S if wait is None else wait
                now = time.time()
                self._retry_after_until[robots_url] = now + wait
                st = _load_retry_state(self.retry_state_path)
                st[robots_url] = now + wait
                _save_retry_state(self.retry_state_path, st, now)       # 次のプロセスも期限内は取りに行かない
            logger.debug("robots.txt not loaded (status=%d → %s): %s", response.status_code, status, robots_url)
            self._parsers[robots_url] = None           # 同じプロセスでは取り直さない（即時の再試行をしない）
            return None
        except requests.RequestException as e:
            logger.warning("Failed to fetch robots.txt from %s: %s", robots_url, e)
            self._parsers[robots_url] = None
            self._fetch_status[robots_url] = ROBOTS_UNAVAILABLE   # タイムアウト・DNS・TLS・接続の失敗
            return None

    def is_allowed(self, url: str) -> bool:
        """指定URLへのアクセスがrobots.txtで許可されているか。

        robots.txt が存在しない（404・410）ときだけ制限なし。取得できなかった（401・403・429・5xx・通信の失敗・判定不能）ときは
        許可しない（取得失敗を一律に許可しない）。polite.robots_block_reason と同じ結果になる。
        """
        robots_url = self._get_robots_url(url)
        parser = self._fetch_parser(robots_url)

        if parser is None:
            return self._fetch_status.get(robots_url, ROBOTS_UNKNOWN) == ROBOTS_NOT_FOUND

        allowed = parser.can_fetch(self.user_agent, url)
        if not allowed:
            logger.warning("robots.txt DISALLOWED: %s", url)
        return allowed

    def robots_status(self, url: str) -> str:
        """robots.txt の判定根拠を返す（ログ・監視表示用）。

        Returns:
            "allowed" / "disallowed" : robots.txt を解析した結果
            "not_found"              : robots.txt が存在しない（404・410）
            "unauthorized" / "forbidden" / "rate_limited" / "unavailable" / "unknown" : 取得できなかった（すべて停止）
        """
        robots_url = self._get_robots_url(url)
        parser = self._fetch_parser(robots_url)
        status = self._fetch_status.get(robots_url, ROBOTS_UNKNOWN)
        if status != ROBOTS_LOADED or parser is None:
            return status
        return "allowed" if parser.can_fetch(self.user_agent, url) else "disallowed"

    def get_crawl_delay(self, url: str) -> int | None:
        """robots.txtのCrawl-delayを取得。未設定ならNone。"""
        robots_url = self._get_robots_url(url)
        parser = self._fetch_parser(robots_url)

        if parser is None:
            return None

        try:
            delay = parser.crawl_delay(self.user_agent)
            return int(delay) if delay is not None else None
        except Exception:
            return None

    def clear_cache(self) -> None:
        """キャッシュをクリア（テスト用）。"""
        self._parsers.clear()
        self._fetch_status.clear()
