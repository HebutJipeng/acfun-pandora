import asyncio
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

MCP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_ROOT))
from acfun_mcp import backend as b, security, transport


class FilePolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        environment = patch.dict(os.environ, {"ACFUN_MCP_ASSET_ROOT": str(self.assets), "ACFUN_MCP_ENABLE_WRITES": "1"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_default_policy_blocks_registration_and_publish_before_file_access(self):
        with patch.dict(os.environ, {"ACFUN_MCP_ENABLE_WRITES": "0"}), patch.object(b, "member_operation") as send:
            operations = [lambda: b.register_assets("x", "https://example.com"),
                          lambda: b.publish_article("x", "/missing", "text", ["tag"], ["/missing"], "https://example.com"),
                          lambda: b.upload_video("x", "/missing", ["tag"], ["/missing"], "/missing", "https://example.com", "a/b")]
            for operation in operations:
                with self.assertRaises(PermissionError):
                    operation()
            send.assert_not_called()

    def test_project_external_files_and_symlinks_are_rejected(self):
        outside = self.root / "outside.jpg"
        Image.new("RGB", (2, 2)).save(outside)
        with self.assertRaises(PermissionError):
            security.checked_file(outside, "image")
        link = self.assets / "link.jpg"
        link.symlink_to(outside)
        with self.assertRaises(PermissionError):
            security.checked_file(link, "image")

    def test_hidden_files_and_nonimages_cannot_be_registered_as_images(self):
        secret = self.assets / ".env"
        secret.write_text("FAKE_TOKEN=fixture")
        with self.assertRaises(PermissionError):
            b.register_assets("x", "https://example.com", [str(secret)])
        fake = self.assets / "renamed.jpg"
        fake.write_text("FAKE_TOKEN=fixture")
        with self.assertRaises(ValueError):
            b.register_assets("x", "https://example.com", [str(fake)])

    def test_image_extension_must_match_decoded_format(self):
        image = self.assets / "valid.png"
        Image.new("RGB", (2, 2)).save(image)
        self.assertEqual(security.checked_file(image, "image"), image.resolve())
        renamed = self.assets / "renamed.jpg"
        renamed.write_bytes(image.read_bytes())
        with self.assertRaisesRegex(ValueError, "不匹配"):
            security.checked_file(renamed, "image")

    def test_drafts_have_size_encoding_and_extension_limits(self):
        draft = self.assets / "draft.txt"
        draft.write_text("标题\n正文", encoding="utf-8")
        self.assertEqual(security.checked_file(draft, "draft"), draft.resolve())
        draft.write_bytes(b"x" * (security.MAX_DRAFT_BYTES + 1))
        with self.assertRaises(ValueError):
            security.checked_file(draft, "draft")
        draft.write_bytes(b"\xff")
        with self.assertRaises(UnicodeDecodeError):
            security.checked_file(draft, "draft")
        other = self.assets / "secret.json"
        other.write_text("fixture")
        with self.assertRaises(ValueError):
            security.checked_file(other, "draft")

    def test_video_header_is_checked_before_upload(self):
        path = self.assets / "fixture.mp4"
        path.write_text("not a video")
        with self.assertRaises(ValueError):
            security.checked_file(path, "video")
        path.write_bytes(b"\x00\x00\x00\x18ftypisom")
        self.assertEqual(security.checked_file(path, "video"), path.resolve())

    def test_cancellation_during_rate_wait_prevents_send(self):
        event = threading.Event()
        token = security.cancel_event.set(event)
        gate = transport.RequestGate()
        gate.next_request = 102
        try:
            with patch.object(transport.time, "monotonic", return_value=100), \
                    patch.object(transport.time, "sleep", side_effect=lambda _: event.set()):
                send = MagicMock()
                with self.assertRaises(security.OperationCancelled):
                    gate.run(send)
                send.assert_not_called()
        finally:
            security.cancel_event.reset(token)


class CancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_qr_tool_error_does_not_expose_token_or_signature(self):
        import mcp_server
        import requests
        import traceback
        from mcp.server.fastmcp.exceptions import ToolError

        login = b.Login()
        login.session = MagicMock()
        login.token = "FAKE_QR_TOKEN"
        login.signature = "FAKE_QR_SIGNATURE"
        login.deadline = float("inf")

        def offline(url, **kwargs):
            query = requests.Request("GET", url, params=kwargs["params"]).prepare()
            raise requests.ConnectionError("offline " + query.url)

        login.session.get.side_effect = offline
        with patch.object(mcp_server, "login", login):
            with self.assertRaises(ToolError) as caught:
                await mcp_server.mcp.call_tool("acfun_login_check", {})
        error = "".join(traceback.format_exception(caught.exception))
        self.assertIn("ConnectionError", error)
        self.assertNotIn("FAKE_QR_TOKEN", error)
        self.assertNotIn("FAKE_QR_SIGNATURE", error)

    async def run_fixture(self, block_at_commit):
        import mcp_server
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = root / "assets"
            assets.mkdir()
            image, draft = assets / "cover.jpg", assets / "draft.txt"
            Image.new("RGB", (2, 2)).save(image)
            draft.write_text("fixture title\nbody\n[[IMAGE_1]]")
            client = MagicMock()
            client.cookie = "acPasstoken=fake; auth_key=123"
            client.find_contribution.return_value = None
            client.article_category.return_value = ("110", "28")
            client.upload_image.return_value = "https://imgs.aixifan.com/fixture.jpg"

            def wait_then(value):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("fixture timed out")
                return value

            if block_at_commit:
                client.post.side_effect = lambda *args, **kwargs: wait_then({"articleId": "123"})
            else:
                client.find_contribution.side_effect = lambda *args, **kwargs: wait_then(None)

            def execute(operation, *args):
                try:
                    return operation(client, *args)
                finally:
                    finished.set()

            with patch.dict(os.environ, {"ACFUN_MCP_ENABLE_WRITES": "1", "ACFUN_MCP_ASSET_ROOT": str(assets)}), \
                    patch.object(b.acfun_client, "ROOT", root), \
                    patch.object(b.acfun_article, "INBOX", root / "data/pending"), \
                    patch.object(b, "member_operation", side_effect=execute), \
                    patch.object(b.acfun_article, "verify_saved_images", return_value={}):
                b.register_assets("cancel-test", "https://example.com", [str(image)])
                task = asyncio.create_task(mcp_server.acfun_publish_article(
                    "cancel-test", str(draft), "fixture", ["tag"], [str(image)], "https://example.com"))
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                release.set()
                self.assertTrue(await asyncio.to_thread(finished.wait, 3))
                await asyncio.sleep(0)
                if block_at_commit:
                    # Already sent commits cannot be recalled: preserve the acknowledgement.
                    client.post.assert_called_once()
                    item = b.inbox.read_json(root / "data/pending/cancel-test.json")
                    self.assertEqual(item["submission"]["acid"], "123")
                else:
                    client.upload_image.assert_not_called()
                    client.post.assert_not_called()

    async def test_cancelled_preparation_cannot_continue_to_upload_or_publish(self):
        await self.run_fixture(False)

    async def test_already_sent_publish_acknowledgement_is_saved_after_cancellation(self):
        await self.run_fixture(True)


if __name__ == "__main__":
    unittest.main()
