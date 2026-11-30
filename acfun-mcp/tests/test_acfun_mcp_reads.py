import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acfun_mcp import backend as b


class ReadToolsTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(b.transport, "gate", b.transport.RequestGate())
        patcher.start()
        self.addCleanup(patcher.stop)

    def response(self, payload, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.iter_content.return_value = [json.dumps(payload).encode()]
        return response

    def test_api_never_sends_cookie_for_public_reads_or_follows_redirects(self):
        response = self.response({"result": 0, "rankList": []})
        with patch.object(b.transport, "request", return_value=response) as request, \
                patch.object(b, "effective_cookie") as cookie:
            b.api("rank/channel", {"rankLimit": 2})
        cookie.assert_not_called()
        self.assertNotIn("Cookie", request.call_args.kwargs["headers"])
        self.assertFalse(request.call_args.kwargs["allow_redirects"])
        self.assertEqual(request.call_args.args[1], "https://www.acfun.cn/rest/pc-direct/rank/channel")
        with patch.object(b.transport, "request", return_value=self.response({}, 302)):
            with self.assertRaisesRegex(RuntimeError, "HTTP 302"):
                b.api("user/personalInfo", cookie="fake")

    def test_private_post_uses_form_body_and_effective_session(self):
        with patch.object(b.transport, "request", return_value=self.response({"result": 0})) as request, \
                patch.object(b, "effective_cookie", return_value="acPasstoken=new; auth_key=8"):
            b.api("favorite/folder/info", {"folderId": "9"}, method="POST", authenticated=True)
        self.assertEqual(request.call_args.kwargs["data"], {"folderId": "9"})
        self.assertIsNone(request.call_args.kwargs["params"])
        self.assertEqual(request.call_args.kwargs["headers"]["Cookie"], "acPasstoken=new; auth_key=8")

    def test_api_rejects_business_errors_invalid_json_and_oversized_response(self):
        for data in ({"result": -401}, {}, [], {"result": 400002}):
            with self.subTest(data=data), patch.object(b.transport, "request", return_value=self.response(data)):
                with self.assertRaisesRegex(RuntimeError, "接口失败"):
                    b.api("test")
        response = self.response({})
        response.iter_content.return_value = [b"<html>not json</html>"]
        with patch.object(b.transport, "request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "有效 JSON"):
                b.api("test")
        response.iter_content.return_value = [b"x" * (8 * 1024 * 1024 + 1)]
        with patch.object(b.transport, "request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "8 MiB"):
                b.api("test")

    def test_api_network_error_does_not_expose_request_secrets(self):
        with patch.object(b.transport, "request", side_effect=b.requests.RequestException("secret-cookie")):
            with self.assertRaises(RuntimeError) as raised:
                b.api("user/personalInfo", cookie="secret-cookie")
        self.assertNotIn("secret-cookie", str(raised.exception))

    def test_rank_and_hot_search_require_correct_payloads(self):
        with patch.object(b, "api", return_value={"rankList": [{"contentId": 1, "title": "title", "mkey": "secret"}]}) as api:
            result = b.rank(70, "WEEK", 2)
        self.assertEqual(api.call_args.args[1]["rankPeriod"], "WEEK")
        self.assertNotIn("secret", json.dumps(result))
        with patch.object(b, "api", return_value={}):
            with self.assertRaises(RuntimeError):
                b.rank()
            with self.assertRaises(RuntimeError):
                b.hot_search()

    def test_user_feed_maps_resource_types_and_preserves_opaque_cursor(self):
        payload = {"feedList": [{"resourceId": 1, "caption": "title"}], "pcursor": "opaque+/=& next"}
        with patch.object(b, "api", return_value=payload) as api:
            first = b.user_feed("8", "video", "0", 2)
            self.assertEqual(api.call_args.args[1]["type"], 3)
            b.user_feed("8", "article", first["next_cursor"], 2)
            self.assertEqual(api.call_args.args[1]["type"], 4)
            self.assertEqual(api.call_args.args[1]["pcursor"], "opaque+/=& next")
        self.assertTrue(first["has_more"])
        self.assertFalse(b.feed_result({"feedList": [], "pcursor": "no_more"})["has_more"])
        for payload in ({"feedList": []}, {"feedList": {}, "pcursor": "1"}, {"feedList": [None], "pcursor": "1"}):
            with self.assertRaises(RuntimeError):
                b.feed_result(payload)

    def test_danmaku_resolves_part_id_instead_of_using_acid(self):
        payload = {"danmakus": [{"body": "弹幕", "position": 1234, "danmakuId": 8, "secret": "hidden"}],
                   "pcursor": "no_more", "totalCount": 1}
        with patch.object(b, "detail", return_value={"parts": [{"id": 111}, {"id": 222}]}), \
                patch.object(b, "api", return_value=payload) as api:
            result = b.danmaku("123", part=2)
            self.assertEqual(api.call_args.args[1]["resourceId"], "222")
            self.assertEqual(result["items"][0]["body"], "弹幕")
            self.assertFalse(result["has_more"])
            self.assertNotIn("hidden", json.dumps(result))
            with self.assertRaises(ValueError):
                b.danmaku("123", part=3)

    def test_favorite_types_have_correct_methods_ids_and_pagination(self):
        payload = {"favoriteList": [{"bangumiId": 8, "bangumiTitle": "番剧", "albumId": 9, "albumTitle": "合辑"}], "total": 3}
        with patch.object(b, "api", return_value=payload) as api:
            video = b.favorite_content(folder_id="7", limit=2)
            self.assertEqual(api.call_args.args[1]["folderId"], "7")
            self.assertEqual(api.call_args.kwargs["method"], "POST")
            self.assertTrue(video["has_more"])
            bangumi = b.favorite_content("bangumi", page=2, limit=2)
            self.assertEqual(api.call_args.kwargs["method"], "GET")
            self.assertEqual(bangumi["items"][0]["bangumiTitle"], "番剧")
            self.assertFalse(bangumi["has_more"])
            album = b.favorite_content("album")
            self.assertEqual(album["items"][0]["albumTitle"], "合辑")
            self.assertTrue(api.call_args.kwargs["authenticated"])
        with self.assertRaises(ValueError):
            b.favorite_content()
        with patch.object(b, "api", return_value={"favoriteList": [], "total": "unknown"}):
            with self.assertRaises(RuntimeError):
                b.favorite_content("article")

    def test_feed_summaries_preserve_moment_text_without_playback_fields(self):
        raw = {"resourceId": 8, "moment": {"text": "正文", "momentId": "8", "imgs": [], "cookie": "secret"},
               "ksPlayJson": "secret", "user": {"id": 9, "name": "UP", "token": "secret"}}
        summary = b.resource_summary(raw)
        self.assertEqual(summary["moment"]["text"], "正文")
        self.assertNotIn("secret", json.dumps(summary))

    def test_invalid_limits_and_types_fail_before_requests(self):
        operations = [lambda: b.rank(period="YEAR"), lambda: b.latest_videos(limit=0),
                      lambda: b.user_feed("8", "invalid"), lambda: b.favorite_content("invalid"),
                      lambda: b.browse_history(page=0), lambda: b.follow_feed(cursor="x" * 257)]
        with patch.object(b, "api") as api:
            for operation in operations:
                with self.assertRaises(ValueError):
                    operation()
            api.assert_not_called()

    def test_member_calls_use_pinned_cookie_after_login(self):
        client = MagicMock()
        with patch.object(b, "_session_cookie", "new-qr-cookie"), \
                patch.object(b.acfun_client, "AcFunClient", return_value=client) as create:
            b.member_operation(lambda value: value.channels())
        create.assert_called_once_with("new-qr-cookie", session_factory=b.transport.LimitedSession, allow_upload_fallback=False)
        client.member.close.assert_called_once()
        client.cdn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
