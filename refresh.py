#!/usr/bin/env python3
"""Refresh the AI research summary site (single flow):

    discover -> per new article: extract -> generate (摘要 + 总结与译文 in ONE agent call) -> render

Thin orchestrator; the real work lives in scripts/. Extraction is serial (OpenAI uses
Browser MCP), but each article is queued for parallel generation as soon as it is
extracted. Modes: default batch (newly discovered + missing digest pages), --url
(one article), --discover-only (list), --missing-digests (backfill only).
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import generate  # noqa: E402
from discover_articles import (  # noqa: E402
    DEFAULT_SINCE,
    SOURCES,
    default_state_path,
    discover,
    has_exact_day,
    normalize_url,
    parse_date,
    parse_since,
    read_existing_urls,
)
from extract_article import extract  # noqa: E402
from render_site import default_site_dir, load_articles, render_page, summary_slug  # noqa: E402


def render(site, state) -> None:
    (site / "index.html").write_text(render_page(load_articles(state), site), encoding="utf-8")


def process(meta, site, state, force) -> bool:
    result = generate.generate(meta)
    generate.upsert_summary(state, meta, result["summary_zh"], result["value_zh"], result.get("title_zh", ""))
    return generate.write_digest(site, summary_slug(meta["url"]), result["html"], force)


def process_batch(work, args, state, site, force_digest=False, min_date=None) -> tuple[int, int]:
    """Extract serially, queue each extracted article for generation immediately.

    Returns (done_count, filtered_count) where filtered_count counts items skipped
    because their exact extracted publication date precedes min_date.
    """
    total = len(work)
    jobs = max(1, args.jobs)

    def _pool_status(futures) -> str:
        running = sum(1 for fut in futures if fut.running())
        completed_waiting = sum(1 for fut in futures if fut.done())
        queued = len(futures) - running - completed_waiting
        return (
            f"pool running={running}/{jobs}, queued={queued}, "
            f"completed_waiting={completed_waiting}, submitted={submitted}, done={done}"
        )

    def _generate(meta):
        try:
            return meta, generate.generate(meta)
        except Exception as exc:  # noqa: BLE001 - report per-article and keep going
            return meta, exc

    def _apply(meta, res, futures) -> bool:
        nonlocal done
        # Runs in the main thread, so articles.json writes stay serialized.
        title = meta.get("title", meta["url"])
        if not isinstance(res, dict):
            print(f"  skipped {title}: {res} ({_pool_status(futures)})", flush=True)
            return False
        generate.upsert_summary(state, meta, res["summary_zh"], res["value_zh"], res.get("title_zh", ""))
        generate.write_digest(site, summary_slug(meta["url"]), res["html"], force_digest)
        done += 1
        print(f"  generated: {title} ({_pool_status(futures)})", flush=True)
        return True

    def _drain_completed(futures, *, wait_for_next=False):
        nonlocal done
        if not futures:
            return futures
        if wait_for_next:
            from concurrent.futures import FIRST_COMPLETED, wait

            completed, pending = wait(futures, return_when=FIRST_COMPLETED)
        else:
            completed = {fut for fut in futures if fut.done()}
            pending = futures - completed
        for fut in completed:
            _apply(*fut.result(), pending)
        return pending

    print(
        f"Processing {total} article(s): extracting serially, "
        f"generating as each extract finishes (jobs={jobs}).",
        flush=True,
    )
    done = 0
    submitted = 0
    filtered = 0

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = set()
        for idx, art in enumerate(work, start=1):
            if idx > 1 and args.fetch_delay > 0:
                futures = _drain_completed(futures)
                time.sleep(args.fetch_delay)
            title = art.get("title") or art.get("url")
            print(f"  extracting {idx}/{total}: {title}", flush=True)
            try:
                extracted = extract(art["url"])
                resolved_title = art.get("title") or extracted.get("title") or ""
                if (
                    extracted.get("title")
                    and any("\u4e00" <= ch <= "\u9fff" for ch in resolved_title)
                    and not any("\u4e00" <= ch <= "\u9fff" for ch in extracted["title"])
                ):
                    resolved_title = extracted["title"]
                resolved_date = art.get("date") or extracted.get("date") or ""
                if extracted.get("date") and has_exact_day(extracted["date"]) and not has_exact_day(resolved_date):
                    resolved_date = extracted["date"]
                if min_date is not None and has_exact_day(resolved_date):
                    parsed_resolved = parse_date(resolved_date)
                    if parsed_resolved is not None and parsed_resolved < min_date:
                        filtered += 1
                        print(f"  skipped {idx}/{total} (before {min_date.isoformat()}): {title} [{resolved_date}]", flush=True)
                        futures = _drain_completed(futures)
                        continue
                meta = {
                    **art,
                    "title": resolved_title,
                    "date": resolved_date,
                    "article_text": extracted["article_text"],
                    "article_images": extracted.get("article_images", []),
                    "source_hash": extracted["source_hash"],
                }
                futures.add(pool.submit(_generate, meta))
                submitted += 1
                print(f"  queued {idx}/{total}: {title} ({_pool_status(futures)})", flush=True)
            except Exception as exc:
                print(f"  extract skipped {idx}/{total} {art.get('url')}: {exc} ({_pool_status(futures)})", flush=True)
            futures = _drain_completed(futures)

        while futures:
            futures = _drain_completed(futures, wait_for_next=True)

    render(site, state)
    print(f"Done. {done}/{total - filtered} generated (jobs={jobs}). Open site/index.html.")
    return done, filtered


def missing_digest_records(records, site, source_ids=None):
    allowed_sources = set(source_ids) if source_ids else None
    return [
        r for r in records
        if r.get("url")
        and (allowed_sources is None or str(r.get("source", "")) in allowed_sources)
        and not (site / "summaries" / f"{summary_slug(str(r['url']))}.html").exists()
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Discover -> generate (summary + digest/translation) -> render the site.")
    parser.add_argument("--sources", default=None, help="逗号分隔的来源 id，默认全部。")
    parser.add_argument("--since", type=parse_since, default=DEFAULT_SINCE, help="最早文章日期，YYYY-MM-DD（默认 2026-01-01）。")
    parser.add_argument("--discover-only", action="store_true", help="只做发现（步骤一），列出发现到的文章，不生成、不渲染。")
    parser.add_argument("--url", default=None, help="只对这一篇文章生成摘要、总结和译文（步骤二，单篇测试，覆盖已有页面）。")
    parser.add_argument("--missing-digests", action="store_true", help="只为 articles.json 中缺独立总结页的文章补生成（默认刷新已自动执行）。")
    parser.add_argument("--regenerate-all", action="store_true", help="对 articles.json 中所有文章重新抓取正文并重生成摘要+总结与译文（强制覆盖已有页面）。")
    parser.add_argument("--jobs", type=int, default=12, help="生成摘要+总结与译文的并发数（并行调用 Antigravity CLI，默认 12；1=一次只生成一篇；只受服务速率限制约束，瞬时错误自动重试）。")
    parser.add_argument("--fetch-delay", type=float, default=1.5, help="抓取文章正文之间的间隔秒数（默认 1.5，对来源站点友好；抓网页是串行的）。")
    parser.add_argument("--dry-run", action="store_true", help="不调用 Agent、不写文件。")
    args = parser.parse_args()

    state = default_state_path()
    site = default_site_dir()
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else list(SOURCES)

    if args.discover_only:
        articles, source_errors = discover(sources, args.since, state)
        existing = read_existing_urls(state)
        for err in source_errors:
            print(f"  source error: {err}")
        new = 0
        for art in articles:
            is_new = normalize_url(art["url"]) not in existing
            new += 1 if is_new else 0
            print(f"  [{'NEW' if is_new else '   '}] {art.get('date', '')} | {art.get('source', '')} | {art.get('title', '')}")
        print(f"Total discovered {len(articles)}, {new} new.")
        return 1 if source_errors else 0

    if args.url:
        try:
            meta = extract(args.url)
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"refresh.py: extract failed: {exc}", file=sys.stderr)
            return 1
        if not meta.get("article_text"):
            print(f"refresh.py: no article text for {args.url}", file=sys.stderr)
            return 1
        if args.dry_run:
            print(generate.build_prompt(meta))
            return 0
        try:
            wrote = process(meta, site, state, force=True)
        except Exception as exc:
            print(f"refresh.py: {exc}", file=sys.stderr)
            return 1
        render(site, state)
        print(f"Done: {meta['title']} (digest {'written' if wrote else 'skipped'}). Open site/index.html.")
        return 0

    if args.missing_digests:
        records = load_articles(state)
        work = missing_digest_records(records, site, sources)
        print(f"{len(work)} article(s) missing a digest page; regenerating summaries and digest pages.")
        if args.dry_run:
            for r in work:
                print(f"  would regenerate: {r.get('date', '')} | {r.get('source', '')} | {r.get('title', '')}")
            return 0
        if not work:
            render(site, state)
            print("All articles already have a digest page.")
            return 0
        done, _ = process_batch(work, args, state, site, force_digest=True)
        return 0 if done == len(work) else 1

    if args.regenerate_all:
        records = load_articles(state)
        work = [r for r in records if r.get("url")]
        print(f"{len(work)} article(s) to regenerate (re-extract + re-generate, force overwrite).")
        if args.dry_run:
            for r in work:
                print(f"  would regenerate: {r.get('date', '')} | {r.get('source', '')} | {r.get('title', '')}")
            return 0
        if not work:
            render(site, state)
            print("No articles to regenerate.")
            return 0
        done, _ = process_batch(work, args, state, site, force_digest=True)
        return 0 if done == len(work) else 1

    print("Discovering new AI research articles...")
    articles, source_errors = discover(sources, args.since, state)
    for err in source_errors:
        print(f"  source error: {err}")
    records = load_articles(state)
    missing_digests = missing_digest_records(records, site, sources)
    existing = {normalize_url(str(r.get("url", ""))) for r in records if r.get("url")}
    new_articles = [a for a in articles if normalize_url(a["url"]) not in existing]
    print(
        f"Discovered {len(articles)}, {len(new_articles)} new; "
        f"{len(missing_digests)} missing digest page(s) to regenerate with summaries."
    )

    if args.dry_run:
        for art in missing_digests:
            print(f"  would regenerate missing digest: {art.get('date', '')} | {art.get('source', '')} | {art.get('title', '')}")
        for art in new_articles:
            print(f"  would process: {art.get('date', '')} | {art.get('source', '')} | {art.get('title', '')}")
        return 1 if source_errors else 0

    done = 0
    filtered = 0
    if missing_digests:
        missing_done, _ = process_batch(missing_digests, args, state, site, force_digest=True)
        done += missing_done

    if new_articles:
        new_done, new_filtered = process_batch(new_articles, args, state, site, force_digest=False, min_date=args.since)
        done += new_done
        filtered += new_filtered

    expected = len(missing_digests) + len(new_articles) - filtered
    if done != expected:
        print(f"Refresh incomplete: {done}/{expected} article(s) generated.", file=sys.stderr)
        return 1

    if source_errors:
        print(f"Refresh incomplete: discovery failed for {len(source_errors)} source(s).", file=sys.stderr)
        return 1

    if expected == 0:
        render(site, state)
        print("No new articles. Rendered site/index.html.")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
