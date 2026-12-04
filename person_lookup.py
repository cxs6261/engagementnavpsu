"""Name normalization and profile replies built from retrieved records, not FAQs."""
import re


def tokens(text):
    return tuple(re.findall(r'\w+', str(text).casefold()))


def normalized_name(name):
    name = re.sub(r'^(?:(?:dr|prof|professor|mr|ms|mrs)\.?\s+)+', '', name.strip(), flags=re.I)
    # Directory names often use Last, First Middle.
    parts = [p.strip() for p in name.split(',')]
    credentials = {'ph', 'd', 'phd', 'pe', 'p', 'e', 'md', 'm', 'jr', 'sr'}
    while len(parts) > 1 and set(tokens(parts[-1])) <= credentials:
        parts.pop()
    name = ', '.join(parts)
    return (parts[1] + ' ' + parts[0]) if len(parts) > 1 and parts[1] else name


def name_aliases(name):
    ordinary = normalized_name(name)
    forward = tokens(ordinary)
    aliases = {forward, tokens(name)}
    if len(forward) > 2:
        aliases.add(tuple(w for w in forward if len(w) > 1))
        aliases.add((forward[0], forward[-1]))
    if len(forward) >= 2:
        aliases.add((forward[-1], forward[0]))
    return {a for a in aliases if len(a) >= 2}


def contains_name(question, name):
    query = tokens(question)
    return any(query[i:i + len(alias)] == alias
               for alias in name_aliases(name)
               for i in range(len(query) - len(alias) + 1))


def profile_subject(question):
    match = re.fullmatch(
        r"\s*(?:who\s+is|who['’]s|tell\s+me\s+about|what\s+can\s+you\s+tell\s+me\s+about|"
        r"give\s+me\s+(?:a\s+)?(?:bio|biography|profile)\s+(?:of|for))\s+(.+?)\s*[?.!]*\s*",
        question, re.I)
    return match.group(1).strip().rstrip('?.!').strip() if match else None


def profile_title_match(question, title):
    subject = profile_subject(question)
    if not subject:
        return False
    # Avoid treating an ordinary topic or role as a literal person's name.
    if set(tokens(subject)) & {'the', 'a', 'an', 'and', 'or', 'program', 'recruiting', 'capstone'}:
        return False
    return contains_name(title, subject)


def profile_request_matches(question, name):
    subject = profile_subject(question)
    return bool(subject and tokens(normalized_name(subject)) in name_aliases(name))


def enrich_person_evidence(question, evidence):
    rows = []
    for item in evidence:
        record = item.get('record', {})
        detail = record.get('details', '')
        if record.get('type') == 'person' and contains_name(question, record.get('name', '')) and isinstance(detail, str) and detail.strip():
            # Put biography before the contact card so the normal evidence budget
            # does not leave only email/phone fields in a general profile question.
            if detail not in item['text']:
                item = {**item, 'text': 'Profile details: ' + detail + '\n\n' + item['text']}
        rows.append(item)
    return rows


def _excerpt(text, limit=450):
    text = ' '.join(text.split())
    if len(text) <= limit:
        return text
    end = text.rfind(' ', 0, limit + 1)
    return text[:max(end, 0)].rstrip(' ,;:') + '…' if end > 0 else ''


def direct_profile_reply(question, evidence):
    matches = [(n, e) for n, e in enumerate(evidence, 1)
               if e.get('record', {}).get('type') == 'person'
               and profile_request_matches(question, e['record'].get('name', ''))]
    if not matches or any(e.get('ambiguous_contact') for _, e in matches):
        return None
    identities = {(e['record'].get('profile_url'), tuple(e['record'].get('emails', [])),
                   tuple(e['record'].get('phones', []))) for _, e in matches}
    if len(identities) != 1:
        return None
    n, item = max(matches, key=lambda pair: len(str(pair[1]['record'].get('details', ''))))
    record = item['record']
    detail = _excerpt(re.sub(r'\[\d+\]', '', str(record.get('details') or '')))
    name = record['name']
    if detail and tokens(detail) != tokens(name):
        # Quote the stored description instead of inventing a job title or bio.
        text = f'The retrieved profile identifies {name} [{n}]. Indexed profile excerpt: “{detail}” [{n}].'
        return {'text': text, 'partial': False}
    lines = [f'I found {name} in the indexed directory [{n}].']
    if record.get('emails'):
        lines.append(f"Listed email: {', '.join(record['emails'])} [{n}].")
    return {'text': ' '.join(lines), 'partial': True}
