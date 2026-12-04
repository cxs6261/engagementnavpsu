"""Refresh selected public PSU pages into a copy of the FULL original scrape.

Example: python refresh_selected.py --input multi_seed_scrape_data.json \
    --output refreshed_scrape.json --seeds quality_seeds.json

This maintenance command never modifies the input or a vector index. It follows
no links, uses the existing structured extractor/robots checks, and publishes the
merged output only when every seed succeeds. Review and index that full output
separately. HTTP connect/read timeouts are bounded; they are not total job limits.
"""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    import requests
except ImportError:
    requests = None

ROOT = Path(__file__).resolve().parent
REQUEST_ERROR = requests.RequestException if requests else OSError


def normalize_url(url):
    """Same tracking cleanup as the scraper; identity query fields survive."""
    p = urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        return None
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in ('fbclid', 'gclid')]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', urlencode(sorted(query)), ''))


def load_crawler():
    if requests is None:
        raise ImportError('Refresh requires requests and beautifulsoup4: python -m pip install requests beautifulsoup4')
    try:
        import bs4  # Keep pure validation and merge helpers usable without scraper dependencies.
    except ImportError as error:
        raise ImportError('Refresh requires beautifulsoup4: python -m pip install requests beautifulsoup4') from error
    spec = importlib.util.spec_from_file_location('_quality_crawler', ROOT / 'web-scraper.py')
    crawler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(crawler)
    return crawler


class BoundedSession(requests.Session if requests else object):
    def __init__(self, timeout, progress=print):
        if requests is None:
            raise ImportError('Refresh requires requests: python -m pip install requests beautifulsoup4')
        super().__init__()
        self.refresh_timeout = timeout
        self.progress = progress

    def get(self, url, **kwargs):
        kwargs['timeout'] = (min(5.0, self.refresh_timeout), self.refresh_timeout)
        self.progress(f'  GET {url}', flush=True)
        response = super().get(url, **kwargs)
        self.progress(f'  HTTP {response.status_code}', flush=True)
        return response


def validate_pages(pages, label='Input'):
    if not isinstance(pages, list) or not pages:
        raise ValueError(f'{label} must be a nonempty JSON array of complete scraped pages, not chunks or a crawl report.')
    seen = set()
    for number, page in enumerate(pages, 1):
        if not isinstance(page, dict):
            raise ValueError(f'{label} page {number} must be an object.')
        for field in ('url', 'title', 'content'):
            if not isinstance(page.get(field), str) or not page[field].strip():
                raise ValueError(f'{label} page {number} needs a nonempty {field}; supply the FULL scrape JSON.')
        url = normalize_url(page['url'])
        if not url or url in seen:
            raise ValueError(f'{label} page {number} has an invalid or duplicate URL: {page["url"]}')
        seen.add(url)
        if 'requested_url' in page and (not isinstance(page['requested_url'], str)
                                       or not normalize_url(page['requested_url'])):
            raise ValueError(f'{label} page {number} has an invalid requested_url.')
        if 'sections' in page and (not isinstance(page['sections'], list) or any(
                not isinstance(s, dict) or not all(isinstance(s.get(k), str) for k in ('heading', 'text'))
                for s in page['sections'])):
            raise ValueError(f'{label} page {number} has invalid sections.')
        if 'records' in page and (not isinstance(page['records'], list) or any(
                not isinstance(r, dict) or not isinstance(r.get('type'), str)
                or not isinstance(r.get('name'), str) for r in page['records'])):
            raise ValueError(f'{label} page {number} has invalid records.')
        for record in page.get('records', []):
            if not record['name'].strip():
                raise ValueError(f'{label} page {number} has an unnamed record.')
            if record['type'] in ('person', 'organization') and (not isinstance(record.get('profile_url'), str)
                    or not normalize_url(record['profile_url'])
                    or any(not isinstance(record.get(k), list) or not all(isinstance(v, str) for v in record[k])
                           for k in ('emails', 'phones'))):
                raise ValueError(f'{label} page {number} has an invalid contact record.')
    return pages


def validate_seeds(seeds):
    if not isinstance(seeds, list) or not seeds or not all(isinstance(u, str) for u in seeds):
        raise ValueError('Seeds must be a nonempty JSON array of public PSU page URLs.')
    result = []
    for raw in seeds:
        url = normalize_url(raw)
        host = urlsplit(url or '').hostname or ''
        if not url or not (host == 'psu.edu' or host.endswith('.psu.edu')):
            raise ValueError(f'Seed must be a public PSU HTTP(S) URL: {raw}')
        if host.removeprefix('www.') == 'discover.psu.edu':
            raise ValueError('This bounded refresh excludes Discover; use its separate rendered crawler.')
        if url not in result:
            result.append(url)
    return result


def merge_pages(original, fresh):
    """Replace requested/final URL aliases; retain all other page objects intact."""
    replacements = {}
    for page in fresh:
        for key in (page['url'], page.get('requested_url', page['url'])):
            key = normalize_url(key)
            previous = replacements.get(key)
            if previous and previous['url'] != page['url']:
                raise ValueError(f'Ambiguous refresh redirects for {key}.')
            replacements[key] = page
    merged, emitted = [], set()
    for page in original + fresh:
        replacement = (replacements.get(normalize_url(page['url']))
                       or replacements.get(normalize_url(page.get('requested_url', ''))) or page)
        key = normalize_url(replacement['url'])
        if key not in emitted:
            merged.append(replacement)
            emitted.add(key)
    return validate_pages(merged, 'Merged output')


def refresh_selected(original, seeds, *, timeout=20.0, delay=0.25, session=None, report=None, progress=print):
    validate_pages(original)
    seeds = validate_seeds(seeds)
    if not math.isfinite(timeout) or timeout <= 0 or not math.isfinite(delay) or delay < 0:
        raise ValueError('Require a finite positive timeout and finite nonnegative delay.')
    crawler = load_crawler()
    report = report if report is not None else {}
    report.update({'status': 'incomplete', 'input_pages': len(original), 'requested': seeds, 'results': []})
    own_session = session is None
    session = session or BoundedSession(timeout, progress)
    fresh = []
    try:
        for number, seed in enumerate(seeds, 1):
            progress(f'[{number}/{len(seeds)}] Refreshing {seed}', flush=True)
            detail = {}
            pages = crawler.crawl_multiple_seeds([seed], max_pages=1, max_depth=0,
                delay=delay, session=session, report=detail)
            report['results'].append({'seed': seed, **detail})
            if (any(detail.get(k) for k in ('failed', 'blocked', 'removed', 'remaining'))
                    or len(pages) != 1 or normalize_url(pages[0].get('requested_url', '')) != seed):
                reasons = '; '.join(f'{key}: {detail[key]}' for key in ('failed', 'blocked', 'removed') if detail.get(key))
                raise ValueError(f'Incomplete refresh for {seed}: {reasons or "no complete HTML page extracted"}. '
                                 'Inspect the refresh report; use a smaller --seeds file to retry selected pages. '
                                 'No merged output was published.')
            page = pages[0]
            validate_pages([page], 'Fetched')
            if re.search(r'\b(?:access denied|page not found|service unavailable|temporarily unavailable|'
                         r'internal server error|verify you are human)\b', page['title'], re.I):
                raise ValueError(f'Error/challenge page returned HTTP 200 at {seed}; refusing replacement.')
            if not any(s['text'].strip() for s in page.get('sections', [])) and not page.get('records'):
                raise ValueError(f'No extracted body or records at {seed}; refusing a title-only replacement.')
            if crawler.is_profile(seed) and not any(r.get('type') == 'person' and r.get('name', '').strip()
                    and normalize_url(r.get('profile_url', '')) == normalize_url(page['url'])
                    for r in page.get('records', [])):
                raise ValueError(f'No structured person record at {seed}; inspect the profile HTML/extractor before indexing.')
            fresh.append(page)
            people = sum(r.get('type') == 'person' for r in page.get('records', []))
            progress(f'  Extracted {len(page["content"])} characters; {people} person records', flush=True)
        merged = merge_pages(original, fresh)
        report.update({'status': 'complete', 'refreshed_pages': len(fresh), 'output_pages': len(merged)})
        return merged
    finally:
        if own_session:
            session.close()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                prefix=path.name + '.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def refresh_files(input_path, output_path, seeds_path, *, report_path=None, **kwargs):
    input_path, output_path, seeds_path = map(Path, (input_path, output_path, seeds_path))
    report_path = Path(report_path) if report_path else output_path.with_suffix('.refresh-report.json')
    paths = [p.resolve() for p in (input_path, output_path, seeds_path, report_path)]
    if len(set(paths)) != len(paths):
        raise ValueError('Input, output, seeds, and report paths must all differ; keep the FULL original scrape.')
    report = {'status': 'incomplete', 'input': str(input_path), 'output': str(output_path)}
    try:
        original = json.loads(input_path.read_text(encoding='utf-8-sig'))
        seeds = json.loads(seeds_path.read_text(encoding='utf-8-sig'))
        merged = refresh_selected(original, seeds, report=report, **kwargs)
    except (OSError, ValueError, ImportError, REQUEST_ERROR) as error:
        report.update({'status': 'failed', 'error': str(error)})
        atomic_json(report_path, report)
        raise
    atomic_json(output_path, merged)
    atomic_json(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path, help='FULL original scrape; never a partial scrape or chunks.json')
    parser.add_argument('--output', required=True, type=Path, help='New merged full scrape')
    parser.add_argument('--seeds', type=Path, default=ROOT / 'quality_seeds.json')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--timeout', type=float, default=20, help='Per HTTP read timeout in seconds; connect timeout is at most 5s')
    parser.add_argument('--delay', type=float, default=0.25)
    args = parser.parse_args()
    try:
        report = refresh_files(args.input, args.output, args.seeds, report_path=args.report,
            timeout=args.timeout, delay=args.delay)
    except (OSError, ValueError, ImportError, REQUEST_ERROR) as error:
        parser.exit(1, f'Error: {error}\nThe original input and vector index are unchanged.\n')
    print(f'Saved {report["output_pages"]} total pages to {args.output}; refreshed {report["refreshed_pages"]} selected pages.')
    print('Review the merged scrape, then prepare chunks and build a separate test index. No index was changed.')


if __name__ == '__main__':
    main()
