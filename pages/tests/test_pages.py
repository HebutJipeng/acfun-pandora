"""Tests for the GitHub Pages auto-discovery builder and configuration integrity."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PAGES_DIR = Path(__file__).resolve().parents[1]
if str(PAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PAGES_DIR))

import build  # noqa: E402


class BuildPagesTests(unittest.TestCase):
    def test_discovers_all_current_mcp_tools_and_skills(self):
        catalog = build.collect_catalog()
        stats = catalog["stats"]

        self.assertEqual(stats["total_mcp_tools"], 28)
        self.assertEqual(stats["default_mcp_tools"], 25)
        self.assertEqual(stats["write_mcp_tools"], 3)
        self.assertGreaterEqual(stats["total_skills"], 2)

        tool_names = {tool["name"] for tool in catalog["mcp_tools"]}
        self.assertIn("acfun_danmaku", tool_names)
        self.assertIn("acfun_publish_article", tool_names)
        self.assertIn("acfun_upload_video", tool_names)

        write_gated = {tool["name"] for tool in catalog["mcp_tools"] if tool["write_gated"]}
        self.assertEqual(
            write_gated,
            {"acfun_register_assets", "acfun_publish_article", "acfun_upload_video"},
        )

        skill_names = {skill["name"] for skill in catalog["skills"]}
        self.assertIn("acfun-comment-lottery", skill_names)
        self.assertIn("acfun-publisher", skill_names)

    def test_config_overrides_match_real_repository_features(self):
        config = json.loads(build.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        catalog = build.collect_catalog()

        discovered_tools = {t["name"] for t in catalog["mcp_tools"]}
        configured_tools = set(config.get("mcp_tools", {}).keys())
        self.assertEqual(
            configured_tools - discovered_tools,
            set(),
            msg="pages/config.json 包含已不存在的 MCP 工具配置，请清理或更新。",
        )

        discovered_skills = {s["slug"] for s in catalog["skills"]}
        configured_skills = set(config.get("skills", {}).keys())
        self.assertEqual(
            configured_skills - discovered_skills,
            set(),
            msg="pages/config.json 包含已不存在的 Skill 配置，请清理或更新。",
        )

    def test_build_writes_complete_static_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            files = build.build_site_files()
            build.write_site(out_dir, files)

            expected = {
                ".nojekyll",
                "index.html",
                "styles.css",
                "app.js",
                "data.json",
                "assets/readme-banner.png",
            }
            self.assertEqual(set(files.keys()), expected)
            for rel in expected:
                self.assertTrue((out_dir / rel).is_file(), f"缺少构建产物：{rel}")

            html_text = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn("AcFun Pandora", html_text)
            self.assertIn('id="pandora-data"', html_text)
            self.assertIn("acfun_danmaku", html_text)

    def test_new_mcp_tool_and_skill_are_auto_discovered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "acfun-mcp").mkdir(parents=True)
            (root / "skills" / "acfun-demo-skill" / "scripts").mkdir(parents=True)
            (root / "assets").mkdir(parents=True)

            shutil.copy2(
                build.REPO_ROOT / "assets" / "readme-banner.png",
                root / "assets" / "readme-banner.png",
            )
            config_copy = root / "config.json"
            shutil.copy2(build.DEFAULT_CONFIG_PATH, config_copy)

            (root / "acfun-mcp" / "mcp_server.py").write_text(
                (
                    "READ = object()\n"
                    "@mcp.tool(annotations=READ)\n"
                    "async def acfun_brand_new_tool(target_id: str, limit: int = 5) -> dict:\n"
                    '    """演示新增工具，无需登录。"""\n'
                    "    return {}\n"
                ),
                encoding="utf-8",
            )
            (root / "skills" / "acfun-demo-skill" / "SKILL.md").write_text(
                (
                    "---\n"
                    "name: acfun-demo-skill\n"
                    "description: 自动发现的新增技能示例。\n"
                    "---\n\n"
                    "# AcFun 演示技能\n"
                ),
                encoding="utf-8",
            )
            (root / "skills" / "acfun-demo-skill" / "scripts" / "demo.py").write_text(
                "print('demo')\n", encoding="utf-8"
            )

            files = build.build_site_files(repo_root=root, config_path=config_copy)
            catalog = json.loads(files["data.json"].decode("utf-8"))
            self.assertEqual(catalog["stats"]["total_mcp_tools"], 1)
            self.assertEqual(catalog["stats"]["total_skills"], 1)
            self.assertEqual(catalog["mcp_tools"][0]["name"], "acfun_brand_new_tool")
            self.assertEqual(catalog["mcp_tools"][0]["requires_login"], False)
            self.assertEqual(catalog["mcp_tools"][0]["params"][0]["name"], "target_id")
            self.assertEqual(catalog["mcp_tools"][0]["params"][0]["required"], True)
            self.assertEqual(catalog["skills"][0]["name"], "acfun-demo-skill")
            self.assertEqual(catalog["skills"][0]["scripts"], ["demo.py"])
            self.assertIn(b"acfun_brand_new_tool", files["index.html"])
            self.assertIn(b"acfun-demo-skill", files["index.html"])


if __name__ == "__main__":
    unittest.main()
