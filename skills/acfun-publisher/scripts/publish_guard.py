"""Account-scoped publication lock and durable duplicate-submission ledger."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re

from acfun_client import save_json_atomic
from inbox import item_lock, validate_id

BLOCKED = {"in_flight", "uncertain", "captcha_required", "submitted"}
STATES = BLOCKED | {"cancelled"}


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(kind, body, files):
    # Titles and paths are excluded: renaming the same work must not defeat deduplication.
    value = [kind, body, [file_digest(path) for path in files]]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def account_key(cookie):
    if not isinstance(cookie, str):
        raise ValueError("投稿缺少有效账号凭证")
    uid = next((part.strip().split("=", 1)[1] for part in cookie.split(";")
                if part.strip().startswith("auth_key=")), "")
    if not re.fullmatch(r"[1-9][0-9]{0,29}", uid):
        raise ValueError("投稿凭证缺少有效的 auth_key UID")
    return hashlib.sha256(uid.encode()).hexdigest()


@contextmanager
def publication_guard(data_dir, cookie, kind, title, content_fingerprint, post_id, *, retry_captcha=False):
    """Hold the account lock from local/remote dedupe through commit acknowledgement."""
    validate_id(post_id)
    account = account_key(cookie)
    title_key = hashlib.sha256((kind + "\0" + title.strip()).encode()).hexdigest()
    path = Path(data_dir) / "publications" / f"{account}.json"
    with item_lock(Path(data_dir), "publish_" + account[:56]):
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"version": 1, "records": {}}
        if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("records"), dict):
            raise RuntimeError("本地投稿账本结构异常，停止投稿")
        for key, record in state["records"].items():
            if (not re.fullmatch(r"[a-f0-9]{64}", key) or not isinstance(record, dict)
                    or record.get("status") not in STATES
                    or not isinstance(record.get("fingerprint"), str)
                    or not re.fullmatch(r"[a-f0-9]{64}", record["fingerprint"])):
                raise RuntimeError("本地投稿账本记录异常，停止投稿")
            retry_same_captcha = (retry_captcha and record["status"] == "captcha_required"
                                  and record.get("post_id") == post_id and key == title_key
                                  and record["fingerprint"] == content_fingerprint)
            if not retry_same_captcha and record["status"] in BLOCKED and (key == title_key or record["fingerprint"] == content_fingerprint):
                raise RuntimeError("当前账号已有同名或相同内容的提交记录，禁止换素材 ID 重复投稿；请先核对历史")

        def record_submission(status, acid=None):
            if status not in STATES:
                raise ValueError("无效的投稿记录状态")
            record = {"fingerprint": content_fingerprint, "post_id": post_id, "status": status}
            if acid is not None:
                record["acid"] = str(acid)
            state["records"][title_key] = record
            save_json_atomic(path, state)

        yield record_submission
