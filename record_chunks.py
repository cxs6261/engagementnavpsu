"""Structured chunks compatible with the existing Chroma index schema."""
import hashlib
import json


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def structured_chunks(page, size, overlap):
    url, title = page['url'], page['title']
    result = []
    def add(text, entity, kind, record=None, heading=''):
        result.append({'chunk_id': digest(url + entity + kind + heading + text),
            'document_id': digest(url + entity), 'entity_id': entity,
            'content_hash': digest(text), 'text': text, 'url': url, 'title': title,
            'sources': [{'url': url, 'title': title}], 'content_type': kind,
            'heading': heading, 'scraped_at': page.get('scraped_at'),
            'record': record or {}, 'word_count': len(text.split())})
    for record in page.get('records', []):
        kind = record['type']
        entity = record.get('profile_url') or record.get('source_url', url) + '#' + record['name'] + '#' + str(record.get('start_at', ''))
        if kind in ('person', 'organization'):
            text = '\n'.join([f"{kind.title()}: {record['name']}",
                'Email: ' + (', '.join(record['emails']) or 'Not listed'),
                'Phone: ' + (', '.join(record['phones']) or 'Not listed'),
                'Profile: ' + record['profile_url']])
            add(text, entity, kind, record)
            # The complete contact record is stored independently of long details.
            detail = record.get('details', '').split()
            for start in range(0, len(detail), size - overlap):
                add(f"{kind.title()}: {record['name']}\n" + ' '.join(detail[start:start+size]),
                    entity, kind + '_details', record, f'details-{start}')
        elif kind == 'event':
            text = 'Event: ' + record['name'] + '\n' + json.dumps(record, ensure_ascii=False)
            add(text, entity, 'event', record)
    # Retain every section even when structured extraction is incomplete.
    for n, section in enumerate(page.get('sections') or [{'heading': title, 'text': page['content']}]):
        words = section['text'].split()
        for start in range(0, len(words), size - overlap):
            text = f"Page: {title}\nSection: {section['heading']}\n" + ' '.join(words[start:start+size])
            add(text, url, page.get('page_type', 'page'), heading=f'{n}:{section["heading"]}:{start}')
            if start + size >= len(words):
                break
    # Repeated identical blocks may occur in responsive layouts.
    return list({c['chunk_id']: c for c in result}.values())
