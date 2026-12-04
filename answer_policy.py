"""Source identity and current naming; source excerpts are never silently rewritten."""
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

POLICY_VERSION = '2026-12-04-quality-1'
SEDI_URL = 'https://www.sedi.psu.edu/'


def canonical_url(url):
    p = urlsplit(url)
    host = p.netloc.lower()
    if host.startswith('www.') and host.endswith('.psu.edu'):
        host = host[4:]
    path = p.path.rstrip('/') or '/'
    if path.endswith('/index.aspx'):
        path = path[:-11] or '/'
    query = [(k,v) for k,v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in ('gclid','fbclid')]
    return urlunsplit(('https' if p.scheme in ('http','https') else p.scheme, host, path, urlencode(sorted(query)), ''))


def current_names(text):
    # Protect valid legacy URLs and email identifiers from name replacement.
    protected = re.compile(r'https?://\S+|[\w.+-]+@[\w.-]+', re.I)
    def rename(s):
        s = re.sub(r'School of Engineering Design,? Technology,? and Professional Programs',
                   'School of Engineering Design and Innovation', s, flags=re.I)
        return re.sub(r'\bSEDTAPP\b', 'SEDI', s, flags=re.I)
    parts=[]; start=0
    for m in protected.finditer(text):
        parts.extend([rename(text[start:m.start()]),m.group()]); start=m.end()
    return ''.join(parts)+rename(text[start:])


def clip_excerpt(text, limit):
    if len(text) <= limit:
        return text
    # Avoid inventing a shortened URL/email by cutting in the middle of a token.
    end = max((m.start() for m in re.finditer(r'\s+', text[:limit + 1])), default=0)
    return text[:end].rstrip()


def _budget_excerpts(texts, budget):
    """Give each retrieved section space; a long first passage cannot hide all others."""
    if len('\n\n'.join(texts)) <= budget:
        return '\n\n'.join(texts)
    remaining = max(0, budget - 2 * (len(texts) - 1))
    parts = []
    for i, text in enumerate(texts):
        allocation = remaining // (len(texts) - i)
        part = clip_excerpt(text, allocation)
        parts.append(part)
        remaining -= len(part)
    return '\n\n'.join(p for p in parts if p)


def group_evidence(evidence, max_sources=2, chars_per_source=1000):
    """Merge numbered excerpts per URL inside the unchanged source/character caps."""
    groups, texts = {}, {}
    for e in evidence:
        if not e.get('sources'):
            continue
        key = canonical_url(e['sources'][0]['url'])
        if key not in groups:
            if len(groups) >= max_sources:
                continue
            groups[key] = {**e, 'sources': [dict(e['sources'][0])], 'title': current_names(e['title'])}
            texts[key] = []
        if e['text'] not in texts[key]:
            texts[key].append(e['text'])
    for key, item in groups.items():
        item['text'] = _budget_excerpts(texts[key], chars_per_source)
    return list(groups.values())


def dedupe_output(out):
    """Remap citation numbers and retain all distinct supporting excerpts per URL."""
    groups={}; mapping={}; citations=[]
    for c in out.get('citations',[]):
        key=canonical_url(c['url'])
        if key not in groups:
            groups[key]=len(groups)+1
            citations.append({**c,'n':groups[key], 'title':current_names(c['title'])})
        mapping[c['n']]=groups[key]
    out=dict(out)
    out['answer']=re.sub(r'\[(\d+)\]',lambda m:f"[{mapping.get(int(m[1]),int(m[1]))}]",out.get('answer',''))
    out['answer']=re.sub(r'(\[\d+\])(?:\1)+',r'\1',out['answer'])
    out['citations']=citations
    evidence={}
    for e in out.get('evidence',[]):
        if e['n'] not in mapping:
            continue
        n=mapping[e['n']]
        if n not in evidence:
            evidence[n]={**e,'n':n, 'title':current_names(e['title'])}
        elif e['text'] not in evidence[n]['text']:
            evidence[n]['text']+='\n\n'+e['text']
    # Preserve refusal evidence for debugging/handoff.
    out['evidence']=list(evidence.values()) if citations else out.get('evidence',[])
    return out
