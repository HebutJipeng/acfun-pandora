"""Sensitive request parameters must not appear in user-visible exceptions."""
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/acfun-publisher/scripts"))
import acfun_auth
from acfun_client import AcFunClient


class NetworkErrorTests(unittest.TestCase):
    def assert_redacted(self, operation):
        with self.assertRaisesRegex(RuntimeError, "ConnectionError") as caught:
            operation()
        formatted = "".join(traceback.format_exception(caught.exception))
        self.assertNotIn("FAKE_SECRET", formatted)
        self.assertTrue(caught.exception.__suppress_context__)

    def test_qr_member_and_cdn_errors_hide_original_url_and_cookie(self):
        session = MagicMock()
        error = requests.ConnectionError("offline https://fixture/?token=FAKE_SECRET Cookie=FAKE_SECRET")
        for method in (session.get, session.post, session.request):
            method.side_effect = error
        client = AcFunClient("acPasstoken=FAKE_SECRET; auth_key=123", session_factory=lambda: session)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "image.jpg"
            path.write_bytes(b"fixture")
            for operation in (
                lambda: acfun_auth.get_json(session, "scanResult", qrLoginToken="FAKE_SECRET"),
                lambda: client.post("/common/api/getPersonalInfo"),
                lambda: client.channels(),
                lambda: client._cdn_call("GET", "mediacloud.kuaishou.com", "resume", "FAKE_SECRET"),
                lambda: client._upload_direct(path, "FAKE_SECRET", "upload.kuaishouzt.com"),
                lambda: client.public_url("article", "123"),
            ):
                with self.subTest(operation=operation):
                    self.assert_redacted(operation)


if __name__ == "__main__":
    unittest.main()
