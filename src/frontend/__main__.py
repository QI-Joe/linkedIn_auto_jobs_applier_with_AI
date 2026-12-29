"""只读预览搜索队列，或解析本机保存的 UTF-8 页面，不打开浏览器。"""
import argparse
import json
from pathlib import Path

from src.frontend.capture import describe
from src.frontend.catalog import GROUPS, SITES, parse, search_plan


def replay(site: str, url: str, markup: str) -> dict:
    page, root = parse(site, url, markup)
    page.update(site=site, controls=[], saved=[], warnings=[], has_next=bool(page.pop("next_url")))
    return describe(page, [dict(scope="document", root=root)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=SITES)
    parser.add_argument("--keyword", action="append", help="可多次指定，每个词单独生成链接")
    parser.add_argument("--group", choices=GROUPS, help="使用内置词条组")
    parser.add_argument("--html", type=Path, help="本机保存的网页")
    parser.add_argument("--url", help="保存页面对应的原站 URL，不需要跟踪或登录参数")
    args = parser.parse_args()
    if args.html or args.url:
        if not args.html or not args.url or args.group or args.keyword:
            parser.error("回放只需同时提供 --html 和 --url")
        result = replay(args.site, args.url, args.html.read_text(encoding="utf-8-sig"))
    else:
        terms = GROUPS.get(args.group, []) + (args.keyword or [])
        result = search_plan(args.site, terms or GROUPS["AI 应用"])
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
