import sqlite3
import time
from pathlib import Path

import pytest

from rss_incr.core import (
    Article,
    FulltextResult,
    fetch_pending_articles,
    init_state_db,
    mark_result,
    parse_wechat_article_html,
    run_once,
)


def make_wewe_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE feeds (
          id TEXT PRIMARY KEY,
          mp_name TEXT NOT NULL,
          mp_cover TEXT NOT NULL DEFAULT '',
          mp_intro TEXT NOT NULL DEFAULT '',
          status INTEGER NOT NULL DEFAULT 1,
          sync_time INTEGER NOT NULL DEFAULT 0,
          update_time INTEGER NOT NULL DEFAULT 0,
          has_history INTEGER DEFAULT 1,
          created_at TEXT,
          updated_at TEXT
        );
        CREATE TABLE articles (
          id TEXT PRIMARY KEY,
          mp_id TEXT NOT NULL,
          title TEXT NOT NULL,
          pic_url TEXT NOT NULL DEFAULT '',
          publish_time INTEGER NOT NULL,
          created_at TEXT,
          updated_at TEXT
        );
        INSERT INTO feeds(id, mp_name, update_time) VALUES ('MP_A', '测试号', 1000);
        INSERT INTO articles(id, mp_id, title, pic_url, publish_time) VALUES
          ('newer_id', 'MP_A', '新文章', 'https://img/new.jpg', 3000),
          ('older_id', 'MP_A', '旧文章', 'https://img/old.jpg', 1000);
        """
    )
    con.commit()
    con.close()


def test_fetch_pending_articles_returns_unprocessed_newest_first(tmp_path: Path):
    wewe_db = tmp_path / "wewe.db"
    state_db = tmp_path / "state.db"
    make_wewe_db(wewe_db)
    init_state_db(state_db)
    mark_result(
        state_db,
        FulltextResult(
            article_id="older_id",
            url="https://mp.weixin.qq.com/s/older_id",
            status="success",
            raw_html="raw",
            clean_html="html",
            text_content="text",
            fetched_at=123,
        ),
    )

    pending = fetch_pending_articles(wewe_db, state_db, limit=10)

    assert pending == [
        Article(
            id="newer_id",
            mp_id="MP_A",
            mp_name="测试号",
            title="新文章",
            pic_url="https://img/new.jpg",
            publish_time=3000,
            url="https://mp.weixin.qq.com/s/newer_id",
        )
    ]


def test_parse_wechat_article_html_extracts_content_and_restores_lazy_images():
    html = """
    <html><body>
      <h1 id="activity-name">标题</h1>
      <div id="js_content" class="rich_media_content" style="visibility: hidden; opacity: 0;">
        <p>第一段</p>
        <img data-src="https://mmbiz.qpic.cn/a.jpg" />
        <p>第二段</p>
      </div>
    </body></html>
    """

    clean_html, text = parse_wechat_article_html(html)

    assert "第一段" in text
    assert "第二段" in text
    assert 'src="https://mmbiz.qpic.cn/a.jpg"' in clean_html
    assert "visibility: hidden" not in clean_html
    assert "opacity: 0" not in clean_html


def test_run_once_fetches_only_pending_articles_and_marks_success(tmp_path: Path):
    wewe_db = tmp_path / "wewe.db"
    state_db = tmp_path / "state.db"
    make_wewe_db(wewe_db)

    requested_urls = []

    def fake_fetch(article: Article) -> str:
        requested_urls.append(article.url)
        return """
        <html><body><div id="js_content"><p>全文内容</p></div></body></html>
        """

    count = run_once(
        wewe_db=wewe_db,
        state_db=state_db,
        limit=1,
        fetch_html=fake_fetch,
        sleep_seconds=0,
        now=lambda: 456,
    )

    assert count == 1
    assert requested_urls == ["https://mp.weixin.qq.com/s/newer_id"]

    con = sqlite3.connect(state_db)
    row = con.execute(
        "SELECT article_id, status, text_content, fetched_at FROM article_fulltext"
    ).fetchone()
    assert row == ("newer_id", "success", "全文内容", 456)


def test_run_once_records_failed_fetch_for_retry_visibility(tmp_path: Path):
    wewe_db = tmp_path / "wewe.db"
    state_db = tmp_path / "state.db"
    make_wewe_db(wewe_db)

    def broken_fetch(article: Article) -> str:
        raise RuntimeError("blocked")

    count = run_once(
        wewe_db=wewe_db,
        state_db=state_db,
        limit=1,
        fetch_html=broken_fetch,
        sleep_seconds=0,
        now=lambda: 789,
    )

    assert count == 0
    con = sqlite3.connect(state_db)
    row = con.execute(
        "SELECT article_id, status, error, retry_count FROM article_fulltext"
    ).fetchone()
    assert row == ("newer_id", "failed", "blocked", 1)
