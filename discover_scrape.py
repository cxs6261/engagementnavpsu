"""Public Discover pages rendered with Playwright; no login or private API access.

Install: pip install playwright && python -m playwright install chromium
"""
import html
import re
from urllib.parse import urlsplit

HOSTS = {'discover.psu.edu', 'www.discover.psu.edu'}


def is_discover(url):
    return urlsplit(url).hostname in HOSTS


def public_discover_url(url):
    p = urlsplit(url)
    return p.scheme in ('http', 'https') and p.hostname in HOSTS and bool(
        re.fullmatch(r'/(?:organizations|events|organization/[^/]+|event/[^/]+)?/?', p.path))


def detail_links(hrefs):
    # Used to retain links when pagination replaces the preceding result page.
    return sorted({u for u in hrefs if public_discover_url(u)
                   and re.match(r'^/(organization|event)/', urlsplit(u).path)})


def render_discover(url, *, max_batches=25, timeout=45000):
    if not public_discover_url(url):
        raise ValueError('Unsupported or nonpublic Discover route')
    if max_batches < 1:
        raise ValueError('max_batches must be positive')
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise ValueError('Discover requires playwright and Chromium: pip install playwright; python -m playwright install chromium') from e
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(timeout)
                # Redirects are already resolved/robots-checked by the HTTP crawler.
                # Disallow a browser navigation away from this exact public page.
                def route_request(route):
                    request = route.request
                    if request.is_navigation_request() and request.frame == page.main_frame:
                        from structured_scrape import normalize_url
                        if normalize_url(request.url) != normalize_url(url):
                            route.abort()
                            return
                    route.continue_()
                page.route('**/*', route_request)
                response = page.goto(url, wait_until='domcontentloaded')
                if response and response.status >= 400:
                    raise ValueError(f'Discover browser returned HTTP {response.status}')
                path = urlsplit(url).path.rstrip('/')
                listing = path in ('/organizations', '/events')
                if listing:
                    page.wait_for_function('''() => document.querySelector('a[href*="/organization/"], a[href*="/event/"]') || /no (?:organizations|events|results) (?:found|available)/i.test(document.body.innerText)''')
                elif path.startswith('/organization/'):
                    page.wait_for_function('''() => document.querySelector('h1') && /Contact Information|About/i.test(document.body.innerText)''')
                elif path.startswith('/event/'):
                    page.wait_for_function('''() => document.querySelector('h1') && /Date and Time|Location/i.test(document.body.innerText)''')
                else:
                    page.wait_for_selector('a[href*="/organizations"], a[href*="/events"]')
                hrefs = set()
                for batch in range(max_batches):
                    hrefs.update(page.locator('a[href]').evaluate_all('(els) => els.map(a => a.href)'))
                    if not listing:
                        break
                    more = page.get_by_role('button', name=re.compile(r'^(?:load more(?: (?:organizations|events))?|show more|next(?: page)?)$', re.I))
                    button = next((more.nth(i) for i in range(more.count()) if more.nth(i).is_visible() and more.nth(i).is_enabled()), None)
                    if button is None:
                        break
                    if batch == max_batches - 1:
                        raise ValueError('Discover listing reached max_batches with more results; increase --discover-max-batches')
                    before = detail_links(hrefs)
                    button.click()
                    page.wait_for_function('''(before) => Array.from(document.querySelectorAll('a[href]')).some(a => /\\/(organization|event)\\//.test(a.pathname) && !before.includes(a.href))''', arg=before)
                markup = page.content()
                # Links from earlier result pages remain discoverable, without mixing
                # their text into the last rendered page's extraction.
                extra = ''.join('<a href="' + html.escape(u, quote=True) + '"></a>' for u in detail_links(hrefs))
                return markup.replace('</body>', '<nav>' + extra + '</nav></body>')
            finally:
                browser.close()
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f'Discover rendering failed for {url}: {e}') from e
