"""Opt-in live, read-only AcFun MCP checks. Never prints credentials or content."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acfun_mcp import backend as b


def expect(value, *fields):
    if not isinstance(value, dict) or any(field not in value for field in fields):
        raise RuntimeError("返回结构缺少预期字段")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authenticated", action="store_true", help="使用已有登录态测试私有读取接口")
    parser.add_argument("--qr", action="store_true", help="生成测试二维码后丢弃，不扫码、不保存登录态")
    parser.add_argument("--output", type=Path, help="仅保存接口验证状态，不保存账号数据或内容")
    args = parser.parse_args()
    results = []

    def check(name, operation):
        try:
            operation()
            row = {"name": name, "status": "passed"}
        except Exception as error:
            # Avoid serializing response bodies or request objects in a shareable report.
            row = {"name": name, "status": "failed", "error_type": type(error).__name__}
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    check("video_search", lambda: expect(b.search("动画", limit=2), "videos"))
    check("video_detail_json", lambda: expect(b.detail("48083510", "video"), "title", "parts"))
    check("article_body_json", lambda: expect(b.detail("2285945", "article"), "title", "parts"))
    check("comments", lambda: expect(b.comments("48083510", limit=2), "comments", "truncated"))
    check("comment_replies", lambda: expect(b.comments("48083510", root_id="807097849", limit=2), "comments"))
    check("crawl", lambda: expect(b.crawl("动画", max_videos=1, comments_per_video=2), "results"))
    for period in ("DAY", "THREE_DAYS", "WEEK"):
        check("rank_" + period.lower(), lambda period=period: expect(b.rank(period=period, limit=2), "items"))
    check("hot_search", lambda: expect(b.hot_search(), "keywords"))
    check("latest_videos", lambda: expect(b.latest_videos(limit=2), "items", "next_cursor"))
    check("user_info", lambda: expect(b.user_info("1378895"), "profile", "counts"))
    for kind in ("all", "video", "article"):
        check("user_feed_" + kind, lambda kind=kind: expect(b.user_feed("1378895", kind, limit=2), "items", "next_cursor"))
    check("danmaku", lambda: expect(b.danmaku("48083510", limit=2), "items", "video_id"))

    def cursor_roundtrip():
        first = b.user_feed("1378895", "video", limit=2)
        if first["has_more"]:
            second = b.user_feed("1378895", "video", first["next_cursor"], limit=2)
            if first["items"] and second["items"] == first["items"]:
                raise RuntimeError("分页重复返回相同内容")
    check("opaque_cursor_roundtrip", cursor_roundtrip)

    if args.qr:
        def qr():
            login = b.Login()
            try:
                data = login.start()
                if not data["image"].startswith(b"\x89PNG\r\n\x1a\n"):
                    raise RuntimeError("二维码没有返回 PNG 图片")
            finally:
                login.reset()
        check("qr_generation_only", qr)

    if args.authenticated:
        check("credential", lambda: expect(b.check_credential(), "user_id"))
        check("channels", lambda: expect(b.channels(), "channels"))
        for kind in ("video", "article"):
            check("my_contributions_" + kind, lambda kind=kind: expect(b.contributions(kind), "items"))
        check("favorite_folders", lambda: expect(b.favorite_lists(), "items"))
        def video_favorites():
            folders = b.favorite_lists()["items"]
            if not folders:
                raise RuntimeError("账号没有收藏夹，无法验证夹内内容")
            fid = str(folders[0]["folderId"])
            expect(b.favorite_folder_info(fid), "folderId")
            expect(b.favorite_content(folder_id=fid, limit=2), "items", "total")
        check("favorite_folder_detail_and_videos", video_favorites)
        for kind in ("article", "bangumi", "album"):
            check("favorite_" + kind, lambda kind=kind: expect(b.favorite_content(kind, limit=2), "items", "total"))
        check("follow_feed", lambda: expect(b.follow_feed(limit=2), "items", "next_cursor"))
        check("feed_square", lambda: expect(b.feed_square(limit=2), "items", "next_cursor"))
        check("browse_history", lambda: expect(b.browse_history(limit=2), "items"))

        def moment():
            for row in b.feed_square(limit=20)["items"]:
                if row.get("moment", {}).get("momentId"):
                    expect(b.detail(str(row["moment"]["momentId"]), "moment"), "text")
                    return
                if row.get("resourceType") == 10 and row.get("resourceId"):
                    expect(b.detail(str(row["resourceId"]), "moment"), "text")
                    return
            raise RuntimeError("动态广场没有可用动态样本")
        check("moment_text", moment)
        data = b.api("clock/r", authenticated=True)
        results.append({"name": "unread_counts_probe", "status": "passed" if isinstance(data.get("unReadCount"), dict) else "unavailable",
                        "note": "仅 result=0 不足以证明未读计数可用"})

    report = {"checked_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
              "read_only": True, "authenticated": args.authenticated, "checks": results,
              "not_executed": ["扫码确认", "真实文章/视频投稿", "发送评论", "收藏修改", "私信", "动态发布"]}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": sum(row["status"] == "passed" for row in results),
                      "failed": sum(row["status"] == "failed" for row in results),
                      "unavailable": sum(row["status"] == "unavailable" for row in results)}, ensure_ascii=False))
    return int(any(row["status"] == "failed" for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
