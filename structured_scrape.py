"""HTML extraction without losing contact ownership or heading boundaries.

No inferred emails, dates, or ownership. Unknown templates retain section text.
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode, unquote
from bs4 import BeautifulSoup, NavigableString, Comment

EMAIL = re.compile(r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?:\s*(?:ext\.?|x)\s*\d+)?", re.I)
PROFILE = re.compile(r'directory-detail[^/]*\.aspx$', re.I)


def normalize_url(url, base=''):
    p = urlsplit(urljoin(base, url))
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        return None
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in ('fbclid', 'gclid')]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', urlencode(sorted(query)), ''))


def is_profile(url):
    return bool(PROFILE.search(urlsplit(url).path))


def contact_values(node):
    text = node.get_text(' ', strip=True)
    emails = EMAIL.findall(text)
    phones = PHONE.findall(text)
    for a in node.select('a[href]'):
        href = unquote(a['href'])
        if href.lower().startswith('mailto:'):
            emails += EMAIL.findall(href[7:].split('?')[0])
        elif href.lower().startswith('tel:'):
            value = href[4:].split('?')[0].strip()
            if re.fullmatch(r'[+\d(). x;-]+', value, re.I):
                phones.append(value)
    return {'emails': sorted(set(emails)), 'phones': sorted(set(phones))}


def sections_for(root, base_url):
    """Walk text nodes once, retaining headings, tables, and link destinations."""
    sections, lines, heading = [], [], 'Overview'
    def flush():
        if lines:
            sections.append({'heading': heading, 'text': '\n'.join(lines)})
            lines.clear()
    for node in root.descendants:
        if isinstance(node, Comment):
            continue
        if node.find_parent('table'):
            continue
        if getattr(node, 'name', None) == 'table':
            flush()
            headers = [c.get_text(' ', strip=True) for c in node.select('tr th')]
            for row in node.select('tr'):
                cells = row.find_all('td', recursive=False)
                if not cells:
                    continue
                values = [c.get_text(' ', strip=True) for c in cells]
                row_text = '; '.join(f'{headers[i]}: {v}' if len(headers) == len(values) else v
                                     for i, v in enumerate(values))
                sections.append({'heading': heading + ' — table', 'text': row_text})
            continue
        if getattr(node, 'name', None) in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            flush()
            heading = node.get_text(' ', strip=True)
        elif isinstance(node, NavigableString):
            if node.parent.name in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6') or node.find_parent(['h1','h2','h3','h4','h5','h6']):
                continue
            value = ' '.join(str(node).split())
            if value:
                lines.append(value)
        if getattr(node, 'name', None) == 'a':
            href = node.get('href', '')
            if href.startswith(('mailto:', 'tel:')):
                lines.append(unquote(href.split(':', 1)[1].split('?')[0]))
            elif normalize_url(href, base_url):
                lines.append('Link: ' + normalize_url(href, base_url))
    flush()
    return sections


def json_objects(value):
    if isinstance(value, list):
        for item in value:
            yield from json_objects(item)
    elif isinstance(value, dict):
        yield value
        for item in value.values():
            if isinstance(item, (dict, list)):
                yield from json_objects(item)


def extract_page(html, url, fetched_at=None):
    soup = BeautifulSoup(html, 'html.parser')
    title = (soup.title.get_text(' ', strip=True) if soup.title else '') or url
    links = sorted({u for a in soup.select('a[href]') if (u := normalize_url(a['href'], url))})
    events = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            objects = json_objects(json.loads(script.string or script.get_text()))
            for obj in objects:
                kinds = obj.get('@type', [])
                if 'Event' not in ([kinds] if isinstance(kinds, str) else kinds):
                    continue
                if not isinstance(obj.get('name'), str):
                    continue
                event_url = obj.get('url') if isinstance(obj.get('url'), str) else url
                events.append({'type': 'event', 'name': obj['name'],
                    'start_at': obj.get('startDate'), 'end_at': obj.get('endDate'),
                    'status': obj.get('eventStatus'), 'location': obj.get('location'),
                    'description': obj.get('description', ''),
                    'source_url': normalize_url(event_url, url) or url})
        except (ValueError, TypeError):
            continue
    for node in soup.select('nav, header, footer, #footer, .site-footer, script, style, noscript, template, [role="navigation"]'):
        node.decompose()
    root = soup.select_one('main, [role="main"], #main-content, #mainContent') or soup.body or soup
    records = []
    # Listing cards: require an actual profile link and a bounded DOM container
    # with contacts for only that profile. Never associate an entire directory.
    for a in root.select('a[href]'):
        profile = normalize_url(a['href'], url)
        name = a.get_text(' ', strip=True)
        if not profile or not is_profile(profile) or not name:
            continue
        for container in a.parents:
            if container is root or container.name in ('body', 'html'):
                break
            identities = {normalize_url(x['href'], url) for x in container.select('a[href]')
                          if is_profile(normalize_url(x['href'], url) or '')}
            if len(identities) > 1:
                break
            values = contact_values(container)
            if values['emails'] or values['phones']:
                records.append({'type': 'person', 'name': name, **values,
                    'source_url': url, 'profile_url': profile,
                    'details': container.get_text(' ', strip=True)})
                break
    # Single-person profiles: use explicit identity markup or the photo's alt.
    # Keep affiliations/office/research verbatim in sections rather than guess fields.
    if is_profile(url):
        name_node = root.select_one('[itemprop="name"], .person-name, .profile-name')
        photo = root.find('img', alt=re.compile(r'^Photo of\s+', re.I))
        name = name_node.get_text(' ', strip=True) if name_node else (
            re.sub(r'^Photo of\s+', '', photo['alt'], flags=re.I).strip() if photo else None)
        if name:
            # Only contacts near the identity; avoid publication coauthors.
            identity = name_node or photo
            for container in identity.parents:
                values = contact_values(container)
                if values['emails'] or values['phones']:
                    if len(values['emails']) <= 1:
                        records.append({'type': 'person', 'name': name, **values,
                            'source_url': url, 'profile_url': url,
                            'details': container.get_text(' ', strip=True)[:1500]})
                    break
                if container is root:
                    break
    sections = sections_for(root, url)
    content = '\n\n'.join(s['heading'] + '\n' + s['text'] for s in sections)
    # Do not silently label unparsed event dates as current.
    path = urlsplit(url).path.lower()
    page_type = 'event_page' if '/events/' in path or '/event/' in path else ('program' if 'program' in path else 'page')
    if page_type == 'event_page' and not events and not re.search(r'/(?:index\.aspx)?$', path):
        date_node = root.select_one('time[datetime], [itemprop="startDate"]')
        raw_date = (date_node.get('datetime') or date_node.get('content') or date_node.get_text(' ', strip=True)) if date_node else None
        labelled = re.search(r'(?:Date|When)\s*:\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4})', root.get_text(' ', strip=True), re.I)
        raw_date = raw_date or (labelled.group(1) if labelled else None)
        if urlsplit(url).hostname in ('discover.psu.edu', 'www.discover.psu.edu'):
            date_text = '\n'.join(s['text'] for s in sections if s['heading'].strip().casefold() == 'date and time')
            explicit = re.search(r'([A-Za-z]+\s+\d{1,2},?\s+\d{4})', date_text)
            raw_date = raw_date or (explicit.group(1) if explicit else None)
        start_at = None
        if raw_date:
            try:
                start_at = datetime.fromisoformat(raw_date.replace('Z', '+00:00')).isoformat() if 'T' in raw_date else datetime.strptime(raw_date, '%Y-%m-%d').date().isoformat()
            except ValueError:
                for fmt in ('%B %d %Y', '%b %d %Y'):
                    try:
                        start_at = datetime.strptime(raw_date.replace(',', ''), fmt).date().isoformat()
                        break
                    except ValueError:
                        pass
        if start_at:
            event_title = root.find(['h1', 'h2'])
            events.append({'type': 'event', 'name': event_title.get_text(' ', strip=True) if event_title else title,
                'start_at': start_at, 'end_at': None, 'date_text': raw_date,
                'source_url': url, 'description': content, 'status': None})
    if urlsplit(url).hostname in ('discover.psu.edu', 'www.discover.psu.edu') and path.startswith('/organization/'):
        page_type = 'organization'
        name_node = root.find('h1')
        if name_node:
            # Only the labelled organization contact section owns these fields.
            # Emails in About/officer biographies stay in their original sections.
            contact_text = '\n'.join(s['text'] for s in sections
                                     if s['heading'].strip().casefold() == 'contact information')
            records.append({'type': 'organization', 'name': name_node.get_text(' ', strip=True),
                'emails': sorted(set(EMAIL.findall(contact_text))),
                'phones': sorted(set(PHONE.findall(contact_text))),
                'source_url': url, 'profile_url': url, 'details': contact_text})
    unique = {(r['profile_url'], r['name']): r for r in records}
    return {'url': url, 'title': title, 'content': content or title, 'links': links,
            'sections': sections, 'records': list(unique.values()) + events,
            'page_type': page_type, 'extraction_version': 2,
            'scraped_at': fetched_at or datetime.now(timezone.utc).isoformat(),
            'warnings': (['No structured event date; current-event filtering will exclude this page.']
                         if page_type == 'event_page' and not events else [])}
