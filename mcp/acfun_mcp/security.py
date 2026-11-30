"""Operator-controlled publishing policy and cooperative cancellation."""

import asyncio
from contextvars import ContextVar
import os
from pathlib import Path
import threading
import warnings

from PIL import Image

MCP_ROOT = Path(__file__).resolve().parents[1]
MAX_DRAFT_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 12_000_000
cancel_event = ContextVar("acfun_mcp_cancel_event", default=None)


class OperationCancelled(RuntimeError):
    cancelled_before_send = True


def check_cancelled():
    event = cancel_event.get()
    if event is not None and event.is_set():
        raise OperationCancelled("调用已取消，停止后续上传和投稿请求")


def writes_enabled():
    return os.environ.get("ACFUN_MCP_ENABLE_WRITES") == "1"


def require_writes():
    check_cancelled()
    if not writes_enabled():
        raise PermissionError("投稿默认关闭；需由本机操作者设置 ACFUN_MCP_ENABLE_WRITES=1 并重启 MCP")


def asset_root():
    value = os.environ.get("ACFUN_MCP_ASSET_ROOT")
    root = Path(value).expanduser() if value else MCP_ROOT / "assets"
    if not root.is_absolute():
        raise ValueError("ACFUN_MCP_ASSET_ROOT 必须是绝对路径")
    return root.resolve()


def checked_file(value, kind):
    check_cancelled()
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_relative_to(asset_root()):
        raise PermissionError("文件必须位于操作者指定的素材目录内，符号链接也不能指向目录外")
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError("文件必须是非空普通文件")
    if any(part.startswith(".") for part in path.relative_to(asset_root()).parts):
        raise PermissionError("禁止读取隐藏文件或隐藏目录中的素材")
    if kind == "draft":
        if path.suffix.lower() not in {".txt", ".md"} or path.stat().st_size > MAX_DRAFT_BYTES:
            raise ValueError("草稿必须是素材目录内不超过 1 MiB 的 TXT/Markdown 文件")
        with path.open("rb") as stream:
            content = stream.read(MAX_DRAFT_BYTES + 1)
        if len(content) > MAX_DRAFT_BYTES:
            raise ValueError("草稿超出 1 MiB")
        content.decode("utf-8")
    elif kind == "image":
        formats = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".gif": "GIF"}
        if path.suffix.lower() not in formats or path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("图片必须是 JPG/PNG/GIF，且不超过 12 MB")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    if image.format != formats[path.suffix.lower()] or image.width * image.height > 40_000_000:
                        raise ValueError("图片格式与扩展名不匹配，或尺寸超过 4000 万像素")
                    image.verify()
        except (OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise ValueError("图片内容校验失败") from error
    elif kind == "video":
        with path.open("rb") as stream:
            header = stream.read(12)
        if path.suffix.lower() != ".mp4" or header[4:8] != b"ftyp":
            raise ValueError("视频必须是具有 MP4 文件头的 .mp4 文件")
    else:
        raise ValueError("未知文件用途")
    return path


async def run_write(operation, *args):
    event = threading.Event()
    token = cancel_event.set(event)
    def execute():
        try:
            return operation(*args)
        except Exception:
            if event.is_set():
                # Cancellation was already delivered; publishers retain submission state.
                return None
            raise
    worker = asyncio.create_task(asyncio.to_thread(execute))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        event.set()
        # The thread checks this token before later requests. Consume its eventual result.
        worker.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
        raise
    finally:
        cancel_event.reset(token)
