"""Regressions for category labels embedded in OpenAI listing titles."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import discover_articles as discover
import extract_article as extract
import render_site as render


class OpenAIScienceTitlesTests(unittest.TestCase):
    def test_science_category_does_not_leak_into_title(self):
        title = "Our new blog for science"
        for suffix in (" - Science -", " - Science - Nov 15, 2026"):
            with self.subTest(suffix=suffix):
                markup = (
                    '<a href="/index/our-new-blog-for-science" '
                    f'aria-label="{title}{suffix}">'
                    '<span>Science</span><time>Nov 15, 2026</time></a>'
                )
                article, = discover.parse_openai_articles(markup)
                self.assertEqual(article["title"], title)
                self.assertEqual(article["category"], "Science")
                self.assertEqual(article["date"], "Nov 15, 2026")

    def test_aria_label_preserves_category_and_brand_words_in_title(self):
        cases = [
            (
                "/index/research-acceleration-jagged-frontier",
                "Research acceleration: The jagged frontier",
                "Research",
                "Nov 18, 2026",
            ),
            (
                "/index/advancing-chip-design-with-our-models",
                "Advancing chip design with OpenAI models",
                "Research",
                "Nov 18, 2026",
            ),
            (
                "/index/science-at-the-frontier",
                "Science at the frontier",
                "Science",
                "Nov 15, 2026",
            ),
        ]
        for href, title, category, date_text in cases:
            for suffix in (f" - {category} -", f" - {category} - {date_text}"):
                with self.subTest(title=title, suffix=suffix):
                    markup = (
                        f'<a href="{href}" aria-label="{title}{suffix}">'
                        f'<span>{category}</span><time>{date_text}</time></a>'
                    )
                    article, = discover.parse_openai_articles(markup)
                    self.assertEqual(article["title"], title)
                    self.assertEqual(article["category"], category)
                    self.assertEqual(article["date"], date_text)

    def test_openai_localized_chinese_listing_normalizes_url_date_and_category(self):
        markup = """
        <nav>
          <a href="/zh-Hans-CN/research/index/">全部</a>
          <a href="/zh-Hans-CN/research/index/publication/">出版</a>
          <a href="/research/index/conclusion/">结论</a>
        </nav>
        <div>
          <span>科学</span><time>2026年11月24日</time>
          <a href="/index/gpt-6-models-demonstrate-intrinsic-protein-design-capabilities/"
             aria-label="GPT-6 模型展现出内在的蛋白质设计能力 - 科学 - 2026年11月24日">
            <div>GPT-6 模型展现出内在的蛋白质设计能力</div>
          </a>
        </div>
        <div>
          <span>研究</span><time>2026年11月18日</time>
          <a href="/zh-Hans-CN/index/advancing-chip-design-with-our-models/"
             aria-label="利用 OpenAI 模型助力芯片设计进步 - 研究 - 2026年11月18日">
            <div>利用 OpenAI 模型助力芯片设计进步</div>
          </a>
        </div>
        <div>
          <span>安全防护</span><time>2026年10月23日</time>
          <a href="/zh-Hans-CN/index/securing-our-frontier-model-training-environment/"
             aria-label="保障前沿模型训练环境 - 安全防护 - 2026年10月23日">
            <div>保障前沿模型训练环境</div>
          </a>
        </div>
        <div>
          <span>防护</span><time>2026年11月4日</time>
          <a href="/index/a-thousand-fewer-paths-to-root/"
             aria-label="通往 root 的路径，减少一千条 - 防护 -">
            <div>通往 root 的路径，减少一千条</div>
          </a>
        </div>
        <div>
          <span>刊发</span><time>2026年11月6日</time>
          <a href="/index/measuring-how-ai-agents-handle-wet-lab-science/"
             aria-label="衡量 AI 智能体处理日常湿实验室科研工作的能力 - 刊发 -">
            <div>衡量 AI 智能体处理日常湿实验室科研工作的能力</div>
          </a>
        </div>
        """
        articles = discover.parse_openai_articles(markup)
        self.assertEqual(len(articles), 5)
        self.assertEqual(
            articles[0],
            {
                "source": "openai",
                "source_name": "OpenAI",
                "url": "https://openai.com/index/gpt-6-models-demonstrate-intrinsic-protein-design-capabilities",
                "title": "GPT-6 模型展现出内在的蛋白质设计能力",
                "date": "Nov 24, 2026",
                "category": "Science",
            },
        )
        self.assertEqual(articles[1]["url"], "https://openai.com/index/advancing-chip-design-with-our-models")
        self.assertEqual(articles[1]["title"], "利用 OpenAI 模型助力芯片设计进步")
        self.assertEqual(articles[1]["category"], "Research")
        self.assertEqual(articles[1]["date"], "Nov 18, 2026")
        self.assertEqual(articles[2]["url"], "https://openai.com/index/securing-our-frontier-model-training-environment")
        self.assertEqual(articles[2]["title"], "保障前沿模型训练环境")
        self.assertEqual(articles[2]["category"], "Security")
        self.assertEqual(articles[2]["date"], "Oct 23, 2026")
        self.assertEqual(articles[3]["title"], "通往 root 的路径，减少一千条")
        self.assertEqual(articles[3]["category"], "Security")
        self.assertEqual(articles[3]["date"], "Nov 4, 2026")
        self.assertEqual(articles[4]["title"], "衡量 AI 智能体处理日常湿实验室科研工作的能力")
        self.assertEqual(articles[4]["category"], "Publication")
        self.assertEqual(articles[4]["date"], "Nov 6, 2026")

    def test_cursor_localized_cn_listing_normalizes_url_and_dates(self):
        markup = """
        <a href="/cn/blog/topic/research"><p>Research</p></a>
        <a href="/cn/blog/improved-token-efficiency">
          <time datetime="2026-09-23T12:00:00.000Z">Sep 23, 2026</time>
          <p>提升长时间智能体运行的 token 效率</p>
        </a>
        <a href="/ja/blog/git-at-any-scale">
          <time datetime="2026-08-18T12:00:00.000Z">2026年8月18日</time>
          <p>任意规模的 Git</p>
        </a>
        """
        articles = discover.parse_cursor_articles(markup)
        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0]["url"], "https://cursor.com/blog/improved-token-efficiency")
        self.assertEqual(articles[0]["date"], "Sep 23, 2026")
        self.assertEqual(articles[0]["title"], "提升长时间智能体运行的 token 效率")
        self.assertEqual(articles[1]["url"], "https://cursor.com/blog/git-at-any-scale")
        self.assertEqual(articles[1]["date"], "Aug 18, 2026")

    def test_chinese_date_parsing_in_extract_and_render(self):
        self.assertEqual(extract.normalize_date_text("2026年11月24日"), "Nov 24, 2026")
        self.assertEqual(render.parse_date("2026年11月24日").strftime("%Y-%m-%d"), "2026-11-24")
        extracted = extract.extract_from_markup(
            "https://openai.com/index/demo",
            "<html><body><main><div><span>科学</span><span>2026年11月24日</span><h1>Demo Title</h1></div>"
            "<p>Body paragraph with enough content.</p><p>相关内容</p><p>Should not be included.</p></main></body></html>",
        )
        self.assertEqual(extracted["date"], "Nov 24, 2026")
        self.assertEqual(extracted["category"], "Science")
        self.assertNotIn("Should not be included", extracted["article_text"])


if __name__ == "__main__":
    unittest.main()
