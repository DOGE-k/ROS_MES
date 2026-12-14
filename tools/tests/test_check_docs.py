"""Exercise the CLI against disposable Git repositories, never the developer's index."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

CHECK = Path(__file__).resolve().parents[1] / "check_docs.py"
WORKFLOW = CHECK.parents[1] / ".github/workflows/docs-check.yml"
LOG1 = "mes_web/docs/ROS_MES_前后端改动记录.md"
LOG2 = "mes_web_ros2/docs/ROS_MES_前后端改动记录.md"
PORT = "mes_web_ros2/docs/ROS2_移植清单.md"
MARKER = "[需移植ROS2]"
TABLE = """## 一、待移植（⬜ / 🔄）
| 状态 | 日期 | 功能 | ROS1 位置 | 移植要点 |
|---|---|---|---|---|
{todo}
## 二、已完成（✅ / ➖）
| 日期 | 功能 | ROS1 提交 | 说明 |
|---|---|---|---|
{done}
## 三、已有差异
| 状态 | 说明 |
|---|---|
| ✅ | 旧事项 |
"""


def table(todo="", done=""):
    return TABLE.format(todo=todo, done=done)


@contextmanager
def directory_alias(link, target):
    """Make a disposable alias, then unlink just the alias, never its target."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target.resolve(strict=True)), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        yield link
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


class Repository(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="docs check ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONUTF8="1")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Test")
        self.put(LOG1, "2026-12-01")
        self.put(LOG2, "2026-12-01")
        self.put(PORT, table())
        self.put("docs/旧 文.md", "# 页\n[旧问题](旧断链.md)\n")
        self.put("索引.md", "[旧](<docs/旧 文.md>)\n")
        self.base = self.save("初始")

    def put(self, name, text="content"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env,
                                       stderr=subprocess.PIPE).decode("utf-8").strip()

    def save(self, message="docs"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def check(self, *args, rc=0, cwd=None):
        result = subprocess.run([sys.executable, "-I", "-B", str(CHECK), *(args or ["--worktree"])],
                                cwd=cwd or self.root, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = result.stdout.decode("utf-8")
        self.assertEqual(rc, result.returncode, text)
        return text

    def pr(self, head="HEAD", rc=0):
        return self.check("--head", head, "--base", self.base, rc=rc)

    def test_shared_and_ros_teams(self):
        for path in ("AGENTS.md", "docs/共享.md", "deploy/guide", "robot_control_backend/node.py",
                     "ros2_robot_control_backend/node.py", "sqlite_create_ros2.py", "mes_web_extra/file"):
            self.put(path)
        self.assertIn("错误 0 | 提醒 0", self.check())

    def test_mixed_with_shared_navigation(self):
        for path in ("docs/共享.md", "mes_web/front.vue", "mes_web_ros2/back.py"):
            self.put(path)
        output = self.check(rc=1)
        for path in (LOG1, LOG2, PORT):
            self.assertIn(path, output)
        self.put(LOG1)
        self.put(PORT, table("| ⬜ | 1 | 变更 | 工作区未提交 | 待办 |"))
        self.assertIn(LOG2, self.check(rc=1))
        self.put(LOG2)
        self.assertIn("来源号待补", self.check())

    def test_ros1_config_and_tests_require_list(self):
        for path in ["mes_web/.config", "mes_web/test_a.py"]:
            with self.subTest(path=path):
                item = self.put(path)
                self.put(LOG1)
                self.assertIn(PORT, self.check(rc=1))
                item.unlink()

    def test_ros2_only_partial_and_hardware_pending(self):
        self.put("mes_web_ros2/backend.py")
        self.put(LOG2, "完成后端，真机待验")
        self.put(PORT, table(
            "| 🔄 | 1 | 后端已完成 ✅ | 123abcd | 前端待移植 |\n"
            "| 🟨 | 1 | 待验 | abc1234 | 真机 |\n"
            "| ⚠️ | 1 | 待确认 | ROS2 专项 | 外部依赖 |",
            "| 2 | ✅ 后端 | 123abcd | 真机待验 |"))
        self.assertNotIn("来源列", self.check())

    def test_record_and_list_edits_do_not_recurse(self):
        self.put(LOG1)
        self.save()
        self.put(PORT, table(done="| 2 | ➖ 文档 | abcdef1 | 无功能变化 |"))
        self.save()
        self.put(LOG2)
        self.save()
        self.assertIn("错误 0 | 提醒 0", self.pr())

    def test_split_commit_and_both_source_columns(self):
        self.put("mes_web/test.py")
        a = self.save("tests " + MARKER)
        self.put("mes_web/文档.md")
        b = self.save("docs " + MARKER)
        self.put(LOG1)
        self.put(PORT, table(f"| ⬜ | 1 | 事项1 | `{a[:7]}` | 待办 |\n"
                             f"| 🔄 | 1 | 事项2 | 文件 | 来源 `{b}` |"))
        self.save()
        output = self.pr()
        self.assertNotIn("来源", output.split("共同祖先")[-1])
        self.assertNotIn("缺少", output)

    def test_wrong_source_and_marker_are_advisory(self):
        self.put("mes_web/说明.md")
        oid = self.save(MARKER + " 位置错误")
        self.put(LOG1)
        self.put(PORT, table(done=f"| 2 | ➖ 文档 | - | ROS2 实施 {oid} |"))
        self.save()
        output = self.pr()
        self.assertIn("提交说明末尾缺少", output)
        self.assertIn("来源列未匹配", output)

    def test_merge_and_target_commits_excluded(self):
        self.put("mes_web/目标.txt")
        self.base = self.save("目标分支无标记")
        self.git("switch", "-qc", "topic", "HEAD~")
        self.put("mes_web/新增.md")
        oid = self.save("docs " + MARKER)
        self.git("merge", "--no-ff", "-qm", "合并目标", "main")
        self.put(LOG1)
        self.put(PORT, table(done=f"| 1 | ➖ 说明 | {oid} | 文档 |"))
        self.save()
        self.assertIn("错误 0 | 提醒 0", self.pr())

    def test_multiline_marker_at_title_or_message_end_only(self):
        messages = [
            f"修订 {MARKER}\n\n验证说明\n\nCo-authored-by: A <a@example.invalid>",
            f"修订\n\n说明 {MARKER}",
            f"修订\n\n正文 {MARKER}\n\nCo-authored-by: A <a@example.invalid>",
            f"修订 {MARKER} 更多文字\n\n说明",
            "修订\n\n[需移植ROS2",
            "修订\n\n没有标记",
        ]
        ids = []
        for i, message in enumerate(messages):
            self.put("mes_web/文件.md", str(i))
            ids.append(self.save(message))
        self.put(LOG1)
        self.put(PORT, table(done="\n".join(f"| 1 | ➖ {i} | {oid} | 说明 |"
                                            for i, oid in enumerate(ids))))
        self.save()
        output = self.pr()
        self.assertEqual(output.count("提交说明末尾缺少"), 4, output)
        for i, sha in enumerate(ids):
            self.assertEqual(sha[:12] in output, i >= 2, output)

    def test_redirected_checkout_checks_actual_files(self):
        self.put(PORT, table("| ✅ | 1 | 已完成 | 123abcd | 旧位置 |"))
        self.put("未跟踪.md", "[缺](缺.md)")
        with tempfile.TemporaryDirectory() as outer:
            with directory_alias(Path(outer) / "仓库", self.root) as alias:
                output = self.check(rc=1, cwd=alias)
        self.assertIn("状态列为 ✅", output)
        self.assertIn("未跟踪.md:1", output)
        self.assertIn("错误 2", output)

    def test_nested_redirect_cannot_read_external_document(self):
        # A previously tracked directory becomes a redirect outside the checkout.
        folder = self.root / "docs"
        folder.rename(self.root / "原目录")
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside)
            secret = target / "旧 文.md"
            secret.write_text("[不能输出](外部内容.md)", encoding="utf-8")
            with directory_alias(folder, target):
                output = self.check(rc=2)
            self.assertTrue(secret.is_file())
        self.assertIn("未完成检查", output)
        self.assertNotIn("外部内容", output)

    def test_unreadable_markdown_does_not_pass(self):
        self.put("坏编码.md").write_bytes(b"\xff")
        self.assertIn("未完成检查", self.check(rc=2))

    def test_pr_uses_merge_base_and_is_replayable(self):
        self.put("mes_web/仅基线.py")
        self.base = self.save("target")
        self.git("switch", "-qc", "topic", "HEAD~")
        self.put("入口.md", "[缺](缺.md)\n")
        head = self.save()
        before = self.pr(head, rc=1)
        self.put("缺.md")
        self.save()
        self.put("mes_web_ros2/脏.py")
        self.git("add", "-A")
        self.put("入口.md", "")
        self.assertEqual(before, self.pr(head, rc=1))
        self.assertIn("错误 1", before)

    def test_index_isolated_nonblocking_and_read_only(self):
        self.put("mes_web/暂存.py")
        self.put("说明.md", "[坏](索引缺.md)")
        self.git("add", "-A")
        self.put("说明.md", "[坏](实际缺.md)")
        self.put("新 建.md", "[坏](未跟踪缺.md)")
        index = self.root / ".git/index"
        original = index.read_bytes()
        staged = self.check("--staged")
        self.assertIn("索引缺.md", staged)
        self.assertIn(LOG1, staged)
        self.assertNotIn("实际缺", staged)
        self.assertNotIn("未跟踪缺", staged)
        actual = self.check(rc=1)
        self.assertIn("实际缺.md", actual)
        self.assertIn("未跟踪缺.md", actual)
        self.assertNotIn("索引缺", actual)
        self.assertEqual(index.read_bytes(), original)

    def test_index_sees_its_own_targets(self):
        self.put("入口.md", "[文](目标.md)")
        target = self.put("目标.md")
        self.git("add", "-A")
        target.unlink()
        self.assertIn("提醒 0", self.check("--staged"))
        self.assertIn("目标.md", self.check(rc=1))

    def test_missing_base_and_no_common_history(self):
        for args in [("--base", "nonexistent", "--head", "HEAD"), ("--base", "HEAD"),
                     ("--head", "HEAD", "--base", "--help")]:
            self.assertIn("未完成检查", self.check(*args, rc=2))
        root = self.git("commit-tree", "HEAD^{tree}", "-m", "unrelated")
        self.assertIn("未完成检查", self.pr(root, rc=2))


    def test_status_by_column_and_escaped_pipes(self):
        text = table("| 1 | ✅ | 事项 | `a|b` | 123abcd \\| 测试 |")
        self.put(PORT, text.replace("状态 | 日期", "日期 | 状态"))
        self.assertIn("状态列为 ✅", self.check(rc=1))
        self.put(PORT, text.replace("状态 | 日期", "日期 | 状态").replace("| ✅ |", "| 🔄 |"))
        self.check()

    def test_headers_and_column_counts(self):
        for text in [table().replace("移植要点", "其他"), table().replace("二、已完成", "旧"),
                     table().replace("|---|---|", "|---|", 1),
                     table("| 🔄 | 1 | 少一列 | 1234567 |"), table(done="| 1 | 多 | 1234567 | 说明 | 多 |")]:
            with self.subTest(text=text):
                self.put(PORT, text)
                self.assertIn(PORT, self.check(rc=1))

    def test_old_issues_and_examples_are_not_new_errors(self):
        text = table("| ✅ | 1 | 旧事项 | 123abcd | 说明 |")
        self.put(PORT, text)
        self.save()
        self.put(PORT, "```md\n" + table("| ✅ | 2 | 例 | - | - |") + "```\n" + text)
        self.put("docs/旧 文.md", "新增行\n[原来就有](旧断链.md)")
        self.check()

    def test_rename_and_reverse_links(self):
        (self.root / "docs/旧 文.md").rename(self.root / "docs/新 文.md")
        result = self.check(rc=1)
        self.assertIn("索引.md:1", result)
        self.assertNotIn("旧断链", result)
        self.put("索引.md", "[已改](docs/新%20文.md#页)")
        self.check()
        self.save()
        self.pr()

    def test_doc_only_move_and_links_at_new_location(self):
        self.put("mes_web/docs/图纸.md", "[同目录](说明.md)")
        self.put("mes_web/docs/说明.md")
        self.base = self.save()
        self.git("mv", "mes_web/docs/图纸.md", "mes_web/图纸.md")
        self.assertIn("mes_web/图纸.md:1", self.check(rc=1))
        self.put("mes_web/图纸.md", "[已改](docs/说明.md)")
        oid = self.save("归档 " + MARKER)
        self.put(LOG1)
        self.put(PORT, table(done=f"| 1 | ➖ 归档 | {oid} | 纯文档 |"))
        self.save()
        self.assertIn("提醒 0", self.pr())

    def test_delete_unmodified_reverse_links_and_duplicate_issue(self):
        (self.root / "docs/旧 文.md").unlink()
        self.assertIn("索引.md:1", self.check(rc=1))
        self.put("索引.md", "[目录](docs/)")
        self.put("docs/其他.md", "[新](旧断链.md)")
        self.assertIn("docs/其他.md", self.check(rc=1))

    def test_links_images_references_anchors_and_examples(self):
        self.put("插图 (1).png")
        self.put("说明.md", """# 文字 标题
[`指引`](./索引.md "标题") [锚点](#文字-标题) ![图](<插图 (1).png>)
[引用]: docs/旧%20文.md#页
[括号](插图%20(1).png) [外链](https://example.invalid) [外链](//example.invalid)
`[示例](无.md)` 和 ``[`示例`](无.md)``
> ~~~md
> [示例](无.md)
> ~~~
```md
| [示例](无.md) | 链接 |
```
    [示例](无.md)
[新](#旧标题) [越界](%2e%2e/私人.md)
""")
        output = self.check()
        self.assertIn("锚点", output)
        self.assertIn("越界", output)
        self.assertNotIn("无.md", output)
        self.put("说明.md", '[`链接`](不存在(1).md)\n[ref]: 不存在.md\n<img src="无.png">')
        self.assertIn("错误 3", self.check(rc=1))

    def test_symlink_target_never_read(self):
        target = self.put("out.data", "[隐私](绝不读取.md)")
        try:
            (self.root / "link.md").symlink_to(target)
        except OSError:
            # Windows without developer mode can still exercise Git tree symlinks.
            oid = self.git("hash-object", "-w", str(target))
            self.git("update-index", "--add", "--cacheinfo", "120000", oid, "link.md")
        else:
            self.check()
            self.git("add", "link.md")
        self.assertNotIn("绝不读取", self.check("--staged"))

    def test_design_and_trivial_record_change(self):
        self.put(LOG2, "  2026-12-13\n")
        design = self.put("mes_web_ros2/docs/设计.md", "部分完成，待实施")
        output = self.check()
        self.assertIn("设计状态", output)
        self.assertIn("仅日期", output)
        self.assertTrue(design.is_file())

    def test_literal_spaces_and_untracked_target(self):
        self.put("文 档.md", "[真实路径](docs/旧 文.md)")
        self.put("新增.md", "[新](<未 跟踪.md>)")
        self.put("未 跟踪.md")
        self.check()
        (self.root / "docs/旧 文.md").unlink()
        self.assertIn("[错误] 文 档.md:1", self.check(rc=1))

    def test_staged_baseline_failure_is_not_success(self):
        self.git("symbolic-ref", "HEAD", "refs/heads/unborn")
        self.assertIn("未完成检查", self.check("--staged", rc=2))

    def test_missing_registration_in_pr_and_then_fix(self):
        self.put("mes_web/config.toml")
        oid = self.save("config " + MARKER)
        self.assertIn("错误 2", self.pr(rc=1))
        self.put(PORT, table(f"| ⬜ | 1 | 配置 | {oid} | 说明 |"))
        self.save()
        self.assertIn(LOG1, self.pr(rc=1))
        self.put(LOG1, "验证")
        self.save()
        self.pr()

    def test_only_changed_heading_and_legacy_bad_rows(self):
        self.put("标题.md", "# 原标题\n")
        self.put("目录.md", "[文](标题.md#原标题)")
        self.put(PORT, table("| 旧 | 错 |"))
        self.save()
        self.put("标题.md", "# 新标题\n")
        self.put(PORT, table("| 旧 | 错 |\n| 🔄 | 1 | 已完成一部分 | 123abcd | 验收 |"))
        self.assertIn("目录.md:1", self.check())

    def install_checker(self):
        shutil.copyfile(CHECK, self.put("tools/check_docs.py"))
        return self.save("trusted checker")

    def workflow(self, base, head, *, pins=None, **event):
        # Execute the actual inline runner. Only substitute the two immutable
        # bootstrap IDs with equivalent commits from this isolated repository.
        step = textwrap.dedent(WORKFLOW.read_text(encoding="utf-8").split("run: |\n", 1)[1])
        if pins:
            step = step.replace("0948dbda2baa29dee44576dfe7067d1ab8d13751", pins[0])
            step = step.replace("425a8d4d3a0bdeeafc06313ae8a7ba4b4bf760f5", pins[1])
        with tempfile.TemporaryDirectory() as runner:
            summary = Path(runner) / "summary"
            env = dict(self.env, BASE_SHA=base, HEAD_SHA=head, GITHUB_STEP_SUMMARY=str(summary),
                       RUNNER_TEMP=runner, GITHUB_REPOSITORY="DOGE-k/ROS_MES", PR_NUMBER="53",
                       HEAD_REPO="DOGE-k/ROS_MES", HEAD_BRANCH="docs/ai-maintenance-v1-1")
            env.update(event)
            result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", step],
                                    env=env, cwd=self.root, capture_output=True)
            self.assertTrue(summary.exists(), result.stderr)
            return result, summary.read_text(encoding="utf-8")

    def test_old_branch_without_checker_uses_target(self):
        base = self.install_checker()
        self.git("switch", "-qc", "old", self.base)
        self.put("旧分支.md", "[坏](缺.md)")
        head = self.save()
        self.assertFalse((self.root / "tools/check_docs.py").exists())
        result, report = self.workflow(base, head, HEAD_REPO="other/fork")
        self.assertEqual(result.returncode, 0, report)
        self.assertIn(f"检查器来源 {base}", report)
        self.assertIn("旧分支.md:1", report)
        self.assertIn("错误 1", report)

    def test_changed_head_checker_cannot_override_base_or_inject(self):
        base = self.install_checker()
        self.put("tools/check_docs.py", "raise SystemExit('head script executed')")
        self.put("html.py", "raise SystemExit('checkout module imported')")
        self.put("报告.md", "[恶意](abc</pre><script>)\n[缺](缺.md)\n[命令](::warning::bad)")
        head = self.save()
        result, report = self.workflow(base, head)
        self.assertEqual(result.returncode, 0, report)
        self.assertIn(f"检查器来源 {base}", report)
        self.assertIn(b"::warning::", result.stdout)
        self.assertNotIn(b"::warning::bad", result.stdout)
        self.assertIn("发现错误", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("<script>", report)
        self.assertEqual(report.count("</pre>"), 1)
        result, report = self.workflow(base, base)
        self.assertEqual(result.returncode, 0, report)
        self.assertIn("文档检查 · 通过", report)

    def test_bootstrap_is_pinned_and_restricted(self):
        initial = self.install_checker()
        self.put("tools/check_docs.py", "raise SystemExit('must not run head')")
        self.put("遗漏.md", "[缺](缺.md)")
        head = self.save()
        pins = self.base, initial
        result, report = self.workflow(self.base, head, pins=pins)
        self.assertEqual(result.returncode, 0, report)
        self.assertIn(f"检查器来源 {initial}", report)
        self.assertIn("遗漏.md:1", report)
        for override in ({"HEAD_REPO": "other/fork"}, {"PR_NUMBER": "54"},
                         {"HEAD_BRANCH": "unrelated"}, {"GITHUB_REPOSITORY": "other/repo"},
                         {"pins": (head, initial)}, {"pins": (self.base, "e" * 40)}):
            with self.subTest(override=override):
                result, report = self.workflow(self.base, head, **({"pins": pins} | override))
                self.assertNotEqual(result.returncode, 0, report)
                self.assertIn("未完成检查", report)
                self.assertNotIn("must not run head", report)

    def test_bad_history_or_failed_trusted_checker_never_falls_back(self):
        self.put("tools/check_docs.py", "raise ValueError('fixture crash')")
        base = self.save()
        head = self.install_checker()
        for target, source in ((base, head), ("f" * 40, head), (base, "e" * 40), ("--help", head)):
            with self.subTest(target=target, source=source):
                result, report = self.workflow(target, source, pins=(base, head))
                self.assertNotEqual(result.returncode, 0, report)
                self.assertIn("未完成检查", report)
                if (target, source) == (base, head):
                    self.assertIn("fixture crash", report)
                    self.assertIn(f"检查器来源 {base}", report)

    def test_nonregular_target_path_cannot_trigger_bootstrap(self):
        # A Git symlink is a blob too. Its bytes must never run as Python.
        regular = self.install_checker()
        oid = self.git("rev-parse", regular + ":tools/check_docs.py")
        self.git("update-index", "--cacheinfo", "120000", oid, "tools/check_docs.py")
        self.git("commit", "-qm", "symlink")
        base = self.git("rev-parse", "HEAD")
        # Git for Windows can retain the link mode when core.symlinks is false.
        self.git("update-index", "--cacheinfo", "100644", oid, "tools/check_docs.py")
        self.git("commit", "-qm", "restore")
        head = self.git("rev-parse", "HEAD")
        result, report = self.workflow(base, head, pins=(base, regular))
        self.assertNotEqual(result.returncode, 0, report)
        self.assertIn("未完成检查", report)


if __name__ == "__main__":
    unittest.main()
