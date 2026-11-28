"""Discover new AI research articles from configured sources."""

from __future__ import annotations

import argparse
import calendar
import email.utils
import gzip
import html
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SOURCES = {
    "anthropic": {
        "name": "Anthropic",
        "url": "https://www.anthropic.com/research",
        "render": True,
        "load_more": True,
    },
    "openai": {
        "name": "OpenAI",
        "url": "https://openai.com/research/index",
        "render": True,
        "load_more": True,
    },
    "cursor": {
        "name": "Cursor",
        "url": "https://cursor.com/blog/topic/research",
        "render": True,
        "load_more": True,
    },
    "deepmind": {
        "name": "Google DeepMind",
        "url": "https://deepmind.google/blog/",
        "render": False,
        "load_more": False,
        "page_url": "https://deepmind.google/blog/page/{page}/",
        "rss_url": "https://deepmind.google/blog/rss.xml",
    },
}

DEFAULT_SINCE = date(2026, 1, 1)
MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
EN_DATE_PATTERN = r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},\s+\d{4}\b"
ZH_DATE_PATTERN = r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
MONTH_YEAR_PATTERN = r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}\b"
DATE_RE = re.compile(rf"(?:{EN_DATE_PATTERN}|{ZH_DATE_PATTERN})")
ZH_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
MONTH_YEAR_RE = re.compile(MONTH_YEAR_PATTERN)
DEEPMIND_MAX_PAGES = 25
OPENAI_ARTICLE_PATH_RE = re.compile(
    r"^(?:/[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*)?/index/([^/]+)/?$"
)
CURSOR_ARTICLE_PATH_RE = re.compile(
    r"^(?:/[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*)?/blog/([^/]+)/?$"
)
OPENAI_CATEGORIES = (
    "Global Affairs",
    "Product",
    "Safety",
    "Publication",
    "Release",
    "Milestone",
    "Conclusion",
    "Research",
    "Security",
    "Science",
)
OPENAI_CATEGORY_ALIASES = {
    "全球事务": "Global Affairs",
    "安全防护": "Security",
    "安全性": "Security",
    "防护": "Security",
    "安全": "Safety",
    "产品": "Product",
    "出版物": "Publication",
    "出版": "Publication",
    "刊发": "Publication",
    "发布": "Release",
    "里程碑": "Milestone",
    "结论": "Conclusion",
    "研究": "Research",
    "科学": "Science",
    "公司": "Company",
}
ANTHROPIC_CATEGORY_PREFIXES = (
    "Economic Research",
    "Societal Impacts",
    "Interpretability",
    "Frontier Red Team",
    "Alignment",
    "Research",
    "Policy",
    "Science",
)
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


def workspace_root() -> Path:
    return Path(__file__).resolve().parents[1]


def default_state_path() -> Path:
    return workspace_root() / "site" / "articles.json"


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def normalize_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def source_fields(source_id: str) -> dict[str, str]:
    source = SOURCES[source_id]
    return {"source": source_id, "source_name": str(source["name"])}


def format_date(value: date) -> str:
    return f"{MONTH_ABBR[value.month - 1]} {value.day}, {value.year}"


def format_month_year(value: date) -> str:
    return f"{MONTH_ABBR[value.month - 1]} {value.year}"


def has_exact_day(value: str) -> bool:
    cleaned = clean_text(value)
    if not cleaned:
        return False
    if ZH_DATE_RE.search(cleaned) or DATE_RE.search(cleaned):
        return True
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}\b", cleaned))


def month_end(value: date) -> date:
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def parse_date(value: str) -> date | None:
    value = clean_text(value)
    if not value:
        return None

    zh_match = ZH_DATE_RE.search(value)
    if zh_match:
        try:
            return date(int(zh_match.group(1)), int(zh_match.group(2)), int(zh_match.group(3)))
        except ValueError:
            pass

    match = DATE_RE.search(value)
    if match:
        text = re.sub(r"\bSept\b", "Sep", match.group(0).replace(".", ""))
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                pass

    iso_value = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_value).date()
    except ValueError:
        pass

    try:
        return email.utils.parsedate_to_datetime(value).date()
    except (TypeError, ValueError, IndexError):
        pass

    month_match = MONTH_YEAR_RE.search(value)
    if month_match:
        text = re.sub(r"\bSept\b", "Sep", month_match.group(0).replace(".", ""))
        for fmt in ("%b %Y", "%B %Y"):
            try:
                parsed = datetime.strptime(text, fmt).date()
                return date(parsed.year, parsed.month, 1)
            except ValueError:
                pass

    return None


def normalize_date_text(value: str) -> str:
    parsed = parse_date(value)
    if parsed is None:
        return clean_text(value)
    if has_exact_day(value):
        return format_date(parsed)
    return format_month_year(parsed)


def parse_since(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--since must be in YYYY-MM-DD format.") from exc


def ensure_dependencies() -> Any:
    try:
        from bs4 import BeautifulSoup
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Missing dependency: beautifulsoup4. Run `python -m pip install -r requirements.txt`."
        ) from exc

    return BeautifulSoup


def https_context() -> ssl.SSLContext | None:
    try:
        import certifi
    except ModuleNotFoundError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def _decode_response_body(response: Any) -> str:
    raw = response.read()
    encoding = (response.headers.get("Content-Encoding") or "").lower()
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    elif encoding == "deflate":
        raw = zlib.decompress(raw)
    charset = response.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def _fetch_url(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(request, timeout=30, context=https_context()) as response:
        return _decode_response_body(response)


def _fetch_static(source: dict[str, Any]) -> str:
    return _fetch_url(str(source["url"]))


def fetch_listing_html(source_id: str, stop_cutoff: date | None = None) -> str:
    source = SOURCES[source_id]
    if source.get("render"):
        try:
            from browser_fetch import fetch_rendered

            stop_when = None
            if stop_cutoff is not None and source.get("load_more"):
                parser = PARSERS[source_id]

                def stop_when(markup: str) -> bool:
                    # Stop paginating once the loaded list reaches back before the
                    # newest already-known month for this source.
                    try:
                        parsed = parser(markup)
                    except Exception:
                        return False
                    dates = [d for d in (parse_date(a.get("date", "")) for a in parsed) if d is not None]
                    return bool(dates) and min(dates) < stop_cutoff

            return fetch_rendered(
                str(source["url"]),
                load_more=bool(source.get("load_more")),
                stop_when=stop_when,
            )
        except Exception as exc:  # Browser MCP unavailable -> fall back to a static first-page fetch
            print(f"discover: {source_id} browser render failed ({exc}); using static fetch.", file=sys.stderr)
    return _fetch_static(source)


def article_in_range(article: dict[str, str], since: date) -> bool:
    raw_date = article.get("date", "")
    parsed = parse_date(raw_date)
    if parsed is None:
        return False
    effective = parsed if has_exact_day(raw_date) else month_end(parsed)
    return effective >= since


def detect_openai_category(text: str) -> tuple[str, str]:
    """Return (canonical_category, raw_matched_label) for English or localized OpenAI labels."""
    for item in OPENAI_CATEGORIES:
        if re.search(rf"\b{re.escape(item)}\b", text):
            return item, item
    for raw_label, canonical in sorted(OPENAI_CATEGORY_ALIASES.items(), key=lambda pair: len(pair[0]), reverse=True):
        if raw_label in text:
            return canonical, raw_label
    return "", ""


def title_from_openai_text(text: str, category: str, date_text: str, raw_category: str = "") -> tuple[str, str]:
    text = clean_text(text)
    if not text:
        return "", ""

    taxonomy_labels = list(("Company", *OPENAI_CATEGORIES, *OPENAI_CATEGORY_ALIASES.keys()))
    for extra in (category, raw_category):
        if extra and extra not in taxonomy_labels:
            taxonomy_labels.append(extra)
    taxonomy_labels.sort(key=len, reverse=True)
    taxonomy_pattern = "|".join(re.escape(label) for label in taxonomy_labels)

    if date_text:
        aria_with_date = re.search(
            rf"\s+-\s+(?:{taxonomy_pattern})\s+-\s+{re.escape(date_text)}$",
            text,
            flags=re.IGNORECASE,
        )
        if aria_with_date:
            return clean_text(text[: aria_with_date.start()]), ""

    aria_without_date = re.search(
        rf"\s+-\s+(?:{taxonomy_pattern})\s+-\s*$",
        text,
        flags=re.IGNORECASE,
    )
    if aria_without_date:
        return clean_text(text[: aria_without_date.start()]), ""

    scrubbed = text
    if raw_category and raw_category != category:
        scrubbed = scrubbed.replace(raw_category, " ", 1)
    elif category:
        scrubbed = re.sub(rf"\b{re.escape(category)}\b", " ", scrubbed, count=1)
    if date_text:
        scrubbed = scrubbed.replace(date_text, " ", 1)
    scrubbed = clean_text(scrubbed)

    separators = (" Explore ", " Introducing ", " OpenAI ", " GPT-", " How ")
    for separator in separators:
        index = scrubbed.find(separator)
        if index > 12:
            return clean_text(scrubbed[:index]), clean_text(scrubbed[index:])
    return scrubbed, ""


def nearest_text_with_date(node: Any) -> str:
    current = node
    for _ in range(7):
        text = clean_text(current.get_text(" ", strip=True))
        if DATE_RE.search(text) and len(text) < 2500:
            return text
        current = current.parent
        if current is None:
            break
    return clean_text(node.get_text(" ", strip=True))


def parse_openai_articles(markup: str) -> list[dict[str, str]]:
    BeautifulSoup = ensure_dependencies()
    soup = BeautifulSoup(markup, "html.parser")
    articles: list[dict[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        joined = urllib.parse.urljoin(str(SOURCES["openai"]["url"]), href)
        parsed_url = urllib.parse.urlsplit(joined)
        if parsed_url.netloc not in ("openai.com", "www.openai.com"):
            continue
        path_match = OPENAI_ARTICLE_PATH_RE.match(parsed_url.path)
        if not path_match:
            continue
        canonical_url = f"https://openai.com/index/{path_match.group(1)}"

        text_scope = nearest_text_with_date(anchor)
        date_match = DATE_RE.search(text_scope)
        if not date_match:
            aria_text = clean_text(str(anchor.get("aria-label") or ""))
            date_match = DATE_RE.search(aria_text)
        if not date_match:
            continue
        raw_date_text = date_match.group(0)
        date_text = normalize_date_text(raw_date_text)
        category, raw_category = detect_openai_category(text_scope)
        if not category:
            category, raw_category = detect_openai_category(clean_text(str(anchor.get("aria-label") or "")))

        title_source = clean_text(str(anchor.get("aria-label") or anchor.get_text(" ", strip=True)))
        title, description = title_from_openai_text(title_source, category, raw_date_text, raw_category)
        if not title:
            continue

        paragraphs = [clean_text(item.get_text(" ", strip=True)) for item in anchor.find_all("p")]
        for paragraph in paragraphs:
            if paragraph and paragraph != title:
                description = paragraph
                break

        article = {
            **source_fields("openai"),
            "url": normalize_url(canonical_url),
            "title": title,
            "date": date_text,
            "category": category or "Research",
        }
        if description:
            article["description"] = description
        articles.append(article)
    return dedupe_articles(articles)


def text_after_date(value: str, date_text: str) -> str:
    return clean_text(value.split(date_text, 1)[-1]) if date_text in value else value


def find_exact_text_root(soup: Any, text: str) -> Any | None:
    node = soup.find(string=lambda value: value is not None and clean_text(str(value)) == text)
    return node.parent if node else None


def anthropic_publications_root(soup: Any) -> Any:
    heading = find_exact_text_root(soup, "Publications")
    if not heading:
        return soup
    section = heading.find_parent("section")
    if section:
        return section
    current = heading.parent
    for _ in range(6):
        if current is None:
            break
        text = clean_text(current.get_text(" ", strip=True))
        if "Date Category Title" in text:
            return current
        current = current.parent
    return heading.parent or soup


def parse_anthropic_title_category(anchor: Any, date_text: str) -> tuple[str, str, str]:
    title_node = (
        anchor.find(class_=re.compile("title", re.I))
        or anchor.find(["h1", "h2", "h3", "h4"])
        or anchor.find("p")
    )
    title = clean_text(title_node.get_text(" ", strip=True)) if title_node else ""

    category_node = anchor.find(class_=re.compile("subject|category|caption", re.I))
    category = clean_text(category_node.get_text(" ", strip=True)) if category_node else ""

    if not title:
        remainder = text_after_date(clean_text(anchor.get_text(" ", strip=True)), date_text)
        for prefix in ANTHROPIC_CATEGORY_PREFIXES:
            if remainder.startswith(prefix):
                category = category or prefix
                title = clean_text(remainder[len(prefix) :])
                break
        if not title:
            title = remainder

    if not category:
        text = clean_text(anchor.get_text(" ", strip=True))
        category = next((prefix for prefix in ANTHROPIC_CATEGORY_PREFIXES if prefix in text), "Research")

    description = ""
    paragraphs = [clean_text(item.get_text(" ", strip=True)) for item in anchor.find_all("p")]
    for paragraph in paragraphs:
        if paragraph and paragraph != title:
            description = paragraph
            break

    return title, category, description


def parse_anthropic_articles(markup: str) -> list[dict[str, str]]:
    BeautifulSoup = ensure_dependencies()
    soup = BeautifulSoup(markup, "html.parser")
    root = anthropic_publications_root(soup)
    articles: list[dict[str, str]] = []
    for anchor in root.find_all("a", href=True):
        href = str(anchor["href"])
        url = normalize_url(urllib.parse.urljoin(str(SOURCES["anthropic"]["url"]), href))
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc != "www.anthropic.com" or not parsed.path.startswith(("/research/", "/news/", "/features/")):
            continue
        # Team navigation links can inherit a nearby publication's date.
        # They are landing pages, not individual research articles.
        if parsed.path.rstrip("/") == "/research/team" or parsed.path.startswith("/research/team/"):
            continue

        time_node = anchor.find("time")
        date_text = clean_text(time_node.get_text(" ", strip=True)) if time_node else ""
        if not date_text:
            match = DATE_RE.search(clean_text(anchor.get_text(" ", strip=True)))
            date_text = match.group(0) if match else ""
        if not date_text:
            # Some rows keep the date just outside the <a>; look up the tree.
            match = DATE_RE.search(nearest_text_with_date(anchor))
            date_text = match.group(0) if match else ""
        if not date_text:
            continue

        title, category, description = parse_anthropic_title_category(anchor, date_text)
        if not title or title.lower() == "read more":
            continue

        article = {
            **source_fields("anthropic"),
            "url": url,
            "title": title,
            "date": date_text,
            "category": category or "Research",
        }
        if description:
            article["description"] = description
        articles.append(article)
    return dedupe_articles(articles)


def parse_cursor_articles(markup: str) -> list[dict[str, str]]:
    BeautifulSoup = ensure_dependencies()
    soup = BeautifulSoup(markup, "html.parser")
    articles: list[dict[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        url = normalize_url(urllib.parse.urljoin(str(SOURCES["cursor"]["url"]), href))
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc not in ("cursor.com", "www.cursor.com"):
            continue
        if "/topic/" in parsed.path:
            continue
        path_match = CURSOR_ARTICLE_PATH_RE.match(parsed.path)
        if not path_match or path_match.group(1) == "topic":
            continue
        canonical_url = f"https://cursor.com/blog/{path_match.group(1)}"

        time_node = anchor.find("time")
        raw_date = clean_text(time_node.get_text(" ", strip=True)) if time_node else ""
        if not DATE_RE.search(raw_date):
            if time_node and time_node.get("datetime"):
                raw_date = clean_text(str(time_node["datetime"]))
            else:
                match = DATE_RE.search(clean_text(anchor.get_text(" ", strip=True)))
                raw_date = match.group(0) if match else ""
        date_text = normalize_date_text(raw_date) if parse_date(raw_date) else ""
        if not date_text:
            continue

        title_node = anchor.find("p") or anchor.find(["h1", "h2", "h3", "h4"])
        title = clean_text(title_node.get_text(" ", strip=True)) if title_node else ""
        if not title:
            continue

        articles.append(
            {
                **source_fields("cursor"),
                "url": canonical_url,
                "title": title,
                "date": date_text,
                "category": "Research",
            }
        )
    return dedupe_articles(articles)


def parse_deepmind_articles(markup: str) -> list[dict[str, str]]:
    BeautifulSoup = ensure_dependencies()
    soup = BeautifulSoup(markup, "html.parser")
    base_url = str(SOURCES["deepmind"]["url"])
    articles: list[dict[str, str]] = []
    for card in soup.select(".card__inner"):
        anchor = card.find("a", href=True)
        title_node = card.select_one(".card__title") or card.find(["h2", "h3", "h4"])
        time_node = card.find("time")
        if not anchor or not title_node or not time_node:
            continue

        href = str(anchor["href"]).strip()
        if not href:
            continue
        url = normalize_url(urllib.parse.urljoin(base_url, href))
        parsed_url = urllib.parse.urlsplit(url)
        if parsed_url.scheme not in ("http", "https"):
            continue
        if parsed_url.netloc == "deepmind.google" and parsed_url.path in ("", "/", "/blog"):
            continue

        title = clean_text(title_node.get_text(" ", strip=True))
        if not title:
            continue

        raw_date = clean_text(str(time_node.get("datetime") or time_node.get_text(" ", strip=True)))
        if parse_date(raw_date) is None:
            raw_date = clean_text(time_node.get_text(" ", strip=True))
        date_text = normalize_date_text(raw_date) if parse_date(raw_date) else ""
        if not date_text:
            continue

        category_node = card.select_one(".meta__category")
        category = clean_text(category_node.get_text(" ", strip=True)) if category_node else ""
        articles.append(
            {
                **source_fields("deepmind"),
                "url": url,
                "title": title,
                "date": date_text,
                "category": category or "Research",
            }
        )
    return dedupe_articles(articles)


def parse_deepmind_rss_dates(xml_text: str) -> dict[str, str]:
    """Return normalized article URL -> exact publication date from DeepMind's RSS feed."""
    dates: dict[str, str] = {}
    root = ET.fromstring(xml_text)
    for item in root.findall(".//item"):
        link = clean_text(item.findtext("link") or "")
        pub_date = clean_text(item.findtext("pubDate") or "")
        if not link or not pub_date:
            continue
        parsed = parse_date(pub_date)
        if parsed is None:
            continue
        dates[normalize_url(link)] = format_date(parsed)
    return dates


def _has_next_page(markup: str, next_page: int) -> bool:
    return f"/blog/page/{next_page}/" in markup or f"/blog/page/{next_page}\"" in markup


def _page_reaches_before(articles: list[dict[str, str]], cutoff: date) -> bool:
    bounds: list[date] = []
    for article in articles:
        raw_date = article.get("date", "")
        parsed = parse_date(raw_date)
        if parsed is None:
            continue
        bounds.append(parsed if has_exact_day(raw_date) else month_end(parsed))
    return bool(bounds) and min(bounds) < cutoff


PARSERS: dict[str, Callable[[str], list[dict[str, str]]]] = {
    "anthropic": parse_anthropic_articles,
    "openai": parse_openai_articles,
    "cursor": parse_cursor_articles,
    "deepmind": parse_deepmind_articles,
}


def dedupe_articles(articles: list[dict[str, str]]) -> list[dict[str, str]]:
    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for article in articles:
        url = normalize_url(article["url"])
        if url in seen:
            continue
        seen.add(url)
        article["url"] = url
        deduped.append(article)
    return deduped


def discover_source(source_id: str, since: date, stop_cutoff: date | None = None) -> list[dict[str, str]]:
    source = SOURCES[source_id]
    parser = PARSERS[source_id]
    effective_cutoff = stop_cutoff or since

    if source.get("page_url"):
        collected: list[dict[str, str]] = []
        for page in range(1, DEEPMIND_MAX_PAGES + 1):
            page_url = str(source["url"]) if page == 1 else str(source["page_url"]).format(page=page)
            markup = _fetch_url(page_url)
            page_articles = parser(markup)
            if not page_articles:
                break
            collected.extend(page_articles)
            if _page_reaches_before(page_articles, effective_cutoff):
                break
            if not _has_next_page(markup, page + 1):
                break

        rss_url = source.get("rss_url")
        if rss_url and collected:
            try:
                rss_dates = parse_deepmind_rss_dates(_fetch_url(str(rss_url)))
                for article in collected:
                    exact = rss_dates.get(normalize_url(article["url"]))
                    if exact:
                        article["date"] = exact
            except Exception as exc:  # RSS enrichment is best-effort
                print(f"discover: {source_id} rss date enrichment failed ({exc}).", file=sys.stderr)

        articles = dedupe_articles(collected)
        return [article for article in articles if article_in_range(article, since)]

    markup = fetch_listing_html(source_id, effective_cutoff)
    articles = parser(markup)
    return [article for article in articles if article_in_range(article, since)]


def read_existing_records(state_path: Path) -> list[dict[str, Any]]:
    if not state_path.exists():
        return []
    data = json.loads(state_path.read_text(encoding="utf-8"))
    records = data.get("articles", data) if isinstance(data, dict) else data
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, dict)]


def read_existing_urls(state_path: Path) -> set[str]:
    records = read_existing_records(state_path)
    urls: set[str] = set()
    for record in records:
        if record.get("url"):
            urls.add(normalize_url(str(record["url"])))
    return urls


def month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def discover_stop_cutoffs(source_ids: list[str], since: date, state_path: Path | None = None) -> dict[str, date]:
    cutoffs = {source_id: since for source_id in source_ids}
    if state_path is None:
        return cutoffs

    latest_by_source: dict[str, date] = {}
    for record in read_existing_records(state_path):
        source_id = str(record.get("source", ""))
        if source_id not in cutoffs:
            continue
        parsed = parse_date(str(record.get("date", "")))
        if parsed is None:
            continue
        if parsed > latest_by_source.get(source_id, date.min):
            latest_by_source[source_id] = parsed

    for source_id, latest in latest_by_source.items():
        cutoffs[source_id] = max(month_start(latest), since)
    return cutoffs


def discover(source_ids: list[str], since: date, state_path: Path | None = None) -> tuple[list[dict[str, str]], list[str]]:
    articles: list[dict[str, str]] = []
    errors: list[str] = []
    stop_cutoffs = discover_stop_cutoffs(source_ids, since, state_path)
    for source_id in source_ids:
        try:
            articles.extend(discover_source(source_id, since, stop_cutoffs[source_id]))
        except (RuntimeError, OSError, urllib.error.URLError, ValueError) as exc:
            errors.append(f"{source_id}: {exc}")
    return dedupe_articles(articles), errors


def parse_sources(value: str) -> list[str]:
    if value == "all":
        return list(SOURCES)
    source_ids = [item.strip() for item in value.split(",") if item.strip()]
    unknown = [item for item in source_ids if item not in SOURCES]
    if unknown:
        raise argparse.ArgumentTypeError(f"Unknown source(s): {', '.join(unknown)}")
    return source_ids


def main() -> int:
    arg_parser = argparse.ArgumentParser(description="Discover new AI research articles.")
    arg_parser.add_argument(
        "--sources",
        type=parse_sources,
        default=list(SOURCES),
        help=f"Comma-separated source ids or 'all'. Available: {', '.join(SOURCES)}.",
    )
    arg_parser.add_argument("--state", type=Path, default=default_state_path(), help="Path to site/articles.json.")
    arg_parser.add_argument("--all", action="store_true", help="Print all discovered articles, not only new ones.")
    arg_parser.add_argument("--since", type=parse_since, default=DEFAULT_SINCE, help="Earliest article date, YYYY-MM-DD.")
    args = arg_parser.parse_args()

    try:
        articles, source_errors = discover(args.sources, args.since, args.state)
        existing_urls = read_existing_urls(args.state)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"discover_articles.py: {exc}", file=sys.stderr)
        return 1

    new_articles = [item for item in articles if normalize_url(item["url"]) not in existing_urls]
    payload = {
        "sources": args.sources,
        "state": str(args.state),
        "since": args.since.isoformat(),
        "discovered_count": len(articles),
        "existing_count": len(existing_urls),
        "new_count": len(new_articles),
        "source_errors": source_errors,
        "articles": articles if args.all else new_articles,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
