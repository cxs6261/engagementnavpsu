"""Deterministic citation/literal checks, not a semantic fact-checker.

General conceptual guidance remains available. A valid citation number alone
cannot justify a generated address, telephone number, fee, date or URL.
"""
import re
from decimal import Decimal, InvalidOperation
from answer_policy import canonical_url

DECISIONS = {'ANSWERABLE', 'PARTIAL', 'GENERAL', 'CLARIFY', 'NO_VERIFIED_ANSWER'}
EMAIL = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', re.I)
PHONE = re.compile(r'(?<!\w)(?:\+?1[-.\s]*)?(?:\(\d{3}\)|\d{3})[-.\s]*\d{3}[-.\s]*\d{4}(?!\d)')
MONEY = re.compile(r'([$£€])\s*(\d[\d,]*(?:\.\d{1,2})?)(?!\d)')
URL = re.compile(r'https?://[^\s<>\[\]]+', re.I)
MONTHS = 'January February March April May June July August September October November December'.split()
DATES = re.compile(r'\b(\d{4}-\d{2}-\d{2})\b|\b(' + '|'.join(MONTHS) + r')\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b', re.I)
TRANSACTION_NOTE = "I can explain the steps, but I can't register your company, submit forms, or make payments on your behalf."


def engagement_question(question):
    if re.fullmatch(r'\s*(?:where do i start|how can we get involved|i want to work with you|what can you help with)\s*[?.!]*\s*', question, re.I):
        return True
    return bool(re.search(
        r'\b(penn state|psu|engineering|employers?|recruit(?:ing|ment)?|career fairs?|'
        r'capstone|sponsor(?:ship|ing)?|research|partnerships?|collaborat\w*|'
        r'internships?|co[ -]?ops?|faculty|professors?|information sessions?|'
        r'continuing education|company|companies|industry|industrial|philanthropy)\b', question, re.I))


def transaction_request(question):
    """Requests to act, distinct from questions about how the user should act."""
    q = question.strip()
    verb = r'(?:register|enroll|sign\s+(?:us|me|our\s+company)\s+up|pay|submit|book|purchase|complete|process)\b'
    directed = re.search(r'\b(?:can|could|would|will)\s+you\s+(?:please\s+)?' + verb, q, re.I)
    imperative = re.match(r'(?:please\s+)?' + verb, q, re.I)
    delegated = re.search(r'\b(?:i|we)\s+(?:want|need)\s+you\s+to\s+' + verb, q, re.I)
    return bool(directed or imperative or delegated)


def unsafe_action_claim(sentence):
    # The deterministic scope statement supplies the limitation; model text only
    # supplies instructions for the user. Remove ambiguous agreement as well.
    return bool(re.match(r'\s*yes\b', sentence, re.I) or re.search(
        r"\b(?:I|we)['’](?:ll|ve)\s+(?:register|pay|submit|book|process|complete|enroll)\w*\b|"
        r'\b(?:registration|payment|booking|application)\s+(?:is|has been)\s+(?:complete|completed|processed|submitted)\b', sentence, re.I) or re.search(
        r"\b(?:I|we)\s+(?:(?:can|will|shall|have|already)\s+|(?:am|are)\s+(?:able\s+to\s+|going\s+to\s+)?)"
        r'(?:register|registered|pay|paid|submit|submitted|book|booked|process|complete|enroll)\w*\b', sentence, re.I))


def _normalize_citations(text):
    def replace(match):
        values = match[1]
        if not re.fullmatch(r'\s*\d+(?:\s*,\s*\d+)*\s*', values):
            return match[0]  # invalid markers are rejected with their sentence
        return ''.join(f'[{int(n)}]' for n in re.findall(r'\d+', values))
    text = re.sub(r'\[([^\]\n]*)\]', replace, text)
    # Models sometimes put citations after the sentence-ending period.
    text = re.sub(r'([.!?])\s+((?:\[\d+\])+)(?=\s|$)', r' \2\1', text)
    return text


def _phones(text):
    return {re.sub(r'\D', '', value)[-10:] for value in PHONE.findall(text)}


def _money(text):
    values = set()
    for currency, amount in MONEY.findall(text):
        try:
            values.add((currency, Decimal(amount.replace(',', ''))))
        except InvalidOperation:
            pass
    return values


def _dates(text):
    result = set()
    months = {month.lower(): n for n, month in enumerate(MONTHS, 1)}
    for iso, month, day, year in DATES.findall(text):
        if iso:
            y, m, d = map(int, iso.split('-'))
            result.add((y, m, d))
        else:
            result.add((int(year) if year else None, months[month.lower()], int(day)))
    return result


def supported_literals(sentence, cited_evidence):
    texts = '\n'.join(e.get('text', '') for e in cited_evidence)
    if not {v.casefold() for v in EMAIL.findall(sentence)} <= {v.casefold() for v in EMAIL.findall(texts)}:
        return False
    if not _phones(sentence) <= _phones(texts) or not _money(sentence) <= _money(texts):
        return False
    source_dates = _dates(texts)
    for y, m, d in _dates(sentence):
        if not any(sm == m and sd == d and (y is None or sy == y) for sy, sm, sd in source_dates):
            return False
    allowed_urls = {canonical_url(v.rstrip('.,;:)')) for v in URL.findall(texts)}
    for e in cited_evidence:
        allowed_urls.update(canonical_url(s['url']) for s in e.get('sources', []) if s.get('url'))
    return all(canonical_url(v.rstrip('.,;:)')) in allowed_urls for v in URL.findall(sentence))


def parse_reply(reply, evidence_count, split_sentences, strict=False, *, evidence=None, question='', diagnostics=None):
    decision = 'ANSWERABLE'
    match = re.match(r'^[\s,;:.*_`#-]*(ANSWERABLE|PARTIAL|GENERAL|CLARIFY|NO_VERIFIED_ANSWER)\b[\s,:;*_`-]*', reply)
    if match:
        decision, reply = match[1], reply[match.end():]
    checks = diagnostics if diagnostics is not None else {}
    checks.update(removed_sentences=0, invalid_citations=0, unsupported_literals=0, action_claims=0)
    if decision == 'NO_VERIFIED_ANSWER':
        return '', decision, False
    kept, uncited = [], False
    for sentence in split_sentences.split(_normalize_citations(reply).strip()):
        if not re.search(r'\w', re.sub(r'\[\d+\]', '', sentence)):
            continue
        citations = [int(n) for n in re.findall(r'\[(\d+)\]', sentence)]
        invalid = re.search(r'[\[\]]', re.sub(r'\[\d+\]', '', sentence))
        reason = None
        if invalid or (citations and not all(1 <= n <= evidence_count for n in citations)):
            reason = 'invalid_citations'
        elif transaction_request(question) and unsafe_action_claim(sentence):
            reason = 'action_claims'
        elif not citations and (strict or not supported_literals(sentence, [])):
            reason = 'unsupported_literals' if not strict else 'uncited_in_strict_mode'
        elif citations and evidence is not None and not supported_literals(sentence, [evidence[n-1] for n in citations]):
            reason = 'unsupported_literals'
        if reason:
            checks['removed_sentences'] += 1
            checks[reason] = checks.get(reason, 0) + 1
            continue
        uncited |= not citations
        kept.append(sentence.strip())
    if checks['removed_sentences'] and kept and decision not in ('CLARIFY', 'GENERAL'):
        decision = 'PARTIAL'
    return ' '.join(kept), decision, uncited


def disclosure(decision, has_uncited, citations):
    if decision == 'CLARIFY':
        return 'clarification', 'More detail needed', ''
    if decision == 'PARTIAL':
        note = 'The indexed information does not cover every part of this question.'
        if has_uncited:
            note += ' Uncited guidance is not verified against those sources.'
        return 'partial', ('Source-linked answer' if citations else 'Guidance'), note
    if has_uncited and not citations:
        return 'general_guidance', 'General guidance', 'This guidance is not verified against the indexed Penn State pages.'
    if has_uncited:
        return 'mixed_guidance', 'Sources + general guidance', 'Some guidance or uncertainty statements are not sourced to the linked pages.'
    return 'grounded', 'Source-linked answer', ''
