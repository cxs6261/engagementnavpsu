"""Small topic routes for retrieval, never stored answers or invented source text.

URL routes only search the existing collection. Missing pages remain missing.
The checks rank relevance; they are not semantic verification of generated claims.
"""
import re
from urllib.parse import urlsplit


ROUTE_URLS = {
    'career_fair': ('https://career.engr.psu.edu/ecw/employers/index.aspx',),
    'job_posting': ('https://career.engr.psu.edu/employers/posting-jobs.aspx',),
    'info_session': ('https://career.engr.psu.edu/employers/types-of-events.aspx',),
    'interviews': ('https://career.engr.psu.edu/employers/interviews.aspx',),
    'capstone': ('https://lf.psu.edu/sponsors/sponsor-a-project/',
                'https://lf.psu.edu/sponsors/sponsor-agreements/',
                'https://www.engr.psu.edu/partnership-opportunities/ed-opportunities.aspx'),
    'recruiting': ('https://career.engr.psu.edu/employers/index.aspx',),
    'research': ('https://www.engr.psu.edu/research/index.aspx',),
    'student_org': ('https://www.engr.psu.edu/partnership-opportunities/sponsorships.aspx',),
    'continuing_ed': ('https://www.engr.psu.edu/partnership-opportunities/continuing-ed.aspx',),
}
CORE_TOPICS = ('recruiting', 'capstone', 'research')
LABELS = {'career_fair': 'employer career fairs', 'job_posting': 'posting jobs',
          'info_session': 'information sessions', 'interviews': 'interviews',
          'capstone': 'capstone sponsorship', 'recruiting': 'employer recruiting',
          'research': 'research partnerships', 'student_org': 'student organization support',
          'continuing_ed': 'continuing education'}


def audience(question):
    q = question.casefold()
    student = bool(re.search(r"\b(as (?:an? )?(?:engineering )?student|i am (?:an? )?(?:engineering )?student|i'm (?:an? )?(?:engineering )?student|my resume|my résumé|what should i wear)\b", q))
    department = bool(re.search(r'\b(architectural|mechanical|civil|electrical|chemical|aerospace|department|departmental)\b', q)
                      or re.search(r'\b(AE|ME|CE|EE|CHE|AERSP)\b', question)
                      or re.search(r'\b(ae|me) (?:career )?fair\b', q))
    return student, department


def infer_intents(question):
    q = question.casefold()
    checks = (
        ('career_fair', r'\b(career fairs?|career week|ecw)\b'),
        ('job_posting', r'\b(?:(?:post|posting|advertise|list)(?:\s+\w+){0,4}\s+(?:jobs?|positions?|internships?)|job postings?)\b'),
        ('info_session', r'\binfo(?:rmation)? sessions?\b'),
        ('interviews', r'\binterviews?\b'),
        ('capstone', r'\b(capstones?|learning factory|industry[- ]sponsored (?:student |design )?projects?)\b'),
        ('student_org', r'\bstudent (?:organizations?|organisations?|clubs?|teams?)\b'),
        ('continuing_ed', r'\b(continuing education|professional development|short courses?|upskill\w*|workforce training)\b'),
        ('research', r'\bresearch\b'),
    )
    intents = [name for name, pattern in checks if re.search(pattern, q)]
    if not any(x in intents for x in ('career_fair', 'job_posting', 'info_session', 'interviews')) and re.search(r'\brecruit(?:ing|ment)?\b', q):
        intents.append('recruiting')
    if not intents and re.search(r'\b(engage(?:ment)?|get involved|partner(?:ships?)?|work with)\b', q):
        intents.append('engagement')
    return tuple(intents)


def url_key(url):
    parsed = urlsplit(url)
    return parsed.netloc.lower().removeprefix('www.'), parsed.path.lower().removesuffix('index.aspx').rstrip('/')


def url_variants(url):
    """Metadata uses literal URLs; query normal HTTP/www/index variants explicitly."""
    parsed = urlsplit(url)
    hosts = {parsed.netloc, parsed.netloc.removeprefix('www.')}
    if parsed.netloc.removeprefix('www.') in ('engr.psu.edu', 'lf.psu.edu'):
        hosts.add('www.' + parsed.netloc.removeprefix('www.'))
    paths = {parsed.path}
    if parsed.path.endswith('index.aspx'):
        paths.update((parsed.path[:-10], parsed.path[:-11]))
    elif parsed.path.endswith('/'):
        paths.add(parsed.path.rstrip('/'))
    return sorted(f'{scheme}://{host}{path}' for scheme in ('https', 'http') for host in hosts for path in paths)


def route_queries(question):
    """At most four extra candidates; broad overview gets one per core topic."""
    student, department = audience(question)
    intents = infer_intents(question)
    if student or department:
        # Generic college routes must not override an explicit audience/department.
        return []
    if intents == ('engagement',):
        return [(topic, sorted({v for u in ROUTE_URLS[topic][:1] for v in url_variants(u)}), 1)
                for topic in CORE_TOPICS]
    urls = sorted({v for topic in intents for u in ROUTE_URLS.get(topic, ()) for v in url_variants(u)})
    return [('topics', urls, 4)] if urls else []


def topic_scores(item):
    sources = item.get('sources') or [{'url': item.get('url', '')}]
    host, path = url_key(sources[0].get('url', ''))
    title = item.get('title', '').casefold()
    text = item.get('text', '').casefold()
    blob = title + ' ' + text
    scores = {}
    for topic, urls in ROUTE_URLS.items():
        if any((host, path) == url_key(url) for url in urls):
            # These pages cover multiple offerings: the selected passage must
            # actually mention the requested offering, not just share its URL.
            section_patterns = {
                'info_session': r'\binfo(?:rmation)? sessions?\b',
                'student_org': r'\bstudent (?:organizations?|clubs?|teams?)\b',
            }
            required = section_patterns.get(topic)
            if topic == 'capstone' and path.endswith('/ed-opportunities.aspx'):
                required = r'\b(capstone|learning factory)\b'
            if not required or re.search(required, blob):
                scores[topic] = 4
    if host == 'lf.psu.edu' and path.startswith('/sponsors'):
        scores['capstone'] = max(scores.get('capstone', 0), 3)
    if host == 'career.engr.psu.edu' and path.startswith('/ecw/employers'):
        scores['career_fair'] = 5
        scores['recruiting'] = 3
    if host == 'career.engr.psu.edu' and '/employers' in path:
        scores['recruiting'] = max(scores.get('recruiting', 0), 2)
    signals = {
        'career_fair': r'\b(career fair|engineering career week)\b',
        'job_posting': r'\b(post(?:ing)? (?:a |your |the )?jobs?|job postings?)\b',
        'info_session': r'\binfo(?:rmation)? sessions?\b',
        'interviews': r'\binterviews?\b',
        'capstone': r'\b(capstone|learning factory)\b',
        'recruiting': r'\b(employers?|recruit(?:ing|ment)?)\b',
        'research': r'\bresearch\b',
        'student_org': r'\bstudent (?:organizations?|clubs?|teams?)\b',
        'continuing_ed': r'\b(continuing education|professional development|short courses?)\b',
    }
    for topic, pattern in signals.items():
        if re.search(pattern, blob):
            scores[topic] = max(scores.get(topic, 0), 2 if re.search(pattern, title) else 1)
    return scores


def _excluded(item, topics, student, department):
    host, path = url_key(item['sources'][0]['url'])
    if item.get('exact_name_match'):
        return False
    if topics == CORE_TOPICS and ('/communications' in path or '/archive' in path or '/alumni' in path):
        return True
    employer_topics = {'career_fair', 'job_posting', 'info_session', 'interviews', 'recruiting'}
    if set(topics) & employer_topics and not student:
        if '/students' in path:
            return True
        if not department and host in ('ae.psu.edu', 'me.psu.edu'):
            return True
    # Keep other explicitly requested subjects in a multi-topic question.
    if len(topics) == 1:
        topic = topics[0]
        if topic in ('capstone', 'student_org', 'continuing_ed') and host == 'career.engr.psu.edu':
            return True
        if topic in ('career_fair', 'info_session') and 'engagement-sponsorship' in path:
            return True
        if topic == 'job_posting' and ('interviews' in path or 'engagement-sponsorship' in path):
            return True
        if topic in employer_topics and host == 'lf.psu.edu':
            return True
    return False


def _diverse(rows):
    """Put one distinct source for each core route before second-page passages."""
    first, seen = [], set()
    for topic in CORE_TOPICS:
        match = next((r for r in rows if r.get('routing_topics', {}).get(topic, 0) >= 2
                      and url_key(r['sources'][0]['url']) not in seen), None)
        if match is not None:
            first.append(match)
            seen.add(url_key(match['sources'][0]['url']))
    return first + [r for r in rows if all(r is not x for x in first)]


def route_evidence(question, evidence):
    """Filter known confusions and return diagnostics, including zero-hit cases.

    Safe to run again in the answer layer: original fusion scores are preserved.
    Missing-topic warnings refer to the selected indexed evidence, not the web.
    """
    intents = infer_intents(question)
    student, department = audience(question)
    topics = CORE_TOPICS if intents == ('engagement',) else intents
    kept, excluded = [], []
    for original in evidence:
        item = dict(original)
        if not item.get('sources'):
            excluded.append(item.get('url', ''))
            continue
        scores = topic_scores(item)
        known_wrong = _excluded(item, topics, student, department)
        relevance = max((scores.get(topic, 0) for topic in topics), default=0)
        # No speculative substitute when a narrow topic has no supporting signal.
        # Generic employer hubs may still supply a contact/handoff, but not a fee.
        hub = url_key(item['sources'][0]['url']) == ('career.engr.psu.edu', '/employers')
        related_handoff = hub and bool(set(topics) & {'career_fair', 'job_posting', 'info_session'})
        if known_wrong or (topics and not relevance and not related_handoff and not item.get('exact_name_match')):
            excluded.append(item['sources'][0]['url'])
            continue
        base = item.get('routing_base_score', item.get('fusion_score', 0.01))
        item['routing_base_score'] = base
        item['routing_topics'] = scores
        if student:
            path = url_key(item['sources'][0]['url'])[1]
            item['fusion_score'] = base * (2 if '/students' in path else 0.5 if '/employers' in path else 1)
        elif department:
            # Do not let known college URL routes override the requested unit.
            item['fusion_score'] = base
        else:
            item['fusion_score'] = base * (1 + relevance)
        kept.append(item)
    kept.sort(key=lambda r: (not r.get('exact_name_match', False), -r['fusion_score'], r.get('passage_id', '')))
    if intents == ('engagement',):
        kept = _diverse(kept)
    missing = [topic for topic in topics if not any(r['routing_topics'].get(topic, 0) for r in kept)]
    warning = ('The retrieved collection did not provide relevant evidence for ' +
               ', '.join(LABELS.get(t, t) for t in missing) + '.') if missing else ''
    diagnostics = {'intents': list(intents), 'student_audience': student,
                   'explicit_department': department, 'missing_topics': missing,
                   'excluded_sources': sorted(set(excluded)), 'warning': warning}
    return kept, diagnostics


def routing_hint(question, diagnostics=None):
    intents = infer_intents(question)
    hints = []
    if 'career_fair' in intents:
        hints.append('A career fair is distinct from a recruiting-day tabling package or information session. Do not substitute their registration, fees or benefits.')
    if 'job_posting' in intents:
        hints.append('Use job-posting instructions; interview schedule attachments are not job-posting requirements.')
    if 'info_session' in intents:
        hints.append('Use information-session instructions; tabling/lounge sponsorship logistics do not establish information-session benefits.')
    if 'capstone' in intents:
        hints.append('Discuss capstone sponsorship only; recruiting-event fees and benefits do not apply.')
    if 'student_org' in intents:
        hints.append('Use support for student organizations; naming facilities and recruiting-day packages do not establish a student-organization sponsorship route.')
    if intents == ('engagement',):
        hints.append('Prioritize recruitment, capstone sponsorship and research partnerships when supported; mention missing coverage explicitly.')
    if re.search(r'\b(faculty|professors?|researchers?)\b', question, re.I):
        hints.append('Do not infer that each member of a research group works on every listed topic. Name individual expertise only when a passage associates that person with that topic.')
    if diagnostics and diagnostics.get('warning'):
        hints.append(diagnostics['warning'] + ' Give a partial answer or a clear evidence gap; do not use a different event or program as a substitute.')
    return ' '.join(hints)
