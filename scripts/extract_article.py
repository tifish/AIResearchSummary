"""Extract metadata and readable text from one configured source article."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime
from html.parser import HTMLParser
from typing import Any


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
EN_DATE_PATTERN = r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},\s+\d{4}\b"
ZH_DATE_PATTERN = r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
DATE_RE = re.compile(rf"(?:{EN_DATE_PATTERN}|{ZH_DATE_PATTERN})")
ZH_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
DEFAULT_CATEGORIES = {
    "anthropic": "Research",
    "openai": "Research",
    "cursor": "Research",
    "deepmind": "Research",
}
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
KNOWN_CATEGORY_WORDS = {
    "Alignment",
    "Company",
    "Conclusion",
    "Economic Research",
    "Ideas",
    "Interpretability",
    "Milestone",
    "Models",
    "Policy",
    "Product",
    "Publication",
    "Release",
    "Research",
    "Responsibility & Safety",
    "Safety",
    "Science",
    "Security",
    "Societal Impacts",
}
LOCALIZED_CATEGORY_ALIASES = {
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
HARD_ARTICLE_END_MARKERS = {
    "related content",
    "related posts",
    "more from anthropic",
    "get the latest news from google in your inbox",
    "相关内容",
}
SOFT_ARTICLE_END_MARKERS = {
    "share",
    "copy link",
    "分享",
    "复制链接",
}
ARTICLE_END_MARKERS = HARD_ARTICLE_END_MARKERS | SOFT_ARTICLE_END_MARKERS
MIN_BODY_CHARS_FOR_SOFT_END = 200
BOILERPLATE_SELECTORS = (
    "article.card",
    ".uni-article-hero__share",
    ".uni-social-share",
    ".uni-article-jumplinks",
    ".article-container__ai-box-container",
    ".uni-article-newsletter",
    ".uni-blog-article-tags",
    ".article-tags",
    ".uni-breadcrumb",
    '[aria-label="Breadcrumb"]',
)


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def is_article_end_marker(value: str, *, has_body: bool = True) -> bool:
    normalized = clean_text(value).casefold()
    if normalized in HARD_ARTICLE_END_MARKERS or normalized.startswith("filed under:"):
        return True
    if has_body and normalized in SOFT_ARTICLE_END_MARKERS:
        return True
    return False


def normalize_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def format_date(parsed: datetime) -> str:
    return f"{MONTH_ABBR[parsed.month - 1]} {parsed.day}, {parsed.year}"


def normalize_date_text(value: str) -> str:
    value = clean_text(value)
    zh_match = ZH_DATE_RE.search(value)
    if zh_match:
        try:
            parsed = datetime(int(zh_match.group(1)), int(zh_match.group(2)), int(zh_match.group(3)))
            return format_date(parsed)
        except ValueError:
            pass
    match = DATE_RE.search(value)
    if match:
        value = match.group(0).replace(".", "")
    value = re.sub(r"\bSept\b", "Sep", value)
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            parsed = datetime.strptime(value, fmt)
            return format_date(parsed)
        except ValueError:
            pass
    iso_match = re.match(r"\d{4}-\d{2}-\d{2}", value)
    if iso_match:
        try:
            parsed = datetime.strptime(iso_match.group(0), "%Y-%m-%d")
            return format_date(parsed)
        except ValueError:
            pass
    return value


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


def fetch_text(url: str) -> str:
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


def ensure_bs4() -> Any:
    try:
        from bs4 import BeautifulSoup
    except ModuleNotFoundError as exc:
        raise RuntimeError("Missing dependency: beautifulsoup4. Run `python -m pip install -r requirements.txt`.") from exc
    return BeautifulSoup


class ArticleParser(HTMLParser):
    content_tags = {"h1", "h2", "h3", "h4", "p", "li", "blockquote"}
    skip_tags = {"script", "style", "svg", "noscript"}
    void_tags = {
        "area", "base", "br", "col", "embed", "hr", "img",
        "input", "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = normalize_url(url)
        self.meta: dict[str, str] = {}
        self.title = ""
        self.date = ""
        self.category = ""
        self.blocks: list[str] = []

        self.in_article = False
        self.article_depth = 0
        self.skip_depth = 0
        self.current_tag: str | None = None
        self.buffer: list[str] = []
        self.pre_title_texts: list[str] = []
        self.seen_title = False
        self.stop_collecting = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {name: value or "" for name, value in attrs}

        if tag == "meta":
            key = attr.get("property") or attr.get("name")
            content = clean_text(attr.get("content", ""))
            if key and content:
                self.meta[key] = content
            return

        if tag in self.skip_tags:
            self.skip_depth += 1
            return

        if self.skip_depth:
            return

        if tag == "article" and not self.in_article:
            classes = set(attr.get("class", "").split())
            if "card" in classes or "uni-article-wrapper" in classes:
                return
            self.in_article = True
            self.article_depth = 1
            return

        if not self.in_article:
            return

        if tag not in self.void_tags:
            self.article_depth += 1
        if tag in self.content_tags or tag == "time":
            self.current_tag = tag
            self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.skip_depth or not self.in_article:
            return

        text = clean_text(data)
        if not text:
            return

        if not self.date:
            match = DATE_RE.search(text)
            if match:
                self.date = clean_text(match.group(0))

        if self.current_tag:
            self.buffer.append(data)
        elif not self.seen_title:
            self.pre_title_texts.append(text)

    def handle_endtag(self, tag: str) -> None:
        if self.skip_depth:
            if tag in self.skip_tags:
                self.skip_depth -= 1
            return

        if not self.in_article:
            return

        if tag in self.void_tags:
            return

        if self.current_tag == tag:
            self._finish_block(tag)

        self.article_depth -= 1
        if self.article_depth <= 0:
            self.in_article = False

    def _finish_block(self, tag: str) -> None:
        text = clean_text(" ".join(self.buffer))
        self.current_tag = None
        self.buffer = []
        if not text:
            return

        if not self.date:
            match = DATE_RE.search(text)
            if match:
                self.date = clean_text(match.group(0))

        if tag == "time":
            self.date = text
            return

        if tag == "h1" and not self.title:
            self.title = text
            self.seen_title = True
            return

        has_body = sum(len(item) for item in self.blocks) >= MIN_BODY_CHARS_FOR_SOFT_END
        if is_article_end_marker(text, has_body=has_body):
            self.stop_collecting = True
            return

        if not self.stop_collecting and self.seen_title:
            if not self.blocks or self.blocks[-1] != text:
                self.blocks.append(text)

    def result(self) -> dict[str, Any]:
        if not self.title:
            self.title = self.meta.get("og:title", "").replace(" \\ Anthropic", "").strip()

        if not self.date:
            published = self.meta.get("article:published_time", "")
            if published:
                self.date = published

        if not self.category:
            ignored = {self.title, self.date, "Anthropic"}
            for item in self.pre_title_texts:
                if item not in ignored and not DATE_RE.search(item) and 2 <= len(item) <= 80:
                    self.category = item
                    break
        if not self.category:
            self.category = default_category(self.url)

        article_text = "\n\n".join(self.blocks).strip()
        source_hash = hashlib.sha256(article_text.encode("utf-8")).hexdigest()
        return {
            **source_for_url(self.url),
            "url": self.url,
            "title": self.title,
            "date": self.date,
            "category": self.category,
            "source_hash": source_hash,
            "article_text": article_text,
        }


def source_for_url(url: str) -> dict[str, str]:
    host = urllib.parse.urlsplit(url).netloc.lower()
    if "openai.com" in host:
        return {"source": "openai", "source_name": "OpenAI"}
    if "anthropic.com" in host:
        return {"source": "anthropic", "source_name": "Anthropic"}
    if "cursor.com" in host or "cursor.sh" in host:
        return {"source": "cursor", "source_name": "Cursor"}
    if "deepmind.google" in host or host == "blog.google" or host.endswith(".blog.google"):
        return {"source": "deepmind", "source_name": "Google DeepMind"}
    return {"source": "unknown", "source_name": "Unknown"}


def default_category(url: str) -> str:
    source = source_for_url(url)["source"]
    return DEFAULT_CATEGORIES.get(source, "Research")


def meta_content(soup: Any, *names: str) -> str:
    for name in names:
        node = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if node and node.get("content"):
            return clean_text(str(node["content"]))
    return ""


def resolve_image_url(page_url: str, value: str) -> str:
    """Resolve an image URL and unwrap Next.js image-optimizer URLs."""
    resolved = urllib.parse.urljoin(page_url, html.unescape(value).strip())
    parsed = urllib.parse.urlsplit(resolved)
    if parsed.path == "/_next/image":
        original = urllib.parse.parse_qs(parsed.query).get("url", [""])[0]
        if original:
            return urllib.parse.urljoin(page_url, original)
    return resolved


def _theme_variant_from_classes(classes: set[str]) -> str:
    if "media-light" in classes or "light-mode" in classes:
        return "light"
    if "media-dark" in classes or "dark-mode-alternative" in classes or "dark-mode" in classes:
        return "dark"
    return ""


def image_theme_variant(node: Any) -> str:
    """Return the source site's declared light/dark variant for an image."""
    classes = {str(value).lower() for value in node.get("class", [])}
    variant = _theme_variant_from_classes(classes)
    if variant:
        return variant
    parent = node.parent
    if parent is not None and parent.name == "picture":
        parent_classes = {str(value).lower() for value in parent.get("class", [])}
        return _theme_variant_from_classes(parent_classes)
    return ""


def paired_theme_images(node: Any) -> dict[str, Any]:
    """Find light/dark sibling images (Cursor <img> or DeepMind <img>/<picture>) for one figure."""
    variant = image_theme_variant(node)
    if not variant or node.parent is None:
        return {}
    container = node.parent.parent if node.parent.name == "picture" else node.parent
    if container is None:
        return {}
    variants: dict[str, Any] = {}
    for sibling in container.find_all(["img", "picture"], recursive=False):
        img_node = sibling if sibling.name == "img" else sibling.find("img")
        if img_node is None:
            continue
        sibling_variant = image_theme_variant(img_node)
        if sibling_variant and sibling_variant not in variants:
            variants[sibling_variant] = img_node
    return variants if set(variants) == {"light", "dark"} else {}


def extract_article_images(url: str, container: Any, title: str, date_text: str, category: str) -> list[dict[str, Any]]:
    """Extract content images in document order, with their nearby source captions."""
    if not container:
        return []

    images: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    seen_nodes: set[int] = set()
    block_index = 0
    content_tags = {"h2", "h3", "h4", "p", "li", "blockquote"}
    ignored_text = {title, date_text, category}

    body_chars = 0
    for node in container.find_all([*content_tags, "img"]):
        if node.name in content_tags:
            text = clean_text(node.get_text(" ", strip=True))
            if is_article_end_marker(text, has_body=body_chars >= MIN_BODY_CHARS_FOR_SOFT_END):
                break
            if text and text not in ignored_text and len(text) >= 3:
                block_index += 1
                body_chars += len(text)
            continue

        if id(node) in seen_nodes:
            continue
        theme_nodes = paired_theme_images(node)
        if theme_nodes:
            # Cursor emits the same logical figure as adjacent media-light and
            # media-dark images. Keep both resources, but expose one marker to
            # the generator so the translated page does not render duplicates.
            node = theme_nodes["light"]
            seen_nodes.update(id(value) for value in theme_nodes.values())

        raw_src = str(node.get("data-src") or node.get("src") or "").strip()
        if not raw_src or raw_src.startswith("data:"):
            continue
        src = resolve_image_url(url, raw_src)
        if not src or src in seen_sources:
            continue

        figure = node.find_parent("figure")
        caption_node = figure.find("figcaption") if figure else None
        caption = clean_text(caption_node.get_text(" ", strip=True)) if caption_node else ""
        alt = clean_text(str(node.get("alt") or ""))
        width_text = str(node.get("width") or "").strip()
        height_text = str(node.get("height") or "").strip()
        width = int(width_text) if width_text.isdigit() else None
        height = int(height_text) if height_text.isdigit() else None

        # Ignore small/decorative images unless they have an explicit figure caption.
        if not caption and not alt:
            continue
        if not caption and width and height and max(width, height) < 300:
            continue

        seen_sources.add(src)
        image: dict[str, Any] = {
            "index": len(images),
            "src": src,
            "alt": alt,
            "caption": caption,
            "after_block": block_index,
        }
        if theme_nodes:
            theme_sources: dict[str, str] = {}
            for theme, theme_node in theme_nodes.items():
                theme_src = str(theme_node.get("data-src") or theme_node.get("src") or "").strip()
                if theme_src:
                    resolved_theme_src = resolve_image_url(url, theme_src)
                    theme_sources[theme] = resolved_theme_src
                    seen_sources.add(resolved_theme_src)
            if set(theme_sources) == {"light", "dark"}:
                image["theme_sources"] = theme_sources
        if width:
            image["width"] = width
        if height:
            image["height"] = height
        images.append(image)
    return images


def _select_article_container(soup: Any) -> Any:
    for article in soup.find_all("article"):
        classes = {str(value).lower() for value in article.get("class", [])}
        if "card" in classes:
            continue
        return article
    return soup.find("main") or soup.body


def _find_article_time_date(soup: Any) -> str:
    fallback_date = ""
    for node in soup.find_all("time"):
        if node.find_parent(class_=lambda value: value and "card" in str(value).split()):
            continue
        time_text = clean_text(node.get_text(" ", strip=True))
        if DATE_RE.search(time_text):
            return time_text
        datetime_attr = clean_text(str(node.get("datetime") or ""))
        if DATE_RE.search(datetime_attr) or re.match(r"^\d{4}-\d{2}-\d{2}\b", datetime_attr):
            return datetime_attr
        if not fallback_date:
            fallback_date = datetime_attr or time_text
    return fallback_date


def extract_with_bs4(url: str, markup: str) -> dict[str, Any]:
    BeautifulSoup = ensure_bs4()
    soup = BeautifulSoup(markup, "html.parser")
    for node in soup(["script", "style", "svg", "noscript", "form", "button", "nav", "footer", "header", "video", "audio"]):
        node.decompose()
    for selector in BOILERPLATE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()

    title_node = soup.find("h1")
    title = clean_text(title_node.get_text(" ", strip=True)) if title_node else ""
    if not title:
        title = meta_content(soup, "og:title", "twitter:title")
    title = re.sub(r"\s+[\\|—-]\s+(?:Anthropic|OpenAI|Google DeepMind).*$", "", title).strip()

    title_context = ""
    if title_node and title_node.parent:
        title_context = clean_text(title_node.parent.get_text(" ", strip=True))

    raw_date = ""
    if not DATE_RE.search(title_context):
        time_date = _find_article_time_date(soup)
        meta_date = meta_content(soup, "article:published_time", "published_time", "date", "datePublished")
        if time_date and (DATE_RE.search(time_date) or re.match(r"^\d{4}-\d{2}-\d{2}\b", time_date)):
            raw_date = time_date
        elif meta_date:
            raw_date = meta_date
        else:
            raw_date = time_date
    date_match = DATE_RE.search(title_context) or DATE_RE.search(raw_date)
    date_text = normalize_date_text(date_match.group(0) if date_match else raw_date)

    category = meta_content(soup, "article:section")
    if not category and title_context:
        before_title = title_context.split(title, 1)[0]
        before_title = DATE_RE.sub(" ", before_title)
        matches = [item for item in KNOWN_CATEGORY_WORDS if re.search(rf"\b{re.escape(item)}\b", before_title)]
        if matches:
            category = sorted(matches, key=lambda item: before_title.rfind(item))[-1]
        else:
            localized_matches = [
                (before_title.rfind(raw_label), canonical)
                for raw_label, canonical in LOCALIZED_CATEGORY_ALIASES.items()
                if raw_label in before_title
            ]
            if localized_matches:
                category = sorted(localized_matches, key=lambda pair: pair[0])[-1][1]
            else:
                candidates = [item for item in re.split(r"\s{2,}| · | - ", before_title) if 2 <= len(item.strip()) <= 40]
                if candidates:
                    category = LOCALIZED_CATEGORY_ALIASES.get(clean_text(candidates[-1]), clean_text(candidates[-1]))
    elif category:
        category = LOCALIZED_CATEGORY_ALIASES.get(category, category)
    if not category:
        category = default_category(url)

    container = _select_article_container(soup)
    blocks: list[str] = []
    body_chars = 0
    if container:
        for node in container.find_all(["h2", "h3", "h4", "p", "li", "blockquote"]):
            text = clean_text(node.get_text(" ", strip=True))
            if not text or text in {title, date_text, category}:
                continue
            if is_article_end_marker(text, has_body=body_chars >= MIN_BODY_CHARS_FOR_SOFT_END):
                break
            if len(text) < 3:
                continue
            if not blocks or blocks[-1] != text:
                blocks.append(text)
                body_chars += len(text)

    article_text = "\n\n".join(blocks).strip()
    article_images = extract_article_images(url, container, title, date_text, category)
    hash_input = article_text + "\n" + json.dumps(article_images, ensure_ascii=False, sort_keys=True)
    source_hash = hashlib.sha256(hash_input.encode("utf-8")).hexdigest()
    return {
        **source_for_url(url),
        "url": normalize_url(url),
        "title": title,
        "date": date_text,
        "category": category,
        "source_hash": source_hash,
        "article_text": article_text,
        "article_images": article_images,
    }


def extract_from_markup(url: str, markup: str) -> dict[str, Any]:
    parser = ArticleParser(url)
    parser.feed(markup)
    parsed = parser.result()
    fallback = extract_with_bs4(url, markup)
    if parsed["article_text"] and parsed["title"]:
        if fallback["date"]:
            parsed["date"] = fallback["date"]
        if fallback["category"]:
            parsed["category"] = fallback["category"]
        parsed["article_images"] = fallback.get("article_images", [])
        hash_input = parsed["article_text"] + "\n" + json.dumps(
            parsed["article_images"], ensure_ascii=False, sort_keys=True
        )
        parsed["source_hash"] = hashlib.sha256(hash_input.encode("utf-8")).hexdigest()
        return parsed
    if parsed["title"] and not fallback["title"]:
        fallback["title"] = parsed["title"]
    if parsed["date"] and not fallback["date"]:
        fallback["date"] = parsed["date"]
    if parsed["category"] and fallback["category"] == default_category(url):
        fallback["category"] = parsed["category"]
    return fallback


def extract(url: str) -> dict[str, Any]:
    errors: list[str] = []
    try:
        result = extract_from_markup(url, fetch_text(url))
        if result["article_text"]:
            return result
        errors.append("static page did not expose readable article text")
    except (OSError, urllib.error.URLError) as exc:
        errors.append(str(exc))

    # Static fetch failed or yielded no text: fall back to a Browser MCP render
    # (handles JS-rendered / bot-protected pages such as OpenAI's 403-guarded site).
    try:
        from browser_fetch import fetch_rendered

        result = extract_from_markup(url, fetch_rendered(url))
        if result["article_text"]:
            return result
        errors.append("rendered page did not expose readable article text")
    except RuntimeError as exc:
        errors.append(str(exc))
    except Exception as exc:  # browser connection / navigation failure
        errors.append(f"browser render failed: {exc}")

    reason = "; ".join(errors) if errors else "static page did not expose readable article text"
    raise ValueError(f"Could not extract article text from {url}: {reason}.")


def main() -> int:
    arg_parser = argparse.ArgumentParser(description="Extract one configured source article page.")
    arg_parser.add_argument("url", help="Configured source article URL.")
    args = arg_parser.parse_args()

    try:
        payload = extract(args.url)
    except (RuntimeError, ValueError, OSError, urllib.error.URLError) as exc:
        print(f"extract_article.py: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
