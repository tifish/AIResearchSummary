"""Regressions for category labels embedded in OpenAI listing titles."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import discover_articles as discover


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


if __name__ == "__main__":
    unittest.main()
