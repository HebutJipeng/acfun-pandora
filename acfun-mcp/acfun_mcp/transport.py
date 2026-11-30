"""Shared, conservative HTTP pacing for every network path used by the MCP."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import threading
import time

import requests
from acfun_mcp.security import check_cancelled

MIN_INTERVAL = 2.0
FAILURE_DELAYS = (15.0, 30.0, 300.0)


class RequestLimitError(RuntimeError):
    pass


class RequestGate:
    def __init__(self):
        self.lock = threading.RLock()
        self.next_request = 0.0
        self.cooldown_until = 0.0
        self.failures = 0

    def run(self, operation):
        with self.lock:
            check_cancelled()
            now = time.monotonic()
            if now < self.cooldown_until:
                remaining = math.ceil(self.cooldown_until - now)
                raise RequestLimitError(f"请求已暂停，至少 {remaining} 秒后再试；不要循环重试或重启服务绕过限制")
            if self.failures >= 3:
                self.failures = 0
            delay = self.next_request - now
            if delay > 0:
                time.sleep(delay)
            check_cancelled()
            try:
                return operation()
            except requests.RequestException:
                self.failure()
                raise
            finally:
                # Wait after the preceding send finishes, so concurrent tools cannot burst.
                self.next_request = time.monotonic() + MIN_INTERVAL

    def failure(self, minimum=0):
        with self.lock:
            self.failures += 1
            delay = max(minimum, FAILURE_DELAYS[min(self.failures, 3) - 1])
            self.cooldown_until = max(self.cooldown_until, time.monotonic() + delay)

    def success(self):
        with self.lock:
            self.failures = 0

    def observe_data(self, data):
        if not isinstance(data, dict):
            self.success()
            return
        code = data.get("result")
        nested = data.get("errMsg")
        if data.get("isError") is True and isinstance(nested, dict):
            code = nested.get("result")
        if code in (12, 400002):
            self.failure(300 if code == 400002 else 60)
        elif data.get("isError") is True or (code is not None and code not in (0, 1, 100400002)):
            self.failure()
        else:
            self.success()


def retry_after_seconds(value):
    try:
        seconds = float(value)
        return max(0, seconds) if math.isfinite(seconds) else 0
    except (ValueError, TypeError):
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(0, (date - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0


gate = RequestGate()


class LimitedSession(requests.Session):
    def send(self, request, **kwargs):
        def send_once():
            # No redirect requests or transport retries may escape the shared gate.
            kwargs["allow_redirects"] = False
            adapter = self.get_adapter(request.url)
            if adapter.max_retries.total != 0:
                raise RequestLimitError("MCP 禁止启用 HTTP 自动重试")
            response = super(LimitedSession, self).send(request, **kwargs)
            if response.status_code not in (200, 206):
                minimum = 0
                if response.status_code in (429, 503):
                    minimum = max(60, retry_after_seconds(response.headers.get("Retry-After")))
                elif response.status_code == 403:
                    minimum = 300
                gate.failure(minimum)
            elif not kwargs.get("stream"):
                if "json" in response.headers.get("Content-Type", "").lower():
                    try:
                        gate.observe_data(response.json())
                    except ValueError:
                        gate.failure()
                else:
                    gate.success()
            return response
        try:
            return gate.run(send_once)
        except requests.RequestException as error:
            # Account/QR/upload tokens may be embedded in the original exception URL.
            raise RuntimeError(f"AcFun 网络请求失败：{type(error).__name__}") from None


def request(method, url, **kwargs):
    with LimitedSession() as session:
        return session.request(method, url, **kwargs)
