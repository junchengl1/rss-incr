from __future__ import annotations

import argparse
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import requests
from bs4 import BeautifulSoup

DEFAULT_WEWE_DB = Path("/Users/a123/workspace/wewe-rss/data/wewe-rss.db")
DEFAULT_STATE_DB = Path("./rss_incr_state.db")
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


@dataclass(frozen=True)
class Article:
    id: str
    mp_id: str
    mp_name: str
    title: str
    pic_url: str
    publish_time: int
    url: str


@dataclass(frozen=True)
class FulltextResult:
    article_id: str
    url: str
    status: str
    raw_html: str | None = None
    clean_html: str | None = None
    text_content: str | None = None
    error: str | None = None
    fetched_at: int = 0
    retry_count: int = 0


def connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def init_state_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS article_fulltext (
          article_id TEXT PRIMARY KEY,
          url TEXT NOT NULL,
          status TEXT NOT NULL,
          raw_html TEXT,
          clean_html TEXT,
          text_content TEXT,
          error TEXT,
          fetched_at INTEGER NOT NULL,
          retry_count INTEGER NOT NULL DEFAULT 0,
          created_at INTEGER NOT NULL DEFAULT (strftime('%s','now')),
          updated_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
        )
        """
    )
    con.commit()
    con.close()


def mark_result(state_db: Path, result: FulltextResult) -> None:
    init_state_db(state_db)
    con = sqlite3.connect(state_db)
    existing = con.execute(
        "SELECT retry_count FROM article_fulltext WHERE article_id = ?",
        (result.article_id,),
    ).fetchone()
    retry_count = result.retry_count
    if result.status != "success" and retry_count == 0:
        retry_count = (existing[0] if existing else 0) + 1
    con.execute(
        """
        INSERT INTO article_fulltext(
          article_id, url, status, raw_html, clean_html, text_content,
          error, fetched_at, retry_count, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(article_id) DO UPDATE SET
          url=excluded.url,
          status=excluded.status,
          raw_html=excluded.raw_html,
          clean_html=excluded.clean_html,
          text_content=excluded.text_content,
          error=excluded.error,
          fetched_at=excluded.fetched_at,
          retry_count=excluded.retry_count,
          updated_at=excluded.updated_at
        """,
        (
            result.article_id,
            result.url,
            result.status,
            result.raw_html,
            result.clean_html,
            result.text_content,
            result.error,
            result.fetched_at,
            retry_count,
            result.fetched_at,
        ),
    )
    con.commit()
    con.close()


def fetch_pending_articles(
    wewe_db: Path,
    state_db: Path,
    limit: int = 50,
    since_publish_time: int | None = None,
    include_failed: bool = False,
) -> list[Article]:
    init_state_db(state_db)
    where = ["1=1"]
    params: list[object] = []
    if since_publish_time is not None:
        where.append("a.publish_time >= ?")
        params.append(since_publish_time)

    if include_failed:
        processed_clause = "s.status = 'success'"
    else:
        processed_clause = "s.article_id IS NOT NULL"

    sql = f"""
        SELECT
          a.id,
          a.mp_id,
          COALESCE(f.mp_name, '') AS mp_name,
          a.title,
          a.pic_url,
          a.publish_time
        FROM articles a
        LEFT JOIN feeds f ON f.id = a.mp_id
        LEFT JOIN article_fulltext s ON s.article_id = a.id
        WHERE {' AND '.join(where)}
          AND NOT ({processed_clause})
        ORDER BY a.publish_time DESC
        LIMIT ?
    """
    params.append(limit)

    wewe_con = connect_ro(wewe_db)
    state_con = sqlite3.connect(state_db)
    try:
        # SQLite cannot join across two DB files until we ATTACH the state DB.
        wewe_con.execute("ATTACH DATABASE ? AS state", (str(state_db),))
        sql = sql.replace("article_fulltext s", "state.article_fulltext s")
        rows = wewe_con.execute(sql, params).fetchall()
    finally:
        wewe_con.close()
        state_con.close()

    return [
        Article(
            id=row[0],
            mp_id=row[1],
            mp_name=row[2],
            title=row[3],
            pic_url=row[4],
            publish_time=int(row[5]),
            url=f"https://mp.weixin.qq.com/s/{row[0]}",
        )
        for row in rows
    ]


def request_wechat_article_html(article: Article, timeout: int = 30) -> str:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": "https://mp.weixin.qq.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    response = requests.get(article.url, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.text


def parse_wechat_article_html(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one("#js_content") or soup.select_one(".rich_media_content")
    if content is None:
        raise ValueError("未找到公众号正文区域 #js_content/.rich_media_content")

    for tag in content.select("img"):
        data_src = tag.get("data-src")
        if data_src and not tag.get("src"):
            tag["src"] = data_src

    for tag in [content, *content.select("*")]:
        style = tag.get("style")
        if not style:
            continue
        style = style.replace("visibility: hidden;", "")
        style = style.replace("visibility:hidden;", "")
        style = style.replace("opacity: 0;", "")
        style = style.replace("opacity:0;", "")
        style = style.replace("opacity: 0 !important;", "")
        if style.strip():
            tag["style"] = style
        else:
            del tag["style"]

    return str(content), content.get_text("\n", strip=True)


def run_once(
    wewe_db: Path,
    state_db: Path,
    limit: int = 20,
    fetch_html: Callable[[Article], str] = request_wechat_article_html,
    sleep_seconds: float = 10.0,
    now: Callable[[], int] = lambda: int(time.time()),
    dry_run: bool = False,
    since_publish_time: int | None = None,
    include_failed: bool = False,
) -> int:
    init_state_db(state_db)
    articles = fetch_pending_articles(
        wewe_db=wewe_db,
        state_db=state_db,
        limit=limit,
        since_publish_time=since_publish_time,
        include_failed=include_failed,
    )
    success_count = 0
    for index, article in enumerate(articles):
        print(f"[{index + 1}/{len(articles)}] {article.mp_name} | {article.title} | {article.url}")
        if dry_run:
            continue
        try:
            raw_html = fetch_html(article)
            clean_html, text_content = parse_wechat_article_html(raw_html)
            mark_result(
                state_db,
                FulltextResult(
                    article_id=article.id,
                    url=article.url,
                    status="success",
                    raw_html=raw_html,
                    clean_html=clean_html,
                    text_content=text_content,
                    fetched_at=now(),
                    retry_count=0,
                ),
            )
            success_count += 1
        except Exception as exc:  # noqa: BLE001 - CLI should persist failure detail
            mark_result(
                state_db,
                FulltextResult(
                    article_id=article.id,
                    url=article.url,
                    status="failed",
                    error=str(exc),
                    fetched_at=now(),
                ),
            )
            print(f"  FAILED: {exc}")
        if sleep_seconds > 0 and index < len(articles) - 1:
            time.sleep(sleep_seconds)
    return success_count


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch fulltext for new WeWe RSS articles")
    parser.add_argument("--wewe-db", type=Path, default=DEFAULT_WEWE_DB)
    parser.add_argument("--state-db", type=Path, default=DEFAULT_STATE_DB)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--sleep", type=float, default=10.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-failed", action="store_true", help="Retry failed articles too")
    parser.add_argument("--since-publish-time", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    count = run_once(
        wewe_db=args.wewe_db,
        state_db=args.state_db,
        limit=args.limit,
        sleep_seconds=args.sleep,
        dry_run=args.dry_run,
        since_publish_time=args.since_publish_time,
        include_failed=args.include_failed,
    )
    print(f"success_count={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
