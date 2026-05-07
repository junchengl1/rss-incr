# rss-incr

`rss-incr` 是一个增量公众号全文抓取工具：从本机 WeWe RSS 的 SQLite 数据库读取未处理文章，访问公众号公开文章页，解析正文并保存到独立状态库。

## 工作流

```text
WeWe RSS SQLite articles
  ↓
rss-incr 找出未处理文章
  ↓
请求 https://mp.weixin.qq.com/s/{article_id}
  ↓
解析 #js_content / .rich_media_content
  ↓
保存 raw_html / clean_html / text_content / 处理状态
```

默认读取：

```text
/Users/a123/workspace/wewe-rss/data/wewe-rss.db
```

默认状态库：

```text
./rss_incr_state.db
```

## 安装

建议使用项目内虚拟环境：

```bash
cd /Users/a123/workspace/rss-incr
python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/python -m pip install -e '.[test]'
```

激活后使用：

```bash
source .venv/bin/activate
```

## 使用

查看待处理文章，不抓全文：

```bash
.venv/bin/python -m rss_incr.core --dry-run --limit 10
```

抓取新增文章全文：

```bash
.venv/bin/python -m rss_incr.core --limit 20 --sleep 10
```

重试失败文章：

```bash
.venv/bin/python -m rss_incr.core --include-failed --limit 20 --sleep 10
```

指定数据库路径：

```bash
.venv/bin/python -m rss_incr.core \
  --wewe-db /Users/a123/workspace/wewe-rss/data/wewe-rss.db \
  --state-db ./rss_incr_state.db \
  --limit 20 \
  --sleep 10
```

## 状态表

状态库会自动创建 `article_fulltext` 表，主要字段：

| 字段 | 说明 |
| --- | --- |
| `article_id` | WeWe RSS 文章 ID，也就是公众号文章 URL 后缀 |
| `url` | `https://mp.weixin.qq.com/s/{article_id}` |
| `status` | `success` 或 `failed` |
| `raw_html` | 原始 HTML |
| `clean_html` | 清洗后的正文 HTML |
| `text_content` | 正文纯文本 |
| `error` | 失败原因 |
| `fetched_at` | 抓取时间戳 |
| `retry_count` | 失败重试次数 |

## 测试

```bash
.venv/bin/python -m pytest -q
```

## 注意

- 公众号全文页通常不需要登录态，但不要高频请求。
- 正式跑建议 `--sleep 10` 到 `--sleep 20`。
- `.venv/`、状态数据库、缓存文件不会提交到 Git。
