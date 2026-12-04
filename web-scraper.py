"""Crawl explicit PSU hosts; preserve structured contacts, sections and provenance."""
import argparse
from collections import deque
import json
from pathlib import Path
import time
import threading
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from structured_scrape import extract_page, normalize_url, is_profile
from discover_scrape import is_discover, public_discover_url, render_discover

SEEDS = [
    'https://discover.psu.edu/',
    'https://discover.psu.edu/organizations',
    'https://discover.psu.edu/events',
    'https://www.engr.psu.edu/directory/index.aspx',
    'https://www.me.psu.edu/department/faculty-staff-list.aspx',
    'https://engr.psu.edu/events/index.aspx',
    'https://www.engr.psu.edu/graduate-programs/program-portfolio.aspx',
    'https://www.engr.psu.edu/partnership-opportunities/index.aspx',
    'https://career.engr.psu.edu/index.aspx',
    'https://www.engr.psu.edu/academics/organizations.aspx',
    'https://lf.psu.edu/sponsors/sponsor-a-project/',
    'https://www.engr.psu.edu/research/index.aspx',
    'https://www.me.psu.edu/industry/index.aspx',
]
UA = 'PSU-Engineering-Navigator/2.0'
IGNORE = {'.pdf', '.jpg', '.jpeg', '.png', '.gif', '.mp4', '.zip', '.docx', '.css', '.js', '.svg', '.ico'}


def crawl_multiple_seeds(seed_urls, max_pages=300, *, max_depth=2, delay=1.0, report=None, session=None, renderer=None, discover_max_batches=25):
    if max_pages < 1 or delay < 0 or max_depth < 0:
        raise ValueError('max_pages must be positive and delay nonnegative')
    session = session or requests.Session()
    session.headers.update({'User-Agent': UA})
    retry = Retry(total=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
    session.mount('https://', HTTPAdapter(max_retries=retry))
    seeds = list(dict.fromkeys(normalize_url(u) for u in seed_urls))
    if not seeds or None in seeds:
        raise ValueError('Seeds must be HTTP(S) URLs')
    hosts = {urlsplit(u).netloc for u in seeds}
    hosts |= {h[4:] if h.startswith('www.') else 'www.' + h for h in list(hosts)}
    pending, queued, visited, data = deque((u, 0) for u in seeds), set(seeds), set(), []
    report = report if report is not None else {}
    report.update({'fetched': [], 'failed': [], 'blocked': [], 'removed': []})
    crawl_started = time.monotonic()
    print(f'Starting crawl: {len(seeds)} seeds | page limit={max_pages} | depth={max_depth}', flush=True)
    print('The page limit is a cap, not the number of pages known in advance.', flush=True)
    robots = {}
    def allowed(url):
        p = urlsplit(url)
        origin = f'{p.scheme}://{p.netloc}'
        if origin not in robots:
            print(f'  Checking robots.txt: {origin}', flush=True)
            r = session.get(origin + '/robots.txt', timeout=20)
            if r.status_code in (404, 410):
                robots[origin] = None
            else:
                r.raise_for_status()
                parser = RobotFileParser()
                parser.parse(r.text.splitlines())
                robots[origin] = parser
        return robots[origin] is None or robots[origin].can_fetch(UA, url)
    while pending and len(visited) < max_pages:
        url, depth = pending.popleft()
        if url in visited:
            continue
        visited.add(url)
        page_started = time.monotonic()
        stage = ['checking robots.txt']
        stop_notice = threading.Event()
        def heartbeat():
            while not stop_notice.wait(10):
                print(f"  Still waiting: {stage[0]} | {time.monotonic() - page_started:.0f}s | {url}", flush=True)
        notice = threading.Thread(target=heartbeat, daemon=True)
        print(f"\n[{len(visited)}/{max_pages} max] depth={depth} | queued={len(pending)} | {url}", flush=True)
        notice.start()
        try:
            if not allowed(url):
                print('  BLOCKED by robots.txt', flush=True)
                report['blocked'].append(url)
                continue
            # Check redirect targets before fetching them.
            target = url
            for _ in range(6):
                stage[0] = 'HTTP request (including any retries)'
                print(f'  Fetching: {target}', flush=True)
                r = session.get(target, timeout=25, allow_redirects=False)
                print(f'  HTTP {r.status_code}', flush=True)
                if r.status_code not in (301, 302, 303, 307, 308):
                    break
                target = normalize_url(r.headers.get('Location', ''), target)
                if not target or urlsplit(target).netloc not in hosts or not allowed(target):
                    raise ValueError('Redirect outside allowed crawl scope')
                time.sleep(delay)
            else:
                raise ValueError('Too many redirects')
            if r.status_code in (404, 410):
                print('  SKIPPED: page removed', flush=True)
                report['removed'].append(url)
                continue
            r.raise_for_status()
            if 'text/html' not in r.headers.get('Content-Type', '').lower():
                print('  SKIPPED: non-HTML response', flush=True)
                continue
            html = r.text
            if is_discover(target):
                render = renderer or render_discover
                stage[0] = 'Discover browser rendering/pagination'
                print('  Rendering Discover in Chromium...', flush=True)
                html = render(target, max_batches=discover_max_batches)
            stage[0] = 'extracting HTML'
            page = extract_page(html, target)
            print(f"  Extracted: {len(page['content'])} characters | {len(page['records'])} records | {len(page['links'])} links", flush=True)
            if is_discover(target):
                page['rendered'] = True
            if page['content'].strip() or page['records']:
                page['requested_url'] = url
                data.append(page)
                report['fetched'].append(target)
            candidates = sorted(page['links'], key=lambda u: (not is_profile(u), '/events/' not in u, u))
            for link in candidates:
                if (depth < max_depth and urlsplit(link).netloc in hosts
                        and (not is_discover(link) or public_discover_url(link)) and link not in queued
                        and Path(urlsplit(link).path).suffix.lower() not in IGNORE):
                    pending.append((link, depth + 1))
                    queued.add(link)
        except (requests.RequestException, ValueError) as e:
            print(f'  FAILED: {e}', flush=True)
            report['failed'].append({'url': url, 'error': str(e)})
        finally:
            stop_notice.set()
            notice.join()
            print(f"  Page elapsed: {time.monotonic() - page_started:.1f}s | fetched={len(data)} | failed={len(report['failed'])} | blocked={len(report['blocked'])} | queued={len(pending)} | total elapsed={time.monotonic() - crawl_started:.0f}s", flush=True)
            time.sleep(delay)
    report['max_depth'] = max_depth
    report['remaining'] = len(pending)
    report['visited'] = len(visited)
    print(f'Crawl finished: visited={len(visited)} | fetched={len(data)} | remaining={len(pending)}', flush=True)
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seeds', type=Path, help='JSON array of seed URLs; hosts define crawl scope')
    p.add_argument('--max-pages', type=int, default=300)
    p.add_argument('--discover-max-batches', type=int, default=25)
    p.add_argument('--max-depth', type=int, default=2)
    p.add_argument('--delay', type=float, default=1.0)
    p.add_argument('--output', type=Path, default=Path('multi_seed_scrape_data.json'))
    p.add_argument('--report', type=Path, default=Path('crawl_report.json'))
    a = p.parse_args()
    seeds = json.loads(a.seeds.read_text()) if a.seeds else SEEDS
    report = {}
    pages = crawl_multiple_seeds(seeds, a.max_pages, max_depth=a.max_depth, delay=a.delay, report=report, discover_max_batches=a.discover_max_batches)
    a.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    # An incomplete snapshot must not replace the last good scrape/index.
    if report['failed'] or report['blocked'] or report['remaining'] or not pages:
        partial = a.output.with_suffix('.partial.json')
        partial.write_text(json.dumps(pages, indent=2) + '\n', encoding='utf-8')
        p.exit(1, f'Incomplete crawl; saved {partial} and {a.report}. Existing output unchanged.\n')
    a.output.write_text(json.dumps(pages, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Saved {len(pages)} pages to {a.output}')


if __name__ == '__main__':
    main()
