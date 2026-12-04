"""Pure filtering/ranking helpers, testable without Chroma or model downloads."""
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo
from person_lookup import contains_name, name_aliases

TZ = ZoneInfo('America/New_York')


def named_person(question, record):
    if record.get('type') != 'person':
        return False
    return contains_name(question, record.get('name', ''))


def event_window(question, now=None):
    """Explicit supported relative windows; dates are interpreted in PSU's timezone."""
    q = question.casefold()
    if not re.search(r'\b(events?|seminars?|workshops?)\b', q):
        return None
    today = (now or datetime.now(TZ)).astimezone(TZ).date()
    if 'next week' in q:
        start = today + timedelta(days=7-today.weekday())
        return start, start + timedelta(days=7)
    if 'this week' in q:
        return today - timedelta(days=today.weekday()), today + timedelta(days=7-today.weekday())
    if 'tomorrow' in q:
        return today + timedelta(days=1), today + timedelta(days=2)
    if 'today' in q:
        return today, today + timedelta(days=1)
    if 'upcoming' in q or 'current' in q:
        return today, today + timedelta(days=30)
    return None


def event_in_window(record, window):
    if record.get('type') != 'event' or str(record.get('status', '')).endswith(('EventCancelled', 'EventPostponed')):
        return False
    try:
        # Require explicit ISO year/month/day. Never infer a year from crawl time.
        value = record['start_at']
        if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}(?:T|$)', value):
            return False
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        day = parsed.astimezone(TZ).date() if parsed.tzinfo else parsed.date()
        return window[0] <= day < window[1]
    except (ValueError, TypeError, KeyError):
        return False


def filter_corpus(corpus, window):
    if window is None:
        return corpus
    indices = [i for i, m in enumerate(corpus['metadatas'])
               if event_in_window(json.loads(m.get('record_json', '{}')), window)]
    return {k: [values[i] for i in indices] for k, values in corpus.items()
            if k in ('ids', 'documents', 'metadatas')}


def choose_results(results, top_k):
    results.sort(key=lambda r: (not r.get('exact_name_match', False), -r['fusion_score'], r['passage_id']))
    selected, seen = [], set()
    for result in results:
        # Distinct sections of a program may be needed together; do not discard
        # every hit after the first passage from that page.
        key = result.get('entity_id') if result.get('record', {}).get('type') in ('person', 'organization', 'event') else result['passage_id']
        if key in seen:
            continue
        selected.append(result)
        seen.add(key)
        if len(selected) == top_k:
            break
    return selected


def direct_contact_reply(question, evidence):
    """Only narrow, unambiguous contact lookups bypass generation; otherwise None."""
    q = ' '.join(re.findall(r'\w+', question.casefold()))
    matches = []
    for n, item in enumerate(evidence, 1):
        r = item.get('record', {})
        if not named_person(question, r):
            continue
        names = '|'.join(re.escape(' '.join(alias)) for alias in sorted(name_aliases(r['name']), key=len, reverse=True))
        name = rf'(?:(?:dr|prof|professor) )?(?:{names})'
        field = r'(email(?: address)?|phone(?: number)?|contact(?: info| information| details)?)'
        pattern = rf'(?:(?:what is|what are|what s|give me|show me) )?{name}(?: s)? {field}'
        m = re.fullmatch(pattern, q)
        how = re.fullmatch(rf'how (?:can|do) i contact {name}', q)
        if m or how:
            matches.append((n, r, m.group(1) if m else 'contact'))
    identities = {r.get('profile_url') for _, r, _ in matches}
    # Same name, different people or contradictory snapshots => let the model clarify.
    values = {(tuple(r.get('emails', [])), tuple(r.get('phones', []))) for _, r, _ in matches}
    if len(identities) != 1 or len(values) != 1:
        return None
    n, r, field = matches[0]
    lines = []
    for key, label in [('emails', 'Email'), ('phones', 'Phone')]:
        if field.startswith('email') and key != 'emails' or field.startswith('phone') and key != 'phones':
            continue
        value = ', '.join(r.get(key, []))
        lines.append(f"{r['name']} — {label}: {value or 'not listed in the retrieved record'} [{n}].")
    return ' '.join(lines)
