"""Offline, read-only checks for the ROS_MES documentation rules (Python 3.10+)."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from io import BytesIO
import os
from pathlib import Path
import posixpath
import re
import stat
import subprocess
import sys
from urllib.parse import unquote

LOG1, LOG2 = (f"{line}/docs/ROS_MES_前后端改动记录.md" for line in ("mes_web", "mes_web_ros2"))
PORT = "mes_web_ros2/docs/ROS2_移植清单.md"
MARKER = "[需移植ROS2]"
COLUMNS = {
    "待移植": ("状态", "日期", "功能", "ROS1位置", "移植要点"),
    "已完成": ("日期", "功能", "ROS1提交", "说明"),
}


def git(*args, data=b""):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    result = subprocess.run(["git", "-c", "core.fsmonitor=false", *args],
                            input=data, capture_output=True, env=env)
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()[:300]
        raise RuntimeError(f"git {args[0]} 失败，检查仓库、提交和完整历史。{detail}")
    return result.stdout


def commit(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def paths(raw):
    return [p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p]


def entries(rev):
    """Map exact Git paths to (mode, object id); no path from a link is ever opened."""
    listing = git("ls-tree", "-rz", rev) if rev else git("ls-files", "--stage", "-z")
    files = {}
    for item in paths(listing):
        info, name = item.split("\t", 1)
        mode, kind, oid = info.split()
        if not rev:
            oid, stage = kind, oid
            if stage != "0":
                raise RuntimeError("索引存在冲突，请先解决再检查")
        files[name] = mode, oid
    return files


def worktree(index, base, files):
    # Diff from HEAD includes staged and unstaged changes. Recreate deleted paths
    # from --others too, including a staged delete followed by a new local file.
    modified = set(paths(git("diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                             "--name-only", "-z", base, "--")))
    others = set(paths(git("ls-files", "--others", "--exclude-standard", "-z")))
    for name in modified | others:
        if name not in index and name not in others:
            files.pop(name, None)
            continue
        try:
            mode = Path(name).lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            if name in others:
                raise RuntimeError(f"{name} 在检查期间消失，请重试")
            files.pop(name, None)
            continue
        if stat.S_ISLNK(mode):
            files[name] = "120000", None
        elif stat.S_ISREG(mode):
            files[name] = "100644", None
        elif name in index and index[name][0] == "160000":
            files[name] = index[name]
        else:
            files.pop(name, None)
    return files


def blobs(oids):
    """Read by object ID in one process even for large histories and odd filenames."""
    if not oids:
        return {}
    batch = git("cat-file", "--batch", data="".join(oid + "\n" for oid in oids).encode())
    stream, result = BytesIO(batch), {}
    for oid in oids:
        header = stream.readline().decode().split()
        if len(header) != 3 or header[:2] != [oid, "blob"]:
            raise RuntimeError(f"无法读取文档对象 {oid}，请检查本地历史是否完整")
        result[oid] = stream.read(int(header[2]))
        if stream.read(1) != b"\n":
            raise RuntimeError("文档对象不完整，请检查本地历史")
    return result


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str
    error: bool = False


class Snapshot:
    def __init__(self, files):
        self.files = files
        self.targets = {"", "."}
        self.opaque = set()
        self.docs = {}
        self.notes = []
        wanted = {}
        for name, (mode, oid) in files.items():
            self.targets.add(name)
            parent = posixpath.dirname(name)
            while parent and parent not in self.targets:
                self.targets.add(parent)
                parent = posixpath.dirname(parent)
            if not mode.startswith("100"):
                self.opaque.add(name)
            elif name.lower().endswith((".md", ".markdown")):
                wanted[name] = oid

        objects = blobs(sorted({oid for oid in wanted.values() if oid}))
        # An ancestor of the checkout (e.g. Windows TEMP) may itself be a
        # junction. Resolve that prefix once, never a redirect *inside* it.
        root = Path.cwd().resolve(strict=True) if None in wanted.values() else None
        for name, oid in wanted.items():
            if oid is None:
                path = root / name
                if not path.is_relative_to(root) or path.resolve(strict=True) != path:
                    raise RuntimeError(f"{name} 路径包含仓内重定向，未读取，请核对实际位置")
                raw = path.read_bytes()
            else:
                raw = objects[oid]
            try:
                self.docs[name] = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                self.notes.append(Finding(name, 1, "无法解析 UTF-8，请人工核对编码和引用"))


def snapshots(args):
    commits = {}
    if args.base:
        target, head = commit(args.base), commit(args.head)
        ancestors = git("merge-base", "--all", target, head).decode().split()
        if len(ancestors) != 1:
            raise RuntimeError("无法唯一确定共同祖先，请核对目标和来源历史")
        base = ancestors[0]
        result = entries(head)
        commits = source_commits(target, head)
        print(f"目标 {target}  来源 {head}  共同祖先 {base}")
    else:
        base = commit("HEAD")
        result = entries(None)
        print(f"HEAD {base}  对比{'暂存区' if args.staged else '工作区（含未跟踪）'}")
    old = entries(base)
    if args.worktree:
        result = worktree(result, base, old.copy())
    changed = {p for p in old.keys() | result.keys() if old.get(p) != result.get(p)}
    return Snapshot(old), Snapshot(result), changed, commits


def source_commits(target, head):
    # A path-limited log with --no-renames also sees moves OUT of mes_web/.
    data = git("log", "--full-history", "--no-renames", "--no-merges", "-z",
               "--format=%H%x00%B", f"{target}..{head}", "--", "mes_web/", ":(exclude)" + LOG1)
    parts = data.decode("utf-8", "replace").split("\0")
    return dict(zip(parts[::2], parts[1::2]))


def registration(before, after, changed):
    for root, log, required in (("mes_web/", LOG1, (LOG1, PORT)), ("mes_web_ros2/", LOG2, (LOG2,))):
        scope = sorted(p for p in changed if p.startswith(root) and p not in (log, PORT))
        if not scope:
            continue
        for path in required:
            if path not in changed:
                yield Finding(path, 1, f"{scope[0]} 等有变更，请在本次整体差异中补齐登记", True)
        code = [p for p in scope if not p.lower().endswith((".md", ".markdown"))]
        if code:
            yield Finding(code[0], 1, "请对照本线接口、对接状态和设计稿，核对验收证据与未测项")

    for path in sorted(changed & {PORT, LOG1, LOG2}):
        if path in before.files and path not in after.files:
            yield Finding(path, 1, "登记文件已删除，请恢复并核对历史记录", True)
        elif path in after.opaque:
            yield Finding(path, 1, "登记目标不是普通文件，请手工确认文件内容和位置")
        elif path in after.docs:
            def normalize(text):
                return re.sub(r"\s+|\d{4}-\d\d-\d\d", "", text)
            if normalize(before.docs.get(path, "")) == normalize(after.docs[path]):
                yield Finding(path, 1, "仅日期、空白或文件属性变化，请确认登记与本次任务匹配")

    for path in sorted(changed & after.docs.keys()):
        if "设计" in posixpath.basename(path) and "/archive/" not in path:
            for line, text in enumerate(after.docs[path].splitlines(), 1):
                if re.search("待实施|未实施|部分(完成|落地)", text):
                    yield Finding(path, line, "设计状态需对照实现和剩余验收项，未核实前保留原位")
                    break


def prose(text):
    """Strip fenced examples, including block quotes. Keep original line numbers."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", line)
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{%d,}" % len(fence), line.strip()):
                fence = None
        elif match := re.match(r"^ {0,3}(`{3,}|~{3,})", line):
            fence = match[1]
        elif not line.startswith(("    ", "\t")):
            yield number, line.strip()


INLINE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")


def cells(line):
    # Escaped pipes and pipes inside code spans do not change column numbers.
    line = INLINE.sub(lambda m: m[0].replace("|", "\0"), line).replace(r"\|", "\0")
    return [c.strip().replace("\0", "|") for c in line.removeprefix("|").removesuffix("|").split("|")]


def tables(text):
    """Parse only the two port tables, not legends, fenced examples or later audits."""
    sections = {}
    section = None
    for number, line in prose(text):
        if re.match(r"^#{1,6}\s", line):
            match = re.match(r"^##\s+(?:[一二12][、.．]\s*)?(待移植|已完成)", line)
            section = match[1] if match else None
            if section:
                sections[section] = (number, [])
        elif section:
            rows = sections[section][1]
            if "|" in line:
                rows.append((number, cells(line)))
            elif rows:
                section = None
    return sections


def port_data(text):
    issues, sources, rows = [], set(), []
    sections = tables(text)
    for section, required in COLUMNS.items():
        line, table = sections.get(section, (1, []))
        headers = [re.sub(r"[\s*`]", "", cell) for cell in table[0][1]] if table else []
        if sorted(headers) != sorted(required):
            issues.append((section, Finding(PORT, table[0][0] if table else line,
                           f"请恢复「{section}」分区及必要表头 {' | '.join(required)}", True)))
            continue
        if (len(table) < 2 or len(table[1][1]) != len(headers)
                or not all(re.fullmatch(":?-+:?", c) for c in table[1][1])):
            issues.append((section + "分隔", Finding(PORT, table[0][0] + 1,
                           f"「{section}」分隔行损坏，请按表头逐列补齐 ---", True)))
        for number, values in table[2:]:
            if len(values) != len(headers):
                issues.append(((section, "列数", tuple(values)), Finding(PORT, number,
                               f"「{section}」需要 {len(headers)} 列，实际 {len(values)} 列，请检查竖线", True)))
                continue
            row = dict(zip(headers, values))
            key = (section, row["功能"])
            if section == "待移植":
                status = row["状态"].strip("*` ")
                if status.startswith("✅"):
                    issues.append((key, Finding(PORT, number, "待移植状态列为 ✅，请移至已完成区并保留来源", True)))
                elif not status.startswith(("⬜", "🔄", "🟨", "⚠")):
                    issues.append((key, Finding(PORT, number, "状态不明确，请按图例核对分区")))
                source = row["ROS1位置"] + " " + row["移植要点"]
            else:
                source = row["ROS1提交"]
            ids = re.findall(r"(?<![\w.-])([0-9a-f]{7,40})(?![\w.-])", source.lower(), re.ASCII)
            sources.update(ids)
            if not ids and "工作区未提交" not in source and re.match(
                    r"(?:ROS2|.*ROS2 专用)", row["功能"].strip("* ")):
                continue
            rows.append((number, tuple(values), source, ids))
    return issues, sources, rows


def check_port(before, after, changed, commits):
    if PORT not in changed and not commits:
        return
    old, _, previous = port_data(before.docs.get(PORT, ""))
    current, sources, rows = port_data(after.docs.get(PORT, ""))
    if PORT in changed and PORT in after.docs:
        existing = Counter(key for key, _ in old) if PORT in before.files else Counter()
        for key, finding in current:
            if existing[key]:
                existing[key] -= 1
            else:
                yield finding
        old_rows = Counter(values for _, values, _, _ in previous)
        for line, values, source, ids in rows:
            if old_rows[values]:
                old_rows[values] -= 1
            elif "工作区未提交" in source:
                yield Finding(PORT, line, "来源号待补，请在 ROS1 提交后用独立提交补号")
            elif not ids and not re.search(r"ROS2\s*专项|mes_web_ros2/|无来源", source):
                yield Finding(PORT, line, "来源列未识别到提交号，请区分 ROS1 来源与 ROS2 专项")
    for sha, message in commits.items():
        title = message.partition("\n")[0]
        if not (title.rstrip().endswith(MARKER) or message.rstrip().endswith(MARKER)):
            yield Finding("mes_web/", 1, f"{sha[:12]} 首行标题和提交说明末尾缺少 {MARKER}，请复核来源范围")
        if not any(sha.startswith(source) for source in sources):
            yield Finding(PORT, 1, f"来源列未匹配 {sha[:12]}，请核对来源号、变基或压缩记录")


LINK = re.compile(r"(?<!\\)\[[^\]\n]*\]\(\s*")
DEFINITION = re.compile(r"^\[[^\]]+\]:\s*(.*)")
HTML = re.compile(r"""<(?:a|img)\s+[^>]*?\b(?:href|src)\s*=\s*(["'])(.*?)\1""", re.I)


def destinations(line):
    line = INLINE.sub("code", line)
    if match := DEFINITION.match(line):
        yield match[1]
    for match in HTML.finditer(line):
        yield match[2]
    for match in LINK.finditer(line):
        start = match.end()
        depth = 1
        escaped = False
        angle = line.startswith("<", start)
        for end in range(start, len(line)):
            char = line[end]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif angle:
                angle = char != ">"
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    yield line[start:end].strip()
                    break
        else:
            yield None


def headings(lines):
    slugs = set()
    for _, line in lines:
        if match := re.match(r"^#{1,6}\s+(.+?)\s*#*$", line):
            text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", match[1].lower())
            slug = "".join(c for c in text if c in "-_ " or c.isalnum()).replace(" ", "-")
            i, unique = 0, slug
            while unique in slugs:
                i += 1
                unique = f"{slug}-{i}"
            slugs.add(unique)
    return slugs


def link_issue(path, number, raw, snapshot, anchors, previous_targets):
    if raw is None:
        return Finding(path, number, "链接未闭合或跨行，请人工核对")
    url = re.sub(r"""\s+(?:"[^"]*"|'[^']*')$""", "", raw).strip()
    quoted = url.startswith("<") and url.endswith(">")
    if quoted:
        url = url[1:-1]
    if not url:
        return None
    dest, _, fragment = url.partition("#")
    dest = unquote(dest.split("?", 1)[0])
    dest = re.sub(r"\\([()\[\]# ])", r"\1", dest)
    base = "" if dest.startswith("/") else posixpath.dirname(path)
    target = posixpath.normpath(posixpath.join(base, dest.lstrip("/"))) if dest else path
    if target == ".." or target.startswith("../") or "\\" in target or "\0" in target:
        return Finding(path, number, f"越界或非常规路径 {url}，请核对仓库相对路径")
    if target not in snapshot.targets:
        if (any(target.startswith(p + "/") for p in snapshot.opaque)
                or re.search(r"[\[\]{}<>]|\ufffd|%(?![0-9a-fA-F]{2})", url)
                or (not quoted and re.search(r"\s", url) and target not in previous_targets)):
            return Finding(path, number, f"无法确认目标 {url}，请核对写法与实际位置")
        return Finding(path, number, f"目标不存在 {target}，请更新引用或补回目标", True)
    if fragment and target in anchors and unquote(fragment).lower() not in anchors[target]:
        return Finding(path, number, f"未匹配锚点 #{fragment}，请核对标题和渲染结果")
    return None


def references(snapshot, previous_targets=frozenset()):
    lines = {path: list(prose(text)) for path, text in snapshot.docs.items()}
    anchors = {path: headings(content) for path, content in lines.items()}
    issues, count = defaultdict(list), 0
    for path, content in lines.items():
        for number, line in content:
            for raw in destinations(line):
                if raw and re.match(r"^<?(?:[a-zA-Z][\w+.-]*:|//)", raw):
                    continue
                count += 1
                issue = link_issue(path, number, raw, snapshot, anchors, previous_targets)
                if issue:
                    issues[path].append(((raw, issue.error), issue))
    return issues, count


def check_links(before, after):
    # Scan *all* source documents, including untouched indexes on target deletion.
    old, _ = references(before)
    new, count = references(after, before.targets)
    print(f"Markdown {len(after.docs)}  仓内引用候选 {count}")
    removed = before.docs.keys() - after.docs.keys()
    # Pair moves only when the documents themselves match. An unrelated deleted
    # document must never mask the same broken URL in a new document.
    candidates = {p for p in removed if old[p]}
    for path, issues in new.items():
        prior = path
        if path not in before.docs and candidates:
            matches = [(SequenceMatcher(None, before.docs[p].splitlines(),
                                        after.docs[path].splitlines()).ratio(), p)
                       for p in candidates]
            score, name = max(matches)
            if score >= 0.6:
                prior = name
                candidates.remove(name)
        existing = Counter(key for key, _ in old[prior])
        for key, issue in issues:
            if existing[key]:
                existing[key] -= 1
            else:
                yield issue


def safe(text):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def main():
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            super().error(f"未完成检查，{message}")

    parser = Parser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--worktree", action="store_true", help="HEAD 对比工作区")
    modes.add_argument("--staged", action="store_true", help="HEAD 对比暂存区，仅提醒")
    modes.add_argument("--base", help="PR 目标提交，与 --head 同时使用")
    parser.add_argument("--head", help="PR 来源提交")
    args = parser.parse_args()
    if (args.base is None) != (args.head is None) or args.base == "" or args.head == "":
        parser.error("需要同时指定有效的 --base 和 --head")
    if git("rev-parse", "--show-prefix").strip():
        raise RuntimeError("请在仓库根目录执行检查")
    before, after, changed, commits = snapshots(args)
    for note in after.notes:
        if note.path in changed:
            raise RuntimeError(f"{note.path} {note.message}")
    findings = [Finding(path, 1, "符号链接或子模块未读取，请人工核对")
                for path in changed & after.opaque if path.lower().endswith((".md", ".markdown"))]
    findings.extend(registration(before, after, changed))
    findings.extend(check_port(before, after, changed, commits))
    findings.extend(check_links(before, after))
    errors = 0
    for item in sorted(findings, key=lambda f: (not f.error, f.path, f.line)):
        error = item.error and not args.staged
        errors += error
        label = "错误" if error else "提醒"
        print(safe(f"[{label}] {item.path}:{item.line} {item.message}"))
    result = "发现错误" if errors else "通过"
    print(f"{result} | 变更路径 {len(changed)} | 错误 {errors} | 提醒 {len(findings) - errors}")
    return int(bool(errors))


if __name__ == "__main__":
    for channel in (sys.stdout, sys.stderr):
        channel.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        sys.exit(main())
    except Exception as exc:
        print(safe(f"未完成检查 | {type(exc).__name__} {exc}"))
        sys.exit(2)
