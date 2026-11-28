"""Offline unit tests for Google DeepMind Blog discovery, extraction, and rendering."""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import discover_articles as discover  # noqa: E402
import extract_article as extract  # noqa: E402
import render_site as render  # noqa: E402


class DeepMindDiscoveryTests(unittest.TestCase):
    def test_parse_deepmind_cards_internal_and_outbound_urls(self):
        markup = """
        <div class="card__inner">
          <a aria-label="Learn more" href="https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-neon/?utm_source=deepmind.google&amp;utm_medium=referral"></a>
          <div class="card__content">
            <h3 class="card__title">Introducing Gemini 4 Neon</h3>
            <div class="meta">
              <span><time datetime="November 2026">November 2026</time></span>
              <span class="meta__category">Models</span>
            </div>
          </div>
        </div>
        <div class="card__inner">
          <a aria-label="Learn more" href="/blog/finding-faster-quantum-algorithms-with-agents-and-formal-verification/"></a>
          <div class="card__content">
            <h3 class="card__title">Finding faster quantum algorithms with agents and formal verification</h3>
            <div class="meta">
              <span><time datetime="November 2026">November 2026</time></span>
              <span class="meta__category">Science</span>
            </div>
          </div>
        </div>
        <div class="card__inner">
          <a aria-label="Learn more" href="/blog/introducing-alphaproof-code/"></a>
          <div class="card__content">
            <h3 class="card__title">Introducing AlphaProof Code</h3>
            <div class="meta">
              <span><time datetime="October 2026">October 2026</time></span>
            </div>
          </div>
        </div>
        """
        articles = discover.parse_deepmind_articles(markup)
        self.assertEqual(len(articles), 3)
        self.assertEqual(
            articles[0],
            {
                "source": "deepmind",
                "source_name": "Google DeepMind",
                "url": "https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-neon",
                "title": "Introducing Gemini 4 Neon",
                "date": "Nov 2026",
                "category": "Models",
            },
        )
        self.assertEqual(
            articles[1]["url"],
            "https://deepmind.google/blog/finding-faster-quantum-algorithms-with-agents-and-formal-verification",
        )
        self.assertEqual(articles[1]["category"], "Science")
        self.assertEqual(articles[2]["category"], "Research")
        self.assertEqual(articles[2]["date"], "Oct 2026")

    def test_discover_deepmind_paginates_until_cutoff_and_enriches_rss_dates(self):
        page1 = """
        <div class="card__inner">
          <a href="/blog/post-nov/"></a>
          <h3 class="card__title">Nov Post</h3>
          <time datetime="November 2026">November 2026</time>
          <span class="meta__category">Science</span>
        </div>
        <a href="/blog/page/2/">Page 2</a>
        """
        page2 = """
        <div class="card__inner">
          <a href="/blog/post-jan/"></a>
          <h3 class="card__title">Jan Post</h3>
          <time datetime="January 2026">January 2026</time>
          <span class="meta__category">Research</span>
        </div>
        <div class="card__inner">
          <a href="/blog/post-dec-2025/"></a>
          <h3 class="card__title">Old Dec 2025 Post</h3>
          <time datetime="December 2025">December 2025</time>
          <span class="meta__category">Models</span>
        </div>
        <a href="/blog/page/3/">Page 3</a>
        """
        rss = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Nov Post</title>
            <link>https://deepmind.google/blog/post-nov/</link>
            <pubDate>Mon, 23 Nov 2026 16:59:40 +0000</pubDate>
          </item>
        </channel></rss>
        """
        fetched: list[str] = []

        def fake_fetch(url: str) -> str:
            fetched.append(url)
            if url == "https://deepmind.google/blog/":
                return page1
            if url == "https://deepmind.google/blog/page/2/":
                return page2
            if url == "https://deepmind.google/blog/rss.xml":
                return rss
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(discover, "_fetch_url", side_effect=fake_fetch):
            articles = discover.discover_source("deepmind", date(2026, 1, 1))

        self.assertEqual(
            fetched,
            [
                "https://deepmind.google/blog/",
                "https://deepmind.google/blog/page/2/",
                "https://deepmind.google/blog/rss.xml",
            ],
        )
        self.assertEqual([a["title"] for a in articles], ["Nov Post", "Jan Post"])
        self.assertEqual(articles[0]["date"], "Nov 23, 2026")
        self.assertEqual(articles[1]["date"], "Jan 2026")

    def test_gzip_response_decoding(self):
        class FakeHeaders(dict):
            def get_content_charset(self):
                return "utf-8"

        class FakeResponse:
            def __init__(self, payload: bytes, encoding: str = "gzip"):
                self._payload = payload
                self.headers = FakeHeaders({"Content-Encoding": encoding})

            def read(self) -> bytes:
                return self._payload

        compressed = gzip.compress("<p>DeepMind 测试</p>".encode("utf-8"))
        self.assertEqual(discover._decode_response_body(FakeResponse(compressed)), "<p>DeepMind 测试</p>")
        self.assertEqual(extract._decode_response_body(FakeResponse(compressed, "")), "<p>DeepMind 测试</p>")


class DeepMindExtractionTests(unittest.TestCase):
    def test_deepmind_article_skips_related_cards_and_pairs_light_dark_figures(self):
        markup = """<!doctype html>
        <html>
          <head>
            <meta property="og:title" content="AlphaGenome 2 — Google DeepMind">
            <meta property="article:published_time" content="2026-11-11T15:00:00+00:00">
            <meta property="article:section" content="Science">
          </head>
          <body>
            <main>
              <section class="section-cover">
                <h1>AlphaGenome 2: Deciphering how cells read DNA</h1>
              </section>
              <section>
                <p>Today, we are announcing AlphaGenome 2 to predict how DNA sequences regulate gene expression across cell types.</p>
                <video><p>Your browser does not support the video tag.</p></video>
                <figure class="media__container has-dark-mode-alternative">
                  <div class="media-image-block">
                    <img class="picture__image light-mode" src="https://example.com/chart-light.gif" alt="AlphaGenome performance chart">
                    <img class="picture__image dark-mode-alternative" src="https://example.com/chart-dark.gif" alt="AlphaGenome performance chart">
                  </div>
                  <figcaption><p>Comparing AlphaGenome 1 and 2.</p></figcaption>
                </figure>
                <figure class="media__container has-dark-mode-alternative">
                  <div class="media-image-block">
                    <picture class="image light-mode"><img src="https://example.com/heat-light.png" alt="Heatmap comparison"></picture>
                    <picture class="image dark-mode-alternative"><img src="https://example.com/heat-dark.png" alt="Heatmap comparison"></picture>
                  </div>
                  <figcaption><p>Predicted vs observed gene expression.</p></figcaption>
                </figure>
              </section>
              <section>
                <h2>Related posts</h2>
                <article class="card card-blog">
                  <h3>AlphaEvolve</h3>
                  <time datetime="May 2025">May 2025</time>
                  <p>Should not be extracted as body text.</p>
                </article>
              </section>
            </main>
          </body>
        </html>
        """
        result = extract.extract_from_markup(
            "https://deepmind.google/blog/alphagenome-2/",
            markup,
        )
        self.assertEqual(result["source"], "deepmind")
        self.assertEqual(result["source_name"], "Google DeepMind")
        self.assertEqual(result["date"], "Nov 11, 2026")
        self.assertEqual(result["category"], "Science")
        self.assertIn("announcing AlphaGenome 2", result["article_text"])
        self.assertNotIn("video tag", result["article_text"])
        self.assertNotIn("Should not be extracted", result["article_text"])
        self.assertEqual(len(result["article_images"]), 2)
        self.assertEqual(
            result["article_images"][0]["theme_sources"],
            {"light": "https://example.com/chart-light.gif", "dark": "https://example.com/chart-dark.gif"},
        )
        self.assertEqual(
            result["article_images"][1]["theme_sources"],
            {"light": "https://example.com/heat-light.png", "dark": "https://example.com/heat-dark.png"},
        )

    def test_blog_google_article_ignores_top_share_and_newsletter_footer(self):
        markup = """<!doctype html>
        <html>
          <head>
            <meta property="og:title" content="Introducing Gemini 4 Neon">
            <meta property="article:published_time" content="2026-11-18">
          </head>
          <body>
            <article class="uni-article-wrapper">
              <section class="uni-article-hero">
                <div class="uni-breadcrumb"><ul><li>Home</li><li>Models &amp; research</li></ul></div>
                <h1>Introducing Gemini 4 Neon</h1>
                <p>Nov 18, 2026</p>
                <div class="uni-social-share"><ul><li>x.com</li><li>Copy link</li></ul></div>
              </section>
              <div class="article-container__ai-box-container">
                <p>Listen to article [[duration]] minutes</p>
              </div>
              <section class="article-container">
                <div class="uni-article-jumplinks"><ul><li>In this article</li><li>Benchmarks</li></ul></div>
                <div class="uni-blog-article-container">
                  <p>Gemini 4 Neon delivers fast frontier performance across complex coding and scientific workflows.</p>
                  <h2>Benchmarks</h2>
                  <p>Across software engineering evaluations, Gemini 4 Neon achieves leading accuracy at lower latency.</p>
                  <uni-inline-image>
                    <div><img src="https://storage.googleapis.com/demo/bench.webp" alt="Benchmark table"></div>
                  </uni-inline-image>
                </div>
                <div class="uni-article-newsletter">
                  <h2>Get the latest news from Google in your inbox</h2>
                  <p>Sign up for our newsletters.</p>
                </div>
                <div class="uni-blog-article-tags"><ul><li>Gemini models</li></ul></div>
              </section>
            </article>
          </body>
        </html>
        """
        result = extract.extract_from_markup(
            "https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-neon/",
            markup,
        )
        self.assertEqual(result["source"], "deepmind")
        self.assertEqual(result["source_name"], "Google DeepMind")
        self.assertEqual(result["title"], "Introducing Gemini 4 Neon")
        self.assertEqual(result["date"], "Nov 18, 2026")
        self.assertIn("complex coding and scientific workflows", result["article_text"])
        self.assertIn("leading accuracy at lower latency", result["article_text"])
        self.assertNotIn("Copy link", result["article_text"])
        self.assertNotIn("Listen to article", result["article_text"])
        self.assertNotIn("Sign up for our newsletters", result["article_text"])
        self.assertEqual(len(result["article_images"]), 1)
        self.assertEqual(result["article_images"][0]["src"], "https://storage.googleapis.com/demo/bench.webp")


class DeepMindRenderTests(unittest.TestCase):
    def test_render_page_includes_deepmind_source_link_and_month_date_fallback(self):
        self.assertEqual(render.parse_date("Nov 2026").strftime("%Y-%m"), "2026-11")
        html_out = render.render_page(
            [
                {
                    "source": "deepmind",
                    "source_name": "Google DeepMind",
                    "url": "https://deepmind.google/blog/alphagenome-2",
                    "title": "AlphaGenome 2",
                    "title_zh": "AlphaGenome 2",
                    "date": "Nov 11, 2026",
                    "category": "Science",
                    "summary_zh": "结论：发布新一代 DNA 模型。关键数据：识别变体数量翻倍。",
                    "value_zh": "展示了单细胞分辨率基因调控预测的新范式。",
                }
            ]
        )
        self.assertIn('href="https://deepmind.google/blog/"', html_out)
        self.assertIn("source-deepmind", html_out)
        self.assertIn("--badge-deepmind", html_out)
        self.assertIn("Google DeepMind", html_out)


if __name__ == "__main__":
    unittest.main()
