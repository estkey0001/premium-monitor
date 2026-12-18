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
ROBOTS_STATE_UNKNOWN = "state_unknown"      # 待機期限の状態ファイルが壊れている・読めない・保存できない（他プロセスの 429 の待機を確認できないので保留）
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


STATE_OK, STATE_ABSENT, STATE_CORRUPT = "ok", "absent", "corrupt"
_LOCK_TIMEOUT_S = 10.0


def _read_retry_state(path) -> tuple[dict, str]:
    """(待機期限, 状態)。状態: absent=ファイルが無い（初回起動。引き継ぎなしで通常どおり）／ok=読めた／corrupt=既存なのに読めない・形が違う
    （他プロセスの 429 の待機を確認できない。呼び出し側は取得を保留する。ファイルは書き換えない）。"""
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, STATE_ABSENT
    except (OSError, UnicodeError):                      # ディレクトリ・権限・文字コード
        return {}, STATE_CORRUPT
    try:
        d = json.loads(raw)
    except ValueError:
        return {}, STATE_CORRUPT
    if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) for k, v in d.items()):
        return {}, STATE_CORRUPT
    return {k: float(v) for k, v in d.items()}, STATE_OK


def _load_retry_state(path) -> dict:
    """待機期限だけを返す（状態を区別しない旧形式の呼び出し用。壊れている場合は空）。判断に使うときは _read_retry_state を使う。"""
    return _read_retry_state(path)[0]


def _write_state(path, state: dict) -> None:
    import os
    import tempfile
    p = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _record_retry_after(path, robots_url: str, until: float, now: float, lock_timeout_s: float | None = None) -> bool:
    """429 の「再取得してよい時刻」を、排他ロックの中で 読む→併合→書く。別のドメインの期限を失わず、同じドメインでは長い方を残す。
    ロックは別ファイル（<path>.lock）。プロセスが途中で終了してもロックは OS が解放する。書けなかったら False（このプロセス内の記録は残るので、取得の判定は止めたまま）。"""
    import time
    lock_timeout_s = _LOCK_TIMEOUT_S if lock_timeout_s is None else lock_timeout_s
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        import fcntl
        with open(p.with_name(p.name + ".lock"), "a+") as lf:
            end = time.monotonic() + lock_timeout_s
            while True:
                try:
                    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= end:
                        logger.warning("robots の Retry-After の記録のロックを取れなかった: %s", p)
                        return False
                    time.sleep(0.02)
            try:
                st, state = _read_retry_state(p)
                if state == STATE_CORRUPT:                                               # 既存ファイルが壊れているときは上書きしない（他ドメインの期限を失うため。人が復旧する）
                    logger.error("robots の Retry-After の状態ファイルが壊れている。復旧するまで取得を保留する: %s", p)
                    return False
                st[robots_url] = max(st.get(robots_url, 0.0), until)                     # 同一ドメインの競合は長い方を残す
                _write_state(p, {k: v for k, v in st.items() if v > now})                # 期限切れは落とす。別ドメインの記録はそのまま残す
                return True
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except (OSError, ImportError):
        logger.warning("robots の Retry-After の記録を保存できなかった: %s", p)
        return False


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
        self._state_failed = False                       # 待機期限を保存できなかった: このプロセスでは新たな取得をしない

    def retry_after_seconds(self, url: str) -> int | None:
        """429 で Retry-After があったとき、あと何秒待つか（無ければ None）。"""
        import time
        ru = self._get_robots_url(url)
        until = max(self._retry_after_until.get(ru, 0.0), _read_retry_state(self.retry_state_path)[0].get(ru, 0.0))     # 別プロセスの記録も含む
        return None if until <= time.time() else max(0, int(until - time.time()))

    def _get_robots_url(self, url: str) -> str:
        """URLからrobots.txtのURLを生成。"""
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}/robots.txt"

    def _fetch_parser(self, robots_url: str) -> RobotFileParser | None:
        """robots.txtを取得してパーサーを返す。取得失敗時はNone。"""
        import time
        shared, state = _read_retry_state(self.retry_state_path)
        until = max(self._retry_after_until.get(robots_url, 0.0), shared.get(robots_url, 0.0))     # 別プロセスの 429 も引き継ぐ
        if until > time.time():                                    # Retry-After の期限内は取りに行かない（期限が過ぎたら、下で 1 回だけ取り直す）
            self._retry_after_until[robots_url] = until
            self._fetch_status[robots_url] = ROBOTS_RATE_LIMITED
            return None
        if state == STATE_CORRUPT or self._state_failed:           # 他プロセスの待機を確認できない・待機を残せない: 取得を保留する（初回起動の不存在は通常どおり）
            self._fetch_status[robots_url] = ROBOTS_STATE_UNKNOWN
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
                if not _record_retry_after(self.retry_state_path, robots_url, now + wait, now):       # 次のプロセスも期限内は取りに行かない（排他ロックの中で併合）
                    self._state_failed = True                    # 保存に失敗: 待機を引き継げないので、このプロセスの他のドメインの取得も止める（このドメインは待機中のまま）
                    logger.error("robots の Retry-After を保存できなかったため、このプロセスの新たな robots.txt の取得を止める: %s", robots_url)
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
