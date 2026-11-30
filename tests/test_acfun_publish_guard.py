"""No-network regressions for account locks and durable publication deduplication."""
import concurrent.futures
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_acfun_publish import FakeClient, PRIMARY, SCRIPTS
import acfun_article as article
import acfun_video as video
import inbox
from publish_guard import account_key, fingerprint, publication_guard

COOKIE = "acPasstoken=fake; auth_key=123"


class PublicationGuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.image = self.data / "cover.jpg"
        self.image.write_bytes(b"fixture image")
        self.clip = self.data / "clip.mp4"
        self.clip.write_bytes(b"fixture video")
        self.draft = self.data / "draft.txt"
        self.draft.write_text("title\nbody\n[[IMAGE_1]]", encoding="utf-8")
        self.fp = fingerprint("article", "body", [self.image])

    def guard(self, post_id="one", title="title", cookie=COOKIE, **kwargs):
        return publication_guard(self.data, cookie, "article", title, self.fp, post_id, **kwargs)

    def test_submitted_and_unknown_outcomes_survive_cookie_refresh_and_retitle(self):
        for status in ("in_flight", "uncertain", "captcha_required", "submitted"):
            with self.subTest(status=status):
                with self.guard() as record:
                    record(status)
                with self.assertRaisesRegex(RuntimeError, "重复投稿"):
                    with self.guard("two", "renamed", "acPasstoken=refreshed; auth_key=123"):
                        self.fail("must block")
                for path in (self.data / "publications").glob("*.json"):
                    path.unlink()

    def test_cancelled_before_send_allows_retry_and_accounts_are_independent(self):
        with self.guard() as record:
            record("cancelled")
        with self.guard("two") as record:
            record("submitted", "123")
        with self.guard("three", cookie="acPasstoken=other; auth_key=456"):
            pass
        self.assertEqual(account_key(COOKIE), account_key("auth_key=123; acPasstoken=changed"))

    def test_captcha_retry_requires_same_record_and_explicit_flag(self):
        with self.guard() as record:
            record("captcha_required")
        with self.assertRaises(RuntimeError):
            with self.guard("two", retry_captcha=True):
                pass
        with self.guard(retry_captcha=True):
            pass

    def test_corrupt_ledger_fails_closed(self):
        path = self.data / "publications" / f"{account_key(COOKIE)}.json"
        path.parent.mkdir()
        for content in ('{', '{"version":1,"records":[]}', '{"version":1,"records":{"bad":{}}}'):
            path.write_text(content)
            with self.assertRaises((ValueError, RuntimeError)):
                with self.guard():
                    self.fail("must stop")

    def test_same_title_with_different_content_is_blocked(self):
        with self.guard() as record:
            record("submitted")
        with self.assertRaisesRegex(RuntimeError, "重复投稿"):
            with publication_guard(self.data, COOKIE, "article", "title", "a" * 64, "two"):
                pass

    def test_account_lock_excludes_another_process_using_different_id(self):
        code = ("import sys; from pathlib import Path; "
                f"sys.path.insert(0, {str(SCRIPTS)!r}); "
                "from publish_guard import publication_guard; "
                "guard=publication_guard(Path(sys.argv[1]), sys.argv[2], 'article', 'other', 'a'*64, 'two'); "
                "guard.__enter__(); guard.__exit__(None,None,None)")
        command = [sys.executable, "-c", code, str(self.data), COOKIE]
        with self.guard():
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("其他进程", result.stderr)
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def register(self, kind, post_id):
        inbox.register(self.data, post_id, PRIMARY, media_files=[str(self.image)],
                       video_files=[str(self.clip)] if kind == "video" else [])
        return SimpleNamespace(post_id=post_id, draft=self.draft, image=[self.image], image_source=PRIMARY,
                               description="body", tags=["tag"], category="fixture", creation_type=3,
                               video=[self.clip], cover=self.image, source_url=PRIMARY,
                               retry_captcha=False, reuse_uploaded=False)

    def test_concurrent_different_ids_submit_once_and_ledger_blocks_delayed_history(self):
        for kind, module in (("article", article), ("video", video)):
            with self.subTest(kind=kind):
                self.draft.write_text("title\nbody\n[[IMAGE_1]]")
                first_args = self.register(kind, kind + "-one")
                second_args = self.register(kind, kind + "-two")
                client, other = FakeClient(), FakeClient()
                entered, release = threading.Event(), threading.Event()

                def history(*args, **kwargs):
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("fixture timeout")
                    return None

                client.find_contribution = history
                with patch.object(module, "INBOX", self.data / "pending"), \
                        patch.object(article, "verify_saved_images", return_value={}):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(module.publish, client, first_args)
                        try:
                            self.assertTrue(entered.wait(3))
                            with self.assertRaisesRegex(RuntimeError, "其他进程"):
                                module.publish(other, second_args)
                        finally:
                            release.set()
                        self.assertEqual(future.result(timeout=5)["status"], "submitted")
                    # Remote history still returns nothing, even after changing the title.
                    self.draft.write_text("renamed\nbody\n[[IMAGE_1]]")
                    with self.assertRaisesRegex(RuntimeError, "重复投稿"):
                        module.publish(other, second_args)
                self.assertEqual(len(client.posts), 1)
                self.assertEqual(other.uploads, [])
                self.assertEqual(other.posts, [])

    def test_unknown_commit_outcome_blocks_different_id_before_upload(self):
        args = self.register("article", "one")
        other_args = self.register("article", "two")
        client, other = FakeClient(), FakeClient()
        client.post = lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("fixture"))
        with patch.object(article, "INBOX", self.data / "pending"):
            with self.assertRaises(TimeoutError):
                article.publish(client, args)
            with self.assertRaisesRegex(RuntimeError, "重复投稿"):
                article.publish(other, other_args)
        self.assertEqual(other.uploads, [])
        record = json.loads(next((self.data / "publications").glob("*.json")).read_text())
        self.assertEqual(next(iter(record["records"].values()))["status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
