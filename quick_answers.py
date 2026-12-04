"""Reviewed common answers. Exact aliases only; new qualifiers go through retrieval.
Review sources before extending reviewed_on. No dates/fees are hard-coded.
"""
from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import re

FILE=Path(__file__).with_name('quick_answers.json')


def normalize(text):
    return ' '.join(re.findall(r'\w+',text.casefold()))


@lru_cache(maxsize=2)
def _load(raw):
    return json.loads(raw)


def quick_answer(question, today=None):
    catalog=_load(FILE.read_text(encoding='utf-8'))
    today=today or date.today()
    for entry in catalog['answers']:
        if normalize(question) not in {normalize(q) for q in entry['questions']}:
            continue
        age=(today-date.fromisoformat(entry['reviewed_on'])).days
        if not 0 <= age <= entry.get('review_days',30):
            return None
        sources=entry['sources']
        return {'question':question, 'answer':entry['answer'], 'refused':False,
            'citations':[{'n':i,'title':s['title'],'url':s['url']} for i,s in enumerate(sources,1)],
            'evidence':[{'n':i,'title':s['title'],'url':s['url'],'text':s['summary'],
                         'evidence_kind':'reviewed_summary','reviewed_on':entry['reviewed_on']}
                        for i,s in enumerate(sources,1)],
            'method':'reviewed_answer','reviewed_on':entry['reviewed_on']}
    return None
