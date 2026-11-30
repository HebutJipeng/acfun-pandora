import base64
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from acfun_mcp import backend


def comment_row():
    return {"commentId": 9, "userId": 8, "sourceId": 123, "sourceType": 3,
            "content": "评论", "timestamp": 1700000000000, "likeCount": 2}


class BackendTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"ACFUN_MCP_ENABLE_WRITES": "1", "ACFUN_MCP_ASSET_ROOT": tempfile.gettempdir()})
        environment.start()
        self.addCleanup(environment.stop)
        patcher = patch.object(backend, "_session_cookie", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ids_reject_other_hosts_paths_and_nonpositive_numbers(self):
        for value in ("123", "ac123", "am123", "https://www.acfun.cn/v/ac123",
                      "https://www.acfun.cn/a/ac123/", "https://www.acfun.cn/moment/am123"):
            self.assertEqual(backend.content_id(value), "123")
        for value in (True, "0", "-1", "../123", "https://evil.test/v/ac123",
                      "https://www.acfun.cn.evil.test/v/ac123", "https://www.acfun.cn/v/ac123?next=evil"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                backend.content_id(value)

    def test_invalid_limits_fail_before_network(self):
        with patch.object(backend, "api") as api:
            for kwargs in ({"limit": 31}, {"page": 0}, {"limit": -1}, {"sort": 0}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    backend.search("test", **kwargs)
            with self.assertRaises(ValueError):
                backend.comments("123", limit=True)
            with self.assertRaises(ValueError):
                backend.crawl("test", max_videos=11)
            api.assert_not_called()

    def test_search_uses_real_page_and_reports_truncation(self):
        payload = {"totalNum": 45, "videoList": [
            {"contentId": i, "title": "标题", "userName": "UP"} for i in range(1, 31)]}
        with patch.object(backend, "api", return_value=payload) as api:
            data = backend.search("test", page=2, limit=2)
        self.assertEqual(api.call_args.args, ("search/video", {"keyword": "test", "pCursor": 2, "sortType": 1}))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["page_size"], 30)
        self.assertEqual(data["videos"][0]["url"], "https://www.acfun.cn/v/ac1")
        with patch.object(backend, "api", return_value={}):
            with self.assertRaisesRegex(RuntimeError, "结构异常"):
                backend.search("test")

    def test_detail_checks_identity_and_excludes_playback_secrets(self):
        data = {"dougaId": 123, "title": "标题", "user": {"id": 8, "name": "UP"},
                "currentVideoInfo": {"ksPlayJson": "signed URL"}, "mkey": "secret",
                "videoList": [{"id": 12, "title": "P1", "ksPlayJson": "secret"}]}
        with patch.object(backend, "api", return_value=data):
            result = backend.detail("ac123", "video")
            self.assertEqual(result["title"], "标题")
            self.assertEqual(result["parts"], [{"id": 12, "title": "P1"}])
            self.assertNotIn("secret", json.dumps(result))
            with self.assertRaisesRegex(RuntimeError, "不匹配"):
                backend.detail("ac124", "video")

    def test_comments_validate_type_pagination_and_preserve_reply_root(self):
        data = {"sourceType": 3, "totalPage": 2, "curPage": 1, "rootComments": [comment_row()]}
        with patch.object(backend, "api", return_value=data):
            result = backend.comments("ac123", limit=10)
        self.assertTrue(result["has_more"])
        self.assertEqual(result["comments"][0]["comment_id"], "9")
        data["subComments"] = data.pop("rootComments")
        with patch.object(backend, "api", return_value=data) as api:
            result = backend.comments("123", root_id="7")
            self.assertEqual(api.call_args.args[0], "comment/sublist")
            self.assertEqual(result["comments"][0]["root_comment_id"], "7")
        for malformed in ({}, {**data, "sourceType": 1}, {**data, "curPage": 2},
                          {**data, "totalPage": "2"}):
            with patch.object(backend, "api", return_value=malformed):
                with self.assertRaises(RuntimeError):
                    backend.comments("123", root_id="7")

    def test_comment_limit_is_honored_when_platform_ignores_count(self):
        data = {"sourceType": 3, "totalPage": 1, "rootComments": [comment_row(), comment_row()]}
        with patch.object(backend, "api", return_value=data):
            result = backend.comments("123", limit=1)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["page_count"], 2)
        self.assertTrue(result["truncated"])
        self.assertFalse(result["has_more"])

    def test_article_preserves_ordered_body_parts_and_moment_checks_identity(self):
        data = {"articleId": 123, "parts": [{"title": "第一节", "content": "<p>正文</p>"},
                                            {"title": "第二节", "content": "<p>末尾</p>"}]}
        with patch.object(backend, "api", return_value=data):
            result = backend.detail("ac123", "article")
            self.assertEqual(result["parts"], data["parts"])
        with patch.object(backend, "api", return_value={"moment": {"momentId": 123, "text": "动态", "imgs": ["image"]}}):
            self.assertEqual(backend.detail("am123", "moment")["text"], "动态")
            self.assertEqual(backend.detail("am123", "moment")["imgs"], ["image"])
            with self.assertRaisesRegex(RuntimeError, "不匹配"):
                backend.detail("am124", "moment")

    def test_crawl_reports_failed_video_instead_of_empty_success(self):
        with patch.object(backend, "search", return_value={"videos": [{"acid": "1"}, {"acid": "2"}]}), \
                patch.object(backend, "comments", side_effect=[{"comments": []}, RuntimeError("限流")]), \
                patch.object(backend.time, "sleep"):
            result = backend.crawl("test")
        self.assertFalse(result["complete"])
        self.assertEqual(result["results"][1]["error"], "限流")

    def test_login_start_replaces_old_session_and_does_not_return_tokens(self):
        login = backend.Login()
        old = MagicMock()
        login.session = old
        response = {"result": 0, "imageData": base64.b64encode(b"png").decode(),
                    "qrLoginToken": "secret-token", "qrLoginSignature": "secret-signature"}
        with patch.object(backend.acfun_auth, "get_json", return_value=response):
            result = login.start()
        old.close.assert_called_once()
        self.assertEqual(result["image"], b"png")
        self.assertNotIn("secret", str(result))
        login.reset()

    def test_login_roundtrip_saves_private_file_only_after_verification(self):
        login = backend.Login()
        session = MagicMock()
        session.cookies.get_dict.return_value = {"acPasstoken": "fake", "auth_key": "8"}
        login.session, login.deadline = session, float("inf")
        login.token, login.signature = "token", "first"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "session.json"
            with patch.object(backend.acfun_client, "SESSION_FILE", target), \
                    patch.object(backend.acfun_auth, "get_json", side_effect=[
                        {"result": 0, "qrLoginSignature": "second"}, {"result": 0}]) as api, \
                    patch.object(backend, "check_credential", return_value={"logged_in": True}) as verify:
                self.assertEqual(login.check()["status"], "confirming")
                self.assertFalse(target.exists())
                self.assertEqual(login.check()["status"], "done")
                self.assertEqual(api.call_args.kwargs["qrLoginSignature"], "second")
                verify.assert_called_once_with("acPasstoken=fake; auth_key=8")
                self.assertEqual(json.loads(target.read_text())["cookie"], "acPasstoken=fake; auth_key=8")
                with patch.dict(os.environ, {"ACFUN_COOKIE": "acPasstoken=old; auth_key=99"}):
                    self.assertEqual(backend.effective_cookie(), "acPasstoken=fake; auth_key=8")
                if os.name != "nt":
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(login.session)
        session.close.assert_called_once()

    def test_login_expiry_and_failed_verification_do_not_save_credentials(self):
        login = backend.Login()
        self.assertEqual(login.check()["status"], "no_session")
        login.session, login.deadline = MagicMock(), 0
        self.assertEqual(login.check()["status"], "timeout")
        login.session, login.deadline, login.scanned = MagicMock(), float("inf"), True
        login.session.cookies.get_dict.return_value = {"acPasstoken": "fake", "auth_key": "8"}
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "session.json"
            with patch.object(backend.acfun_client, "SESSION_FILE", target), \
                    patch.object(backend.acfun_auth, "get_json", return_value={"result": 0}), \
                    patch.object(backend, "check_credential", side_effect=RuntimeError("无效登录")):
                with self.assertRaisesRegex(RuntimeError, "无效登录"):
                    login.check()
                self.assertFalse(target.exists())
        login.reset()

    def test_credential_check_requires_identity(self):
        with patch.object(backend, "api") as api:
            api.return_value = {"result": 0}
            with self.assertRaises(RuntimeError):
                backend.check_credential()
            api.return_value = {"info": {"userId": 8, "cookie": "secret"}}
            self.assertEqual(backend.check_credential(), {"logged_in": True, "user_id": 8})

    def test_late_scan_gets_its_own_confirmation_deadline(self):
        login = backend.Login()
        login.session, login.deadline = MagicMock(), 120
        clock = [119]
        def scan(*args, **kwargs):
            clock[0] = 121
            return {"result": 0, "qrLoginSignature": "second"}
        with patch.object(backend.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(backend.acfun_auth, "get_json", side_effect=scan):
            self.assertEqual(login.check()["status"], "confirming")
            self.assertEqual(login.deadline, 251)
        login.reset()

    def test_registration_is_local_and_preserves_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "cover.jpg"
            from PIL import Image
            Image.new("RGB", (2, 2)).save(image)
            with patch.object(backend.acfun_client, "ROOT", root), \
                    patch.object(backend.acfun_client, "AcFunClient") as client:
                data = backend.register_assets("post-1", "https://example.com/source", [str(image)])
                self.assertEqual(data["images"], 1)
                with self.assertRaisesRegex(ValueError, "已存在"):
                    backend.register_assets("post-1", "https://example.com/source", [str(image)])
                client.assert_not_called()

    def test_publish_adapters_call_existing_workflows_with_correct_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            draft, image, video = (root / name for name in ("draft.txt", "cover.jpg", "part.mp4"))
            from PIL import Image
            draft.write_text("标题\n正文")
            Image.new("RGB", (2, 2)).save(image)
            video.write_bytes(b"\x00\x00\x00\x18ftypisom")
            with patch.object(backend, "member_operation", return_value={"status": "submitted"}) as operation:
                backend.publish_article("post-1", str(draft), "摘要", ["测试"], [str(image)], "https://example.com/1")
                self.assertIs(operation.call_args.args[0], backend.acfun_article.publish)
                self.assertEqual(operation.call_args.args[1].image, [image.resolve()])
                backend.upload_video("post-2", str(draft), ["测试"], [str(video)], str(image), "https://example.com/2", "科技/数码")
                self.assertIs(operation.call_args.args[0], backend.acfun_video.publish)
                args = operation.call_args.args[1]
                self.assertEqual(args.video, [video.resolve()])
                self.assertFalse(args.reuse_uploaded)
                self.assertFalse(args.retry_captcha)
                backend.upload_video("post-2", str(draft), ["测试"], [str(video)], str(image),
                                     "https://example.com/2", "科技/数码", reuse_uploaded=True)
                self.assertTrue(operation.call_args.args[1].reuse_uploaded)
            with patch.object(backend, "member_operation") as operation:
                with self.assertRaises(ValueError):
                    backend.upload_video("post-2", str(draft), ["测试"], [str(image)], str(image), "https://example.com/2", "科技/数码")
                operation.assert_not_called()


def _has_mcp_sdk() -> bool:
    try:
        return importlib.util.find_spec("mcp.server.fastmcp") is not None
    except ModuleNotFoundError:
        return False


@unittest.skipUnless(_has_mcp_sdk(), "安装 mcp/requirements.txt 后运行 MCP 协议测试")
class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_tool_registration_annotations_and_native_qr_image(self):
        import mcp_server
        tools = {tool.name: tool for tool in await mcp_server.mcp.list_tools()}
        self.assertEqual(len(tools), 25)
        self.assertTrue(tools["acfun_search"].annotations.readOnlyHint)
        self.assertNotIn("acfun_upload_video", tools)
        self.assertNotIn("acfun_register_assets", tools)
        with patch.object(mcp_server.login, "start", return_value={"status": "qrcode_ready", "image": b"png"}):
            result = await mcp_server.mcp.call_tool("acfun_login", {})
        # FastMCP may return content directly or a (content, structuredContent) tuple.
        content = result[0] if isinstance(result, tuple) else result
        self.assertEqual([part.type for part in content], ["text", "image"])
        self.assertEqual(base64.b64decode(content[1].data), b"png")

    async def test_stdio_handshake_list_and_invalid_tool_call_without_network(self):
        import anyio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        # Starting from another cwd ensures no reliance on the caller's working directory.
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_server.py")], cwd=tempfile.gettempdir(),
                                       env={"ACFUN_MCP_ENABLE_WRITES": "0"})
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    initialized = await session.initialize()
                    self.assertEqual(initialized.serverInfo.name, "acfun-mcp")
                    tools = await session.list_tools()
                    self.assertEqual(len(tools.tools), 25)
                    result = await session.call_tool("acfun_comments", {"source_id": "https://evil.test/123"})
                    self.assertTrue(result.isError)

    async def test_write_tools_require_operator_startup_opt_in(self):
        import anyio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_server.py")],
                                       cwd=tempfile.gettempdir(), env={"ACFUN_MCP_ENABLE_WRITES": "1"})
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    self.assertEqual(len(tools), 28)
                    self.assertFalse(tools["acfun_publish_article"].annotations.readOnlyHint)
                    result = await session.call_tool("acfun_register_assets", {
                        "post_id": "blocked", "source_url": "https://example.com",
                        "images": [str(ROOT / "README.md")],
                    })
                    self.assertTrue(result.isError)
                    result = await session.call_tool("acfun_search", {"keyword": "test", "limit": -1})
                    self.assertTrue(result.isError)


if __name__ == "__main__":
    unittest.main()
