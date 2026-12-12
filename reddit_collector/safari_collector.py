from __future__ import annotations

import platform
import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag, TemplateString

from .collector import anonymize_author
from .domain import CollectedComment, CollectedThread, CollectionSpec, CollectionStopped, ThreadResult


ORIGIN = "https://www.reddit.com"
TAB_MARKER = "#roadsignal"
START_URL = f"{ORIGIN}/{TAB_MARKER}"
AUTOMOTIVE_COMMUNITIES = ("cars", "whatcarshouldIbuy", "electricvehicles")
_POST_PATH = re.compile(r"^/r/([A-Za-z0-9_]+)/comments/([a-z0-9]+)(?:/[^/]+)?/?$", re.I)
_COMMENT_ID = re.compile(r"^t1_([a-z0-9]+)$", re.I)
_COMMUNITY = re.compile(r"^[A-Za-z0-9_]{2,21}$")
_TAB_LOCK = threading.Lock()

_SAFARI_SCRIPT = """
on run argv
    set commandName to item 1 of argv
    if application id "com.apple.Safari" is not running then error "ROAD_SIGNAL_SAFARI_CLOSED"
    set tabCount to 0
    tell application id "com.apple.Safari"
        repeat with browserWindow in windows
            repeat with candidate in tabs of browserWindow
                set address to URL of candidate
                if address is not missing value then
                    if address starts with "https://www.reddit.com/" and address ends with "#roadsignal" then
                        set selectedTab to contents of candidate
                        set tabCount to tabCount + 1
                    end if
                end if
            end repeat
        end repeat
        if tabCount is greater than 1 then error "ROAD_SIGNAL_DUPLICATE_TABS"
        if commandName is "navigate" then
            set destination to item 2 of argv
            if tabCount is 0 then
                if (count of windows) is 0 then error "ROAD_SIGNAL_NO_WINDOW"
                tell first window to make new tab at end of tabs with properties {URL:destination}
            else
                set URL of selectedTab to destination
            end if
            return ""
        end if
        if tabCount is 0 then error "ROAD_SIGNAL_MARKER_LOST"
        set pageSource to source of selectedTab
        if pageSource is missing value then set pageSource to ""
        return (URL of selectedTab) & linefeed & pageSource
    end tell
end run
"""


@dataclass(frozen=True)
class SafariPost:
    id: str
    community: str
    url: str


def safari_available() -> bool:
    return platform.system() == "Darwin" and Path("/usr/bin/osascript").is_file()


def _run_safari(command: str, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["/usr/bin/osascript", "-e", _SAFARI_SCRIPT, command, *args],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CollectionStopped("Safari 未及时响应。请检查是否有 macOS 自动化授权弹窗。") from exc
    if proc.returncode:
        if "ROAD_SIGNAL_SAFARI_CLOSED" in proc.stderr or "ROAD_SIGNAL_NO_WINDOW" in proc.stderr:
            raise CollectionStopped("请打开 Safari 窗口并登录 Reddit，再开始采集。")
        if "ROAD_SIGNAL_DUPLICATE_TABS" in proc.stderr:
            raise CollectionStopped("Safari 中有多个 RoadSignal 专用 Reddit 标签页，请只保留一个。")
        if "ROAD_SIGNAL_MARKER_LOST" in proc.stderr:
            raise CollectionStopped("Safari 专用标签页已关闭、被改动或发生跳转。请检查该页面后再开始采集。")
        if "-1743" in proc.stderr or "Not authorized" in proc.stderr:
            raise CollectionStopped("macOS 尚未允许控制 Safari。请在系统设置的「隐私与安全性 → 自动化」里检查启动 RoadSignal 的应用。")
        raise CollectionStopped("无法读取 Safari 专用标签页。请检查 Safari 页面和 macOS 自动化权限。")
    return proc.stdout


def _post(value: str) -> SafariPost | None:
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.netloc and (url.scheme not in {"", "https"} or url.netloc.lower() not in {"www.reddit.com", "reddit.com"}):
        return None
    match = _POST_PATH.fullmatch(url.path)
    if not match:
        return None
    community, post_id = match.groups()
    return SafariPost(post_id.lower(), community, ORIGIN + url.path.rstrip("/") + "/")


def _search_posts(page: BeautifulSoup) -> list[SafariPost]:
    main = page.select_one("main, [role='main'], #main-content")
    region = main or page
    anchors = region.find_all("a", href=re.compile(r"/comments/"))
    results: dict[str, SafariPost] = {}
    for anchor in anchors:
        if anchor.find_parent(["nav", "aside", "footer"]):
            continue
        if post := _post(str(anchor.get("href", ""))):
            results.setdefault(post.id, post)
    return list(results.values())


def _search_is_empty(page: BeautifulSoup) -> bool:
    for node in page.find_all(lambda item: item.name in {"h1", "h2", "h3"} or item.get("role") == "status"):
        text = _text(node).casefold().replace("’", "'")
        if any(phrase in text for phrase in (
            "couldn't find any results", "no results found", "没有找到任何结果", "找不到任何结果",
        )):
            return True
    return False


def _attribute(node: Tag, *names: str) -> str:
    for name in names:
        if value := node.get(name):
            return str(value)
    return ""


def _integer(value: str) -> int | None:
    value = value.strip().replace(",", "").replace("−", "-")
    return int(value) if re.fullmatch(r"-?\d+", value) else None


def _timestamp(node: Tag) -> float | None:
    value = _attribute(node, "created-timestamp", "created-utc", "created")
    if not value:
        time_tag = node.select_one("time[datetime]")
        value = _attribute(time_tag, "datetime") if time_tag else ""
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{10}(?:\.\d+)?", value):
            return float(value)
        if re.fullmatch(r"\d{13}", value):
            return float(value) / 1000
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.timestamp() if date.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _text(node: Tag) -> str:
    return node.get_text(" ", strip=True, types=(NavigableString, TemplateString))


def _owned_text(node: Tag, *, slot: str, suffix: str) -> str:
    candidates = node.find_all(
        lambda item: slot in str(item.get("slot", "")).split()
        or (suffix and str(item.get("id", "")).endswith(suffix))
        or (slot == "title" and item.name == "h1")
    )
    for item in candidates:
        parent = item.find_parent(["shreddit-comment", "shreddit-post"])
        if parent is node and (text := _text(item)):
            return text
    return ""


def _comment_id(node: Tag) -> str | None:
    match = _COMMENT_ID.fullmatch(_attribute(node, "thingid", "id"))
    return match.group(1).lower() if match else None


def _parse_thread(page: BeautifulSoup, post: SafariPost, cap: int, salt: str) -> ThreadResult:
    post_node = _find_post(page, post.id)
    if post_node is None:
        raise RuntimeError("Safari 页面缺少可识别的 Reddit 帖子字段。")
    title = _attribute(post_node, "post-title", "title") or _owned_text(post_node, slot="title", suffix="")
    if not title:
        raise RuntimeError("Safari 页面未加载帖子标题。")
    collected_at = datetime.now(timezone.utc).isoformat()
    thread = CollectedThread(
        id=post.id,
        subreddit=post.community,
        title=title,
        body=_owned_text(post_node, slot="text-body", suffix="-post-rtjson-content"),
        author_key=anonymize_author(_attribute(post_node, "author"), salt),
        author_name=None,
        url=post.url,
        score=_integer(_attribute(post_node, "score")),
        created_utc=_timestamp(post_node),
        reported_comment_count=_integer(_attribute(post_node, "comment-count")),
        collected_at=collected_at,
    )

    comments: dict[str, CollectedComment] = {}
    nodes = {
        comment_id: node for node in page.find_all("shreddit-comment")
        if (comment_id := _comment_id(node))
        and _attribute(node, "postid", "post-id").removeprefix("t3_").lower() in {"", post.id}
    }
    for comment_id, node in nodes.items():
        parent = _attribute(node, "parentid", "parent-id")
        parent_node = node.find_parent("shreddit-comment")
        if not parent and parent_node:
            parent = _comment_id(parent_node) or ""
        depth = _integer(_attribute(node, "depth"))
        body = _owned_text(node, slot="comment", suffix="-comment-rtjson-content")
        if not body and not node.has_attr("deleted"):
            continue
        body = body or "[deleted]"
        comments[comment_id] = CollectedComment(
            id=comment_id, thread_id=post.id,
            parent_id=parent.removeprefix("t1_").removeprefix("t3_") or (
                post.id if depth == 0 else None
            ),
            author_key=anonymize_author(_attribute(node, "author"), salt),
            author_name=None,
            body=body, score=_integer(_attribute(node, "score")),
            created_utc=_timestamp(node), permalink=f"{post.url}{comment_id}/",
            depth=depth if depth is not None and depth >= 0 else len(node.find_parents("shreddit-comment")),
            is_deleted=body.casefold() in {"[removed]", "[deleted]"},
            collected_at=collected_at,
        )

    selected = list(comments.values())[:cap]
    more_count = (
        len(page.find_all("shreddit-more-comments"))
        + len(page.find_all("a", class_="more-comments-link"))
    )
    truncated = len(comments) > cap or (
        len(selected) == cap and (thread.reported_comment_count or 0) > cap
    )
    warnings: list[str] = []
    if truncated:
        warnings.append(f"已达每帖 {cap} 条评论上限。")
    if more_count:
        warnings.append(f"Safari 页面有 {more_count} 个未展开的回复入口。")
    if thread.reported_comment_count is not None and thread.reported_comment_count > len(selected):
        warnings.append("Safari 可读取的已加载评论少于帖子报告的评论总量。")
    if not selected and not warnings and thread.reported_comment_count != 0:
        warnings.append("Safari 页面未提供可识别的评论结构或总量。")
    return ThreadResult(
        thread, selected, more_count, truncated, warnings,
        {
            "source": "reddit_safari",
            "submission": asdict(thread),
            "comments": [asdict(comment) for comment in selected],
            "collection": {"comment_limit_per_post": cap},
        },
    )


def _find_post(page: BeautifulSoup, post_id: str) -> Tag | None:
    for node in page.find_all("shreddit-post"):
        if _attribute(node, "id", "thingid", "thing-id").casefold() == f"t3_{post_id}":
            return node
    return None


def _blocked(page: BeautifulSoup, location: str) -> None:
    if re.match(r"^/(?:login|account/login|register|verify)(?:/|$)", urlsplit(location).path):
        raise CollectionStopped("Reddit 跳转到了登录或验证页面。请在 Safari 中处理后再新建任务。")
    heading = " ".join(
        node.get_text(" ", strip=True).casefold() for node in page.select("title, h1")
    )
    if any(marker in heading for marker in (
        "too many requests", "blocked by network security", "access denied",
        "rate limit", "verify you are human", "just a moment", "service unavailable",
    )):
        raise CollectionStopped("Reddit 显示访问限制或安全验证。Safari 采集已停止。")
    if not page.select_one("shreddit-post, main, [role='main']"):
        notice = page.get_text(" ", strip=True).casefold()[:1500]
        if any(marker in notice for marker in (
            "blocked by network security", "too many requests", "verify you are human",
            "whoa there, pardner", "request has been blocked",
        )):
            raise CollectionStopped("Reddit 显示访问限制或安全验证。Safari 采集已停止。")


class SafariRedditCollector:
    def __init__(self, *, author_hash_salt: str) -> None:
        self.author_hash_salt = author_hash_salt
        self._owns_tab = False

    def close(self) -> None:
        if self._owns_tab:
            self._owns_tab = False
            _TAB_LOCK.release()

    def _load(self, url: str, post_id: str | None = None) -> BeautifulSoup:
        _run_safari("navigate", url + TAB_MARKER)
        time.sleep(3)
        expected = urlsplit(url)
        search_terms = parse_qs(expected.query).get("q")
        community = expected.path.split("/")[2].casefold()
        search_page_seen = False
        latest = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            response = _run_safari("read")
            location, _, html = response.partition("\n")
            if html:
                page = BeautifulSoup(html, "html.parser")
                _blocked(page, location)
                if post_id:
                    post_node = _find_post(page, post_id)
                    if post_node is not None:
                        if _attribute(post_node, "comment-count") == "0" or page.find("shreddit-comment"):
                            return page
                        latest = page
                else:
                    current = urlsplit(location)
                    if (
                        current.path.rstrip("/") == expected.path.rstrip("/")
                        and parse_qs(current.query).get("q") == search_terms
                    ):
                        if any(post.community.casefold() == community for post in _search_posts(page)):
                            return page
                        if _search_is_empty(page):
                            return page
                        search_page_seen = True
            time.sleep(1.5)
        if latest is not None:
            return latest
        if search_page_seen:
            raise CollectionStopped("Safari 搜索页已打开，但未能识别帖子或 Reddit 的无结果提示。")
        raise CollectionStopped("未读到 Safari 中的目标 Reddit 页面。请检查专用标签页是否仍然打开。")

    def discover(self, spec: CollectionSpec) -> list[SafariPost]:
        if not _TAB_LOCK.acquire(blocking=False):
            raise CollectionStopped("另一个 RoadSignal 任务正在使用 Safari 专用标签页。")
        self._owns_tab = True
        posts: dict[str, SafariPost] = {}
        for url in spec.urls:
            post = _post(url)
            if post is None:
                raise ValueError("Safari 只接受 Reddit 帖子的标准链接。")
            posts[post.id] = post
        if spec.query and len(posts) < spec.max_posts_total:
            communities = AUTOMOTIVE_COMMUNITIES if spec.subreddits == ("all",) else spec.subreddits
            for raw in communities:
                community = raw.strip().removeprefix("r/")
                if not _COMMUNITY.fullmatch(community):
                    raise ValueError("Safari 模式需要有效的 Reddit 社区名称。")
                params = urlencode({"q": spec.query, "restrict_sr": 1, "type": "posts",
                                    "sort": "relevance", "t": spec.time_filter})
                page = self._load(f"{ORIGIN}/r/{community}/search/?{params}")
                matches = [post for post in _search_posts(page) if post.community.casefold() == community.casefold()]
                for post in matches[:spec.post_limit_per_subreddit]:
                    posts.setdefault(post.id, post)
                    if len(posts) >= spec.max_posts_total:
                        return list(posts.values())
        return list(posts.values())

    def collect_submission(self, post: SafariPost, spec: CollectionSpec) -> ThreadResult:
        return _parse_thread(
            self._load(post.url, post.id), post,
            spec.comment_limit_per_post, self.author_hash_salt,
        )
