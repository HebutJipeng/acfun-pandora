"""AcFun HTTP operations. Importing this module never logs in or publishes."""

import base64
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Literal

import requests

MCP_ROOT = Path(__file__).resolve().parents[1]
REPO = MCP_ROOT.parent
# The skills remain independently installable; reuse their source in this checkout.
for directory in ("acfun-publisher", "acfun-comment-lottery"):
    sys.path.insert(0, str(REPO / "skills" / directory / "scripts"))

import acfun_article
import acfun_auth
import acfun_client
import acfun_video
import inbox
import lottery
from acfun_mcp import transport
from acfun_mcp import security

ContentType = Literal["video", "article", "moment"]
PublishType = Literal["video", "article"]
_session_cookie = None


def effective_cookie():
    # A successful QR login owns this MCP process, even if an old env override exists.
    return _session_cookie or acfun_client.load_cookie()


def api(path, params=None, *, method="GET", authenticated=False, cookie=None):
    with transport.gate.lock:
        return _api(path, params, method=method, authenticated=authenticated, cookie=cookie)


def _api(path, params=None, *, method="GET", authenticated=False, cookie=None):
    """Fixed-host requests only; never follow redirects with an account Cookie."""
    if not re.fullmatch(r"[A-Za-z0-9_/-]+", path) or ".." in path:
        raise ValueError("非法 AcFun API 路径")
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.acfun.cn/"}
    if authenticated or cookie is not None:
        headers["Cookie"] = cookie if cookie is not None else effective_cookie()
    try:
        with transport.request(method, "https://www.acfun.cn/rest/pc-direct/" + path,
                              params=params if method == "GET" else None,
                              data=params if method == "POST" else None,
                              headers=headers, timeout=30, allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                raise RuntimeError(f"AcFun {path} 返回 HTTP {response.status_code}")
            body = bytearray()
            try:
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > 8 * 1024 * 1024:
                        raise RuntimeError("AcFun 响应超出 8 MiB")
            except requests.RequestException:
                # Streaming errors happen after send() returns, outside its failure hook.
                transport.gate.failure()
                raise
            data = json.loads(body)
    except requests.RequestException as error:
        # Request exceptions can contain QR tokens or URLs; return only the failure kind.
        raise RuntimeError(f"AcFun {path} 网络请求失败：{type(error).__name__}") from None
    except ValueError:
        transport.gate.failure()
        raise RuntimeError(f"AcFun {path} 未返回有效 JSON") from None
    transport.gate.observe_data(data)
    if not isinstance(data, dict) or data.get("result") != 0:
        code = data.get("result") if isinstance(data, dict) else None
        if code in (None, 1):
            transport.gate.failure()
        raise RuntimeError(f"AcFun {path} 接口失败 result={code}；验证码或登录失效时停止操作")
    return data


def rows(data, field):
    value = data.get(field)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise RuntimeError(f"AcFun 响应缺少有效 {field} 列表")
    return value


def pick(data, fields):
    return {key: data[key] for key in fields if key in data}


def resource_summary(item):
    """Return useful feed metadata without playback tokens or unrelated user state."""
    result = pick(item, ("resourceId", "resourceType", "contentId", "dougaId", "articleId", "id",
                         "title", "caption", "articleTitle", "contentTitle", "description", "contentDesc",
                         "viewCount", "commentCount", "bananaCount", "likeCount", "stowCount", "danmakuCount",
                         "createTime", "createTimeMillis", "contributeTime", "durationMillis",
                         "userId", "userName", "authorId", "coverUrl", "videoCover"))
    result.update(pick(item, ("bangumiId", "bangumiTitle", "bangumiDesc", "albumId", "albumTitle",
                              "albumDesc", "coverImage", "views", "stows", "updateTime")))
    if isinstance(item.get("user"), dict):
        result["author"] = pick(item["user"], ("id", "name", "userId", "userName"))
    if isinstance(item.get("moment"), dict):
        result["moment"] = pick(item["moment"], ("momentId", "text", "imgs", "imgInfos", "momentType"))
    return result


def bounded(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} 必须是 {low}-{high} 的整数")
    return value


def content_id(value):
    """Accept numeric IDs, ac/am IDs and AcFun content URLs only."""
    text = str(value).strip()
    match = re.fullmatch(r"(?:https://www\.acfun\.cn/(?:v/ac|a/ac|moment/am))?([1-9][0-9]{0,29})/?", text)
    if not match:
        match = re.fullmatch(r"(?:ac|am)([1-9][0-9]{0,29})", text, re.IGNORECASE)
    if not match:
        raise ValueError("请提供正整数 ID、ac/am ID 或完整 AcFun 内容链接")
    return match[1]


def require_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 不能为空")
    return value.strip()


def kind_checked(kind):
    if kind not in lottery.TYPES:
        raise ValueError("content_type 必须是 video/article/moment")
    return kind


def search(keyword, page=1, limit=10, sort=1):
    keyword = require_text(keyword, "keyword")
    bounded(page, "page", 1, 1000)
    bounded(limit, "limit", 1, 30)
    bounded(sort, "sort", 1, 5)
    result = api("search/video", {"keyword": keyword, "pCursor": page, "sortType": sort})
    items = result.get("videoList")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise RuntimeError("AcFun 搜索响应结构异常")
    videos = [{"acid": str(item.get("contentId") or item.get("id")),
               "title": item.get("title"), "author": item.get("userName"),
               "user_id": item.get("userId"), "views": item.get("viewCount"),
               "comments": item.get("commentCount"), "duration": item.get("playDuration"),
               "url": f"https://www.acfun.cn/v/ac{item.get('contentId') or item.get('id')}"}
              for item in items[:limit]]
    return {"keyword": keyword, "page": page, "page_size": 30, "total": result.get("totalNum"),
            "count": len(videos), "videos": videos,
            "note": "limit 仅截取当前页，下一页按平台每页30条翻页"}


def detail(source_id, content_type):
    source_id = content_id(source_id)
    kind_checked(content_type)
    path, field = {"video": ("douga/info", "dougaId"), "article": ("article/info", "articleId"),
                   "moment": ("moment/detail", "momentId")}[content_type]
    payload = api(path, {field: source_id, "supportZtEmot": "true"})
    data = payload.get("moment") if content_type == "moment" else payload
    if not isinstance(data, dict) or str(data.get(field)) != source_id:
        raise RuntimeError("AcFun 详情返回的内容 ID 不匹配")
    # Do not expose playback credentials, signed media URLs or unrelated page data.
    fields = ("title", "description", "body", "content", "text", "imgs", "imgInfos", "createTime",
              "createTimeMillis", "durationMillis",
              "viewCount", "commentCount", "likeCount", "bananaCount", "stowCount", "danmakuCount")
    result = {key: data[key] for key in fields if key in data}
    owner = data.get("user") or {}
    result.update(acid=source_id, content_type=content_type,
                  author={key: owner[key] for key in ("id", "name", "signature", "fanCountValue") if key in owner})
    if content_type == "video":
        result["parts"] = [{key: part[key] for key in ("id", "title", "durationMillis") if key in part}
                           for part in data.get("videoList", [])]
    elif content_type == "article":
        parts = data.get("parts")
        if not isinstance(parts, list) or any(not isinstance(part, dict) or not isinstance(part.get("content"), str)
                                              for part in parts):
            raise RuntimeError("AcFun 文章正文结构异常")
        result["parts"] = [{"title": part.get("title", ""), "content": part["content"]} for part in parts]
    return result


def comments(source_id, content_type="video", page=1, limit=30, root_id=None):
    source_id = content_id(source_id)
    kind_checked(content_type)
    bounded(page, "page", 1, 1000)
    bounded(limit, "limit", 1, 100)
    params = {"sourceId": source_id, "sourceType": lottery.TYPES[content_type],
              "page": page, "count": limit, "showHotComments": "true", "supportZtEmot": "true"}
    path, key = "comment/list", "rootComments"
    if root_id is not None:
        params["rootCommentId"] = content_id(root_id)
        path, key = "comment/sublist", "subComments"
    data = api(path, params)
    if data.get("sourceType") != params["sourceType"] or not isinstance(data.get(key), list):
        raise RuntimeError("AcFun 评论响应结构异常")
    total = data.get("totalPage")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0 or data.get("curPage", page) != page:
        raise RuntimeError("AcFun 评论分页元数据异常")
    page_count = len(data[key])
    rows = [lottery.normalize(row, source_id, params["sourceType"], params.get("rootCommentId"))
            for row in data[key][:limit]]
    return {"source_id": source_id, "content_type": content_type, "page": page,
            "total_pages": total, "has_more": page < total, "count": len(rows), "comments": rows,
            "page_count": page_count, "truncated": page_count > limit,
            "note": "平台可能忽略请求数量；truncated=true 时用更大 limit 重读同一页，再翻页"}


def crawl(keyword, max_videos=3, comments_per_video=20):
    bounded(max_videos, "max_videos", 1, 10)
    bounded(comments_per_video, "comments_per_video", 1, 100)
    videos = search(keyword, limit=max_videos)["videos"]
    results = []
    for index, item in enumerate(videos):
        if index:
            time.sleep(0.5)
        try:
            result = comments(item["acid"], limit=comments_per_video)
            results.append({"video": item, "comments_page": result})
        except (ValueError, RuntimeError, OSError) as error:
            results.append({"video": item, "error": str(error)})
    return {"keyword": keyword, "results": results,
            "complete": all("error" not in row for row in results),
            "note": "每个视频仅采集一页评论，不代表全部评论"}


class Login:
    """One QR session per MCP process; no credentials are returned to the model."""

    def __init__(self):
        self.lock = threading.Lock()
        self.session = None
        self.token = self.signature = None
        self.deadline = 0
        self.scanned = False

    def reset(self):
        if self.session:
            self.session.close()
        self.session = None
        self.token = self.signature = None
        self.deadline = 0
        self.scanned = False

    def start(self):
        with self.lock:
            self.reset()
            session = transport.LimitedSession()
            session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://www.acfun.cn/login/"})
            try:
                data = acfun_auth.get_json(session, "start", type="WEB_LOGIN")
                if data.get("result") != 0:
                    raise RuntimeError(f"AcFun 无法生成二维码：{data.get('result')}")
                image = base64.b64decode(data["imageData"], validate=True)
                lifetime = min(max(int(data.get("expireTime", 120000)) / 1000, 1), 120)
                self.token, self.signature = data["qrLoginToken"], data["qrLoginSignature"]
                self.deadline = time.monotonic() + lifetime
                self.session = session
            except Exception:
                session.close()
                self.reset()
                raise
            return {"status": "qrcode_ready", "expires_in": lifetime, "image": image,
                    "message": "请用 AcFun App 扫码确认，然后调用 acfun_login_check"}

    def check(self):
        with self.lock:
            if not self.session:
                return {"status": "no_session", "message": "请先调用 acfun_login"}
            if time.monotonic() >= self.deadline:
                self.reset()
                return {"status": "timeout"}
            path = "acceptResult" if self.scanned else "scanResult"
            data = acfun_auth.get_json(self.session, path, qrLoginToken=self.token,
                                      qrLoginSignature=self.signature)
            code = data.get("result")
            if code == 100400002:
                self.reset()
                return {"status": "timeout"}
            if code != 0:
                # Unknown codes are errors, not a successful login or endless polling.
                raise RuntimeError(f"AcFun 扫码接口返回错误码 {code}；可重新调用 acfun_login")
            if not self.scanned:
                self.signature = data["qrLoginSignature"]
                self.scanned = True
                self.deadline = time.monotonic() + 130
                return {"status": "confirming", "message": "请在手机上确认，再调用 acfun_login_check"}
            cookies = self.session.cookies.get_dict(domain=".acfun.cn")
            if not {"acPasstoken", "auth_key"} <= cookies.keys():
                raise RuntimeError("扫码确认后未返回完整 Cookie")
            cookie = "; ".join(f"{key}={value}" for key, value in cookies.items())
            check_credential(cookie)
            target = acfun_client.SESSION_FILE
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".session-", dir=target.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump({"cookie": cookie}, stream)
                os.replace(tmp, target)
            finally:
                Path(tmp).unlink(missing_ok=True)
            global _session_cookie
            _session_cookie = cookie
            self.reset()
            return {"status": "done", "message": "登录成功，凭证已保存到本地"}


def check_credential(cookie=None):
    result = api("user/personalInfo", authenticated=True, cookie=cookie)
    info = result.get("info")
    if not isinstance(info, dict) or not info.get("userId"):
        raise RuntimeError("AcFun 未返回当前用户 ID，请重新扫码登录")
    return {"logged_in": True, "user_id": info["userId"]}


def member_operation(operation, *args, **kwargs):
    client = acfun_client.AcFunClient(effective_cookie(), session_factory=transport.LimitedSession,
                                     allow_upload_fallback=False)
    try:
        return operation(client, *args, **kwargs)
    finally:
        client.member.close()
        client.cdn.close()


def channels():
    return member_operation(lambda client: {"channels": client.channels()})


def contributions(content_type="video", page=0, keyword=""):
    if content_type not in ("video", "article"):
        raise ValueError("content_type 必须是 video/article")
    bounded(page, "page", 0, 1000)
    result = member_operation(lambda client: client.contributions(content_type, cursor=page, keyword=keyword))
    if not isinstance(result.get("feed"), list):
        raise RuntimeError("AcFun 投稿列表结构异常")
    fields = ("articleId", "dougaId", "contentId", "title", "caption", "status", "isLocked")
    return {"page": page, "items": [{key: row[key] for key in fields if key in row}
                                   for row in result["feed"]]}


def contribution_status(source_id, content_type="video"):
    if content_type not in ("video", "article"):
        raise ValueError("content_type 必须是 video/article")
    module = acfun_video if content_type == "video" else acfun_article
    return member_operation(module.status, content_id(source_id))


def register_assets(post_id, source_url, images=None, videos=None):
    security.require_writes()
    item = inbox.register(acfun_client.ROOT / "data", post_id, source_url,
                          media_files=[security.checked_file(value, "image") for value in (images or [])],
                          video_files=[security.checked_file(value, "video") for value in (videos or [])])
    return {"post_id": item["id"], "status": "registered", "images": len(item["media_files"]),
            "videos": len(item["video_files"])}


def publish_article(post_id, draft_path, description, tags, images, source_url,
                    category="新闻资讯", creation_type=3):
    security.require_writes()
    inbox.validate_id(post_id)
    require_text(description, "description")
    if not tags or any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        raise ValueError("至少需要一个非空标签")
    if not images:
        raise ValueError("文章至少需要一张已登记图片")
    if creation_type not in (1, 3):
        raise ValueError("creation_type 必须是 1（原创）或 3（转载）")
    args = SimpleNamespace(post_id=post_id, draft=security.checked_file(draft_path, "draft"), description=description,
                           tags=tags, image=[security.checked_file(value, "image") for value in images],
                           image_source=source_url, category=category, creation_type=creation_type,
                           check_cancelled=security.check_cancelled)
    return member_operation(acfun_article.publish, args)


def upload_video(post_id, draft_path, tags, video_paths, cover_path, source_url, category, reuse_uploaded=False):
    security.require_writes()
    inbox.validate_id(post_id)
    if not tags or any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        raise ValueError("至少需要一个非空标签")
    if not 1 <= len(video_paths) <= 10:
        raise ValueError("视频数量必须为 1-10")
    paths = [security.checked_file(value, "video") for value in video_paths]
    cover = security.checked_file(cover_path, "image")
    if any(path.suffix.lower() != ".mp4" for path in paths):
        raise ValueError("视频必须为 MP4")
    if cover.suffix.lower() not in {".jpg", ".jpeg", ".png", ".gif"}:
        raise ValueError("封面必须为 JPG/PNG/GIF")
    if category.count("/") != 1:
        raise ValueError("category 必须为 主分区/子分区")
    inbox.https_url(source_url, "来源 URL")
    args = SimpleNamespace(post_id=post_id, draft=security.checked_file(draft_path, "draft"), tags=tags,
                           video=paths, cover=cover, source_url=source_url, category=category,
                           reuse_uploaded=reuse_uploaded, retry_captcha=False,
                           check_cancelled=security.check_cancelled)
    return member_operation(acfun_video.publish, args)


def rank(channel_id=0, period="DAY", limit=10):
    bounded(channel_id, "channel_id", 0, 100000)
    bounded(limit, "limit", 1, 30)
    if period not in ("DAY", "THREE_DAYS", "WEEK"):
        raise ValueError("period 必须是 DAY/THREE_DAYS/WEEK")
    data = api("rank/channel", {"channelId": channel_id, "rankPeriod": period, "rankLimit": limit})
    return {"period": period, "channel_id": channel_id,
            "items": [resource_summary(item) for item in rows(data, "rankList")[:limit]]}


def hot_search():
    data = api("homePage/searchDefault")
    keywords = data.get("searchKeywords")
    if not isinstance(keywords, list):
        raise RuntimeError("AcFun 未返回热搜词列表")
    return {"keywords": keywords, "trends": data.get("tendencyKeywords", []),
            "default": data.get("searchDefaultInfo")}


def cursor_checked(cursor):
    if not isinstance(cursor, str) or len(cursor) > 256:
        raise ValueError("cursor 必须是不超过256字符的字符串")
    return cursor


def feed_result(data, field="feedList"):
    cursor = data.get("pcursor")
    if not isinstance(cursor, (str, int)) or isinstance(cursor, bool):
        raise RuntimeError("AcFun 未返回有效分页游标")
    # Keep opaque cursors exactly as supplied. "no_more" is the platform end marker.
    return {"items": [resource_summary(item) for item in rows(data, field)],
            "next_cursor": str(cursor), "has_more": str(cursor) not in ("no_more", "-1"),
            "total": data.get("totalCount")}


def latest_videos(channel_id=0, cursor="", limit=10):
    bounded(channel_id, "channel_id", 0, 100000)
    bounded(limit, "limit", 1, 30)
    return feed_result(api("homePage/rank/lastActiveDouga", {"bizType": 1, "channelId": channel_id,
                       "rankLimit": limit, "pcursor": cursor_checked(cursor)}), "dougaList")


def user_info(user_id):
    uid = content_id(user_id)
    data = api("user/userInfo", {"userId": uid})
    profile = data.get("profile")
    if not isinstance(profile, dict):
        raise RuntimeError("AcFun 未返回用户资料")
    counts = api("relation/getCounts", {"toUserId": uid})
    return {"profile": pick(profile, ("id", "userId", "name", "signature", "contributeCountValue",
                                       "verifiedText", "verifiedTypes", "headUrl")),
            "counts": pick(counts, ("fanCount", "followingCount", "groupCount"))}


def user_feed(user_id, content_type="all", cursor="0", limit=20):
    type_map = {"all": 2, "video": 3, "article": 4}
    if content_type not in type_map:
        raise ValueError("content_type 必须是 all/video/article")
    bounded(limit, "limit", 1, 50)
    return feed_result(api("feed/profile", {"userId": content_id(user_id), "type": type_map[content_type],
                       "pcursor": cursor_checked(cursor), "count": limit}))


def danmaku(source_id, part=1, cursor="1", limit=100):
    bounded(part, "part", 1, 1000)
    bounded(limit, "limit", 1, 200)
    parts = detail(source_id, "video")["parts"]
    if part > len(parts):
        raise ValueError("part 超出视频分P数量")
    video_id = content_id(parts[part - 1].get("id"))
    data = api("new-danmaku/list", {"resourceId": video_id, "resourceType": 9,
                                  "pcursor": cursor_checked(cursor), "count": limit})
    result = feed_result({**data, "feedList": rows(data, "danmakus")})
    result["items"] = [pick(row, ("danmakuId", "id", "body", "position", "mode", "color", "size", "createTime"))
                       for row in data["danmakus"]]
    result["video_id"] = video_id
    return result


def favorite_lists():
    data = api("favorite/folder/list", {}, method="POST", authenticated=True)
    return {"items": [pick(row, ("folderId", "name", "resourceCount", "type", "status"))
                      for row in rows(data, "dataList")]}


def favorite_folder_info(folder_id):
    data = api("favorite/folder/info", {"folderId": content_id(folder_id)}, method="POST", authenticated=True)
    info = data.get("data")
    if not isinstance(info, dict):
        raise RuntimeError("AcFun 未返回收藏夹详情")
    return pick(info, ("folderId", "name", "resourceCount", "type", "status", "description"))


def favorite_content(content_type="video", folder_id=None, page=1, limit=20):
    paths = {"video": "favorite/resource/dougaList", "article": "favorite/articleList",
             "bangumi": "favorite/bangumiList", "album": "favorite/albumList"}
    if content_type not in paths:
        raise ValueError("content_type 必须是 video/article/bangumi/album")
    bounded(page, "page", 1, 1000)
    bounded(limit, "limit", 1, 30)
    params = {"page": page, "perpage": limit}
    if content_type == "video":
        if folder_id is None:
            raise ValueError("视频收藏需提供 folder_id，可用 acfun_favorite_lists 查询")
        params["folderId"] = content_id(folder_id)
    data = api(paths[content_type], params, method="GET" if content_type == "bangumi" else "POST", authenticated=True)
    total = data.get("total")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise RuntimeError("AcFun 收藏列表 total 异常")
    return {"items": [resource_summary(item) for item in rows(data, "favoriteList")],
            "page": page, "total": total, "has_more": page * limit < total}


def follow_feed(cursor="0", limit=20):
    bounded(limit, "limit", 1, 50)
    return feed_result(api("feed/followFeedV2", {"pcursor": cursor_checked(cursor), "count": limit,
                       "resourceTypes": 0}, authenticated=True))


def feed_square(cursor="", limit=20):
    bounded(limit, "limit", 1, 50)
    return feed_result(api("feed/feedSquareV3", {"pcursor": cursor_checked(cursor), "count": limit}, authenticated=True))


def browse_history(page=1, limit=20):
    bounded(page, "page", 1, 1000)
    bounded(limit, "limit", 1, 50)
    data = api("browse/history/list", {"pageNo": page, "pageSize": limit, "resourceTypes": [1, 2]},
               method="POST", authenticated=True)
    return {"items": [resource_summary(item) for item in rows(data, "histories")],
            "page": page, "total": data.get("totalCount")}
