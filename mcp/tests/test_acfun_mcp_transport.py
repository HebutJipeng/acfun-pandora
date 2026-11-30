import concurrent.futures
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from requests.adapters import BaseAdapter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acfun_mcp import backend, transport


class Clock:
    def __init__(self):
        self.now = 100.0

    def sleep(self, seconds):
        self.now += seconds


class RecordingAdapter(BaseAdapter):
    def __init__(self, clock, responses=None):
        self.clock = clock
        self.calls = []
        self.responses = list(responses or [(200, {"result": 0}, {})])
        self.max_retries = MagicMock(total=0)

    def send(self, request, **kwargs):
        self.calls.append((self.clock.now, request.url))
        status, data, headers = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        response = requests.Response()
        response.request = request
        response.status_code = status
        response.url = request.url
        response.headers.update({"Content-Type": "application/json", **headers})
        response._content = json.dumps(data).encode()
        return response

    def close(self):
        pass


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.gate = transport.RequestGate()
        for target, value in (("gate", self.gate),):
            patcher = patch.object(transport, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in (("monotonic", lambda: self.clock.now), ("sleep", self.clock.sleep)):
            patcher = patch.object(transport.time, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def session(self, adapter):
        session = transport.LimitedSession()
        session.trust_env = False
        session.mount("https://", adapter)
        self.addCleanup(session.close)
        return session

    def test_concurrent_requests_share_interval_across_hosts_and_sessions(self):
        adapter = RecordingAdapter(self.clock)
        first, second = self.session(adapter), self.session(adapter)
        calls = [(first, "https://www.acfun.cn/a"), (second, "https://scan.acfun.cn/b"),
                 (first, "https://member.acfun.cn/c"), (second, "https://mediacloud.kuaishou.com/d")]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda pair: pair[0].get(pair[1]), calls))
        self.assertEqual([row[0] for row in adapter.calls], [100, 102, 104, 106])

    def test_delay_starts_after_previous_request_finishes(self):
        def slow():
            self.clock.now += 10
        self.gate.run(slow)
        self.gate.run(lambda: None)
        self.assertEqual(self.clock.now, 112)

    def test_network_errors_hide_tokens_and_still_start_cooldown(self):
        adapter = RecordingAdapter(self.clock)
        adapter.send = MagicMock(side_effect=requests.ConnectionError(
            "offline https://fixture/?qrLoginToken=FAKE_SECRET&upload_token=FAKE_SECRET"))
        session = self.session(adapter)
        with self.assertRaisesRegex(RuntimeError, "ConnectionError") as caught:
            session.get("https://scan.acfun.cn/check", params={"qrLoginToken": "FAKE_SECRET"})
        import traceback
        self.assertNotIn("FAKE_SECRET", "".join(traceback.format_exception(caught.exception)))
        self.assertEqual(self.gate.failures, 1)
        with self.assertRaises(transport.RequestLimitError):
            session.get("https://scan.acfun.cn/check")
        self.assertEqual(adapter.send.call_count, 1)

    def test_no_automatic_retry_and_failures_open_cooldown(self):
        adapter = RecordingAdapter(self.clock, [(500, {}, {})])
        session = self.session(adapter)
        for index, delay in enumerate((15, 30, 300), start=1):
            response = session.get("https://www.acfun.cn/read")
            self.assertEqual(response.status_code, 500)
            self.assertEqual(len(adapter.calls), index)
            self.assertEqual(self.gate.cooldown_until - self.clock.now, delay)
            with self.assertRaises(transport.RequestLimitError):
                session.get("https://member.acfun.cn/another")
            self.assertEqual(len(adapter.calls), index)
            self.clock.now += delay

    def test_rate_limit_honors_longer_retry_after_and_never_follows_redirects(self):
        adapter = RecordingAdapter(self.clock, [(429, {}, {"Retry-After": "120"})])
        session = self.session(adapter)
        session.get("https://www.acfun.cn/read")
        self.assertEqual(self.gate.cooldown_until, 220)
        self.clock.now = 220
        adapter.responses = [(302, {}, {"Location": "https://www.acfun.cn/redirect"})]
        response = session.get("https://www.acfun.cn/read", allow_redirects=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(adapter.calls), 2)

    def test_platform_rate_limit_captcha_and_network_errors_cool_down(self):
        for payload, delay in (({"result": 12}, 60),
                               ({"isError": True, "errMsg": {"result": 400002}}, 300)):
            self.gate.failures = 0
            self.gate.observe_data(payload)
            self.assertGreaterEqual(self.gate.cooldown_until - self.clock.now, delay)
        self.gate.cooldown_until = self.clock.now
        self.gate.failures = 0
        with self.assertRaises(requests.ConnectionError):
            self.gate.run(lambda: (_ for _ in ()).throw(requests.ConnectionError("offline")))
        self.assertEqual(self.gate.failures, 1)
        with self.assertRaises(transport.RequestLimitError):
            self.gate.run(lambda: None)

    def test_success_resets_consecutive_failures_after_cooldown(self):
        self.gate.failure()
        self.clock.now += 15
        self.gate.run(lambda: self.gate.observe_data({"result": 0}))
        self.assertEqual(self.gate.failures, 0)
        self.gate.failure()
        self.assertEqual(self.gate.cooldown_until - self.clock.now, 15)

    def test_retry_after_supports_http_dates_and_rejects_invalid_values(self):
        value = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
        self.assertGreater(transport.retry_after_seconds(value), 115)
        for value in (None, "nonsense", "inf", "nan", "-12"):
            self.assertEqual(transport.retry_after_seconds(value), 0)

    def test_member_and_qr_sessions_use_guarded_transport(self):
        with patch.object(backend, "effective_cookie", return_value="fake"):
            def check(client):
                self.assertIsInstance(client.member, transport.LimitedSession)
                self.assertIsInstance(client.cdn, transport.LimitedSession)
                self.assertFalse(client.allow_upload_fallback)
            backend.member_operation(check)
        with patch.object(backend.acfun_auth, "get_json", return_value={"result": -1}) as query:
            with self.assertRaises(RuntimeError):
                backend.Login().start()
        self.assertIsInstance(query.call_args.args[0], transport.LimitedSession)

    def test_search_and_comments_route_through_shared_api(self):
        with patch.object(backend, "api", return_value={"videoList": []}) as api:
            backend.search("test")
            self.assertEqual(api.call_args.args[0], "search/video")
        with patch.object(backend, "api", return_value={"sourceType": 3, "rootComments": [], "totalPage": 0}) as api:
            backend.comments("123")
            self.assertEqual(api.call_args.args[0], "comment/list")

    def test_streaming_read_failure_also_starts_cooldown(self):
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.iter_content.side_effect = requests.ConnectionError("body interrupted")
        with patch.object(transport, "request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "网络请求失败"):
                backend.api("douga/info", {"dougaId": "123"})
        self.assertEqual(self.gate.failures, 1)
        self.assertEqual(self.gate.cooldown_until - self.clock.now, 15)


if __name__ == "__main__":
    unittest.main()
