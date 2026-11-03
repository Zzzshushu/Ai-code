import re

"""四平台原始数据 → source_item 标准化（对照字段对齐文档）。"""

def normalize_github(item, collected_at):
    owner = item.get("owner") or {}
    return {
        "platform": "github",
        "origin_id": str(item.get("id")),
        "title": item.get("full_name") or item.get("name"),
        "url": item.get("html_url"),
        "author": owner.get("login"),
        "summary": item.get("description"),
        "topic_tags": {
            "language": item.get("language"),
            "topics": item.get("topics") or [],
        },
        "heat_metrics": {
            "stargazers_count": item.get("stargazers_count"),
            "forks_count": item.get("forks_count"),
            "open_issues_count": item.get("open_issues_count"),
            "watchers_count": item.get("watchers_count"),
            "created_at": item.get("created_at"),
            "pushed_at": item.get("pushed_at"),
        },
        "collected_at": collected_at,
    }


def normalize_v2ex(item, collected_at):
    node = item.get("node") or {}
    member = item.get("member") or {}
    return {
        "platform": "v2ex",
        "origin_id": str(item.get("id")),
        "title": item.get("title"),
        "url": item.get("url"),
        "author": member.get("username"),
        "summary": item.get("content"),
        "topic_tags": {
            "node_name": node.get("name"),
            "node_title": node.get("title"),
            "parent_node_name": node.get("parent_node_name"),
        },
        "heat_metrics": {"replies": item.get("replies")},
        "collected_at": collected_at,
    }


def normalize_bilibili(item, collected_at):
    # 热搜榜条目（keyword 型）与热门视频（bvid 型）结构不同，分别处理
    if "keyword" in item and "bvid" not in item:
        kw = item.get("keyword") or item.get("show_name")
        return {
            "platform": "bilibili",
            "origin_id": "search:" + str(kw),
            "title": str(kw),
            "url": "https://search.bilibili.com/all?keyword=" + str(kw),
            "author": "",
            "summary": item.get("show_name"),
            "topic_tags": {"kind": "hot_search"},
            "heat_metrics": {"heat_score": item.get("heat_score")},
            "collected_at": collected_at,
        }
    owner = item.get("owner") or {}
    stat = item.get("stat") or {}
    bvid = item.get("bvid")
    url = item.get("short_link_v2") or (f"https://b23.tv/{bvid}" if bvid else item.get("pic"))
    return {
        "platform": "bilibili",
        "origin_id": bvid or str(item.get("aid")),
        "title": item.get("title"),
        "url": url,
        "author": owner.get("name"),
        "summary": item.get("desc"),
        "topic_tags": {
            "tname": item.get("tname"),
            "tname_v2": item.get("tnamev2"),
            "pid_name_v2": item.get("pid_name_v2"),
        },
        "heat_metrics": {
            "view": stat.get("view"),
            "like": stat.get("like"),
            "coin": stat.get("coin"),
            "danmaku": stat.get("danmaku"),
            "reply": stat.get("reply"),
            "favorite": stat.get("favorite"),
            "share": stat.get("share"),
        },
        "collected_at": collected_at,
    }


def _zhihu_browser_url(target):
    url = target.get("url") or ""
    url = re.sub(
        r"https://api\.zhihu\.com/questions/(\d+)(?:/.*)?",
        r"https://www.zhihu.com/question/\1",
        url,
    )
    if url:
        return url
    return f"https://www.zhihu.com/question/{target.get('id')}"


def normalize_zhihu(item, collected_at):
    target = item.get("target") or {}
    author = target.get("author") or {}
    return {
        "platform": "zhihu",
        "origin_id": str(target.get("id")),
        "title": target.get("title"),
        "url": _zhihu_browser_url(target),
        "author": author.get("name"),
        "summary": target.get("excerpt"),
        "topic_tags": {
            "bound_topic_ids": target.get("bound_topic_ids") or [],
        },
        "heat_metrics": {
            "answer_count": target.get("answer_count"),
            "follower_count": target.get("follower_count"),
            "heat_text": item.get("detail_text"),
            "trend": item.get("trend"),
        },
        "collected_at": collected_at,
    }


NORMALIZERS = {
    "github": normalize_github,
    "v2ex": normalize_v2ex,
    "bilibili": normalize_bilibili,
    "zhihu": normalize_zhihu,
}
