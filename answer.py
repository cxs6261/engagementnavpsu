"""Company-focused answers from retrieved public pages, with partial answers
and labeled general guidance. Exact contact/profile replies use stored records.
Citation presence is checked; semantic support still requires evaluation.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import time
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo
from response_cache import ResponseCache
from answer_policy import group_evidence, dedupe_output, current_names, POLICY_VERSION, SEDI_URL

import hybrid_search
from hybrid_search import retrieve
from llm import chat
from retrieval_records import direct_contact_reply
from person_lookup import direct_profile_reply, enrich_person_evidence, profile_subject, contains_name
from response_policy import (engagement_question, parse_reply, disclosure,
                             transaction_request, TRANSACTION_NOTE)
from engagement_routing import route_evidence, routing_hint

# Serialize local embedding/index access, but keep generation outside that lock.
import os
import threading
_retrieval_lock = threading.Lock()
_llm_slots = threading.Semaphore(int(os.environ.get("NAVIGATOR_LLM_CONCURRENCY", "1")))
# This is an evidence heuristic, not a calibrated factual-confidence score.
MIN_SIMILARITY = float(os.environ.get("NAVIGATOR_MIN_SIMILARITY", "0.45"))


DB = Path(__file__).with_name("vector_db")  # next to this file, not the current directory


def warm_up(db=DB):
    """Load the embedding model once before serving traffic."""
    with _retrieval_lock:
        retrieve("warm up", db, 1)

REFUSAL = "NO_VERIFIED_ANSWER"
STATUS_MESSAGES = {
    'model_timeout': ('Model timed out', 'The model took too long to respond. Please try again.'),
    'model_busy': ('Model busy', 'The model is busy answering another question. Please try again shortly.'),
    'model_unavailable': ('Model unavailable', 'The model could not be reached or returned an error. Please try again.'),
    'ambiguous_contact': ('More detail needed', 'Multiple different contact records match this name. Please specify the department or profile.'),
    'not_supported': ('Not covered by official pages', "I couldn't verify an answer to that from official Penn State Engineering pages."),
}
TOP_K = int(os.environ.get("NAVIGATOR_TOP_K", "5"))
MAX_SOURCES = int(os.environ.get("NAVIGATOR_MAX_SOURCES", "3"))
SOURCE_CHARS = int(os.environ.get("NAVIGATOR_SOURCE_CHARS", "1000"))
if min(TOP_K, MAX_SOURCES, SOURCE_CHARS) < 1:
    raise ValueError("Retrieval and evidence budgets must be positive.")
PROMPT_FILE = Path(__file__).with_name('system_prompt.txt')
SYSTEM = PROMPT_FILE.read_text(encoding='utf-8').strip()


def answer_mode():
    mode = os.environ.get('NAVIGATOR_ANSWER_MODE', 'helpful').strip().lower()
    if mode not in ('helpful', 'strict'):
        raise ValueError('NAVIGATOR_ANSWER_MODE must be helpful or strict.')
    return mode


def model_system(mode):
    if mode == 'strict':
        return SYSTEM + '\nStrict mode: Use only the numbered evidence, cite every retained sentence, and do not provide uncited general guidance.'
    return SYSTEM



def build_prompt(question, evidence, routing=None):
    blocks = [f"[{i}] {e['title']}\nURL: {e['sources'][0]['url']}\n{e['text']}"
              for i, e in enumerate(evidence, 1)]
    if not blocks:
        blocks = ["No matching indexed passages were found. Provide only general conceptual guidance or a clarification, with no invented Penn State-specific details or person identification."]
    hint = routing_hint(question, routing)
    return f"Evidence:\n\n" + "\n\n".join(blocks) + (f"\n\nFocus: {hint}" if hint else "") + f"\n\nQuestion: {question}"


# Sentence boundary: end punctuation or a citation bracket, then whitespace, except after the
# abbreviations this corpus actually uses ("Dr. Parkinson", "Ph.D. students"). eval/claims.py keeps a copy.
SENT_SPLIT = re.compile(r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bProf\.)(?<!\bSt\.)(?<!\bvs\.)(?<!\bNo\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bPh\.D\.)(?<!\bU\.S\.)(?<=[.!?\]])\s+")


def keep_cited(text, n):
    """Keep only sentences that carry at least one citation in 1..n."""
    kept = []
    for sent in SENT_SPLIT.split(text.strip()):
        cites = [int(c) for c in re.findall(r"\[(\d+)\]", sent)]
        if cites and all(1 <= c <= n for c in cites):
            kept.append(sent.strip())
    return " ".join(kept)


def _answer_uncached(question, db=DB, top_k=TOP_K, llm=chat, retriever=retrieve):
    started = time.perf_counter()
    timings = {}
    status = None
    mode = answer_mode()
    with _retrieval_lock:
        locked = time.perf_counter()
        timings['retrieval_queue_ms'] = round((locked-started)*1000, 2)
        evidence = retriever(question, db, top_k)
    timings['retrieval_ms'] = round((time.perf_counter()-locked)*1000, 2)
    search_stats = dict(getattr(evidence, 'search_stats', {}) or (evidence[0].get('search_stats', {}) if evidence else {}))
    evidence, routing = route_evidence(question, evidence)
    search_stats.setdefault('routing', routing)
    evidence = enrich_person_evidence(question, evidence)
    action_request = transaction_request(question)
    claim_checks = {}
    ambiguous = any(e.get('ambiguous_contact') and e.get('exact_name_match') for e in evidence)
    direct = None if ambiguous else direct_contact_reply(question, evidence)
    direct_kind = 'contact_record' if direct is not None else None
    profile = None if direct is not None or ambiguous else direct_profile_reply(question, evidence)
    if profile is not None:
        direct, direct_kind = profile['text'], 'profile_record'
    if direct is None:
        evidence = group_evidence(evidence, max_sources=MAX_SOURCES, chars_per_source=SOURCE_CHARS)
    subject = profile_subject(question)
    literal_who = bool(subject and re.match(r"^\s*who(?:\s+is|['’]s)\b", question, re.I)
        and 2 <= len(subject.split()) <= 5
        and not set(re.findall(r'\w+', subject.casefold())) &
            {'the', 'our', 'my', 'a', 'an', 'and', 'or', 'contact', 'dean', 'head', 'responsible'})
    missing_profile = literal_who and not any(e.get('exact_name_match') for e in evidence) and not any(contains_name(
        e.get('record', {}).get('name', '') + ' ' + e['title'] + ' ' + e['text'], subject) for e in evidence)
    exact = any(e.get('exact_name_match') for e in evidence)
    strong = evidence and max((e.get('cosine_similarity') if e.get('cosine_similarity') is not None else 1.0)
                             for e in evidence) >= MIN_SIMILARITY
    can_help = mode == 'helpful' and engagement_question(question)
    decision = 'ANSWERABLE'
    has_uncited = False
    if ambiguous:
        reply = REFUSAL
        status = 'ambiguous_contact'
    elif direct is not None:
        reply = direct
    elif missing_profile and mode == 'helpful':
        reply = f"CLARIFY\nI couldn't find {subject} in the indexed pages. The collection may be missing this profile; a department or official profile URL would help identify it."
    elif not (exact or strong or can_help):
        reply = REFUSAL
    else:
        queued = time.perf_counter()
        acquired = _llm_slots.acquire(timeout=5)
        timings['llm_queue_ms'] = round((time.perf_counter()-queued)*1000, 2)
        called = time.perf_counter()
        try:
            if not acquired:
                raise TimeoutError('Model queue full')
            reply = llm([{'role': 'system', 'content': model_system(mode)},
                         {'role': 'user', 'content': build_prompt(question, evidence, search_stats.get('routing'))}])
        except (TimeoutError, OSError, RuntimeError) as error:
            print(f'Model unavailable: {type(error).__name__}', file=sys.stderr)
            reply = REFUSAL
            timings['model_error'] = type(error).__name__
            timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, 'reason', None), TimeoutError)
            status = 'model_busy' if not acquired else ('model_timeout' if timed_out else 'model_unavailable')
        finally:
            if acquired:
                _llm_slots.release()
            timings['llm_ms'] = round((time.perf_counter()-called)*1000, 2)
    if direct is not None:
        # Stored field values and quoted excerpts do not need sentence inference.
        cited_text = direct
        decision = 'PARTIAL' if profile and profile['partial'] else 'ANSWERABLE'
    else:
        cited_text, decision, has_uncited = parse_reply(
            reply, len(evidence), SENT_SPLIT, strict=mode == 'strict',
            evidence=evidence, question=question, diagnostics=claim_checks)
    if direct_kind != 'profile_record' and not re.search(r'\b(history|historical|formerly|renamed|old name)\b', question, re.I):
        cited_text = current_names(cited_text)
    if action_request:
        cited_text = TRANSACTION_NOTE + (' ' + cited_text if cited_text else
            ' I could not establish the registration or payment instructions from the retrieved information.')
        decision = 'PARTIAL'
        # This statement describes the bot's own capabilities, not outside advice.
    used = sorted({int(c) for c in re.findall(r'\[(\d+)\]', cited_text) if 1 <= int(c) <= len(evidence)})
    citations = [{'n': i, 'title': evidence[i-1]['title'], 'url': evidence[i-1]['sources'][0]['url']} for i in used]
    refused = not cited_text
    status = status or ('not_supported' if refused else 'answered')
    kind, label, note = disclosure(decision, has_uncited, citations)
    if not refused and decision in ('PARTIAL', 'CLARIFY'):
        status = 'partial_answer' if decision == 'PARTIAL' else 'clarification'
    if action_request:
        kind, label, note = 'informational_only', 'Guidance only', 'Registration and payment must be completed by you through the official service.'
    elif claim_checks.get('removed_sentences'):
        note = 'Some generated details were omitted because their citations or specific values could not be matched to the retrieved passages.'
    if profile and profile['partial']:
        note = 'The indexed record includes identity/contact information but no biography or role description.'
    out = {'question': question, 'answer': cited_text, 'refused': refused, 'citations': citations,
           'answer_kind': kind, 'answer_label': label, 'answer_note': note,
           'evidence': [{'n': i, 'title': e['title'], 'url': e['sources'][0]['url'], 'text': e['text']}
                        for i, e in enumerate(evidence, 1)]}
    if refused:
        top = evidence[0] if evidence and all((evidence[0].get(k) or 99) <= 3
                                              for k in ('keyword_rank', 'vector_rank')) else None
        out['fallback'] = ({'title': top['title'], 'url': top['sources'][0]['url']} if top else
                          {'title': 'Connect with Career Resources & Employer Relations',
                           'url': 'https://career.engr.psu.edu/connect.aspx'})
    out['status'] = status
    out['status_label'], out['message'] = STATUS_MESSAGES.get(status, ('', ''))
    out['search_stats'] = search_stats
    out['claim_checks'] = claim_checks
    out['prompt_stats'] = {'sources': len(evidence), 'evidence_chars': sum(len(e['text']) for e in evidence)}
    out['method'] = direct_kind or 'retrieval'
    out['timings_ms'] = timings
    return dedupe_output(out)


_CACHE = ResponseCache()

def answer(question, db=DB, top_k=TOP_K, llm=chat, retriever=retrieve, *, use_cache=True):
    started = time.perf_counter()
    # All questions use retrieved data; there is no preset-answer route.
    def run():
        return _answer_uncached(question, db, top_k, llm, retriever)
    if not use_cache or os.environ.get("NAVIGATOR_RESPONSE_CACHE", "1") == "0" or llm is not chat or retriever is not retrieve:
        result = run()  # dependency-injected calls must not share production cache
        hit = False
    else:
        manifest = Path(db) / 'active_index.json'
        revision = hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.exists() else 'missing'
        key = (question.strip(), str(Path(db).resolve()), revision, top_k, POLICY_VERSION,
               MAX_SOURCES, SOURCE_CHARS, os.environ.get('NAVIGATOR_SEARCH_CANDIDATES', '20'),
               answer_mode(), hashlib.sha256(SYSTEM.encode()).hexdigest(),
               datetime.now(ZoneInfo('America/New_York')).date().isoformat())
        result, hit = _CACHE.get_or_create(key, run)
    if hit:
        result['method'] = 'response_cache'
        result['timings_ms'] = {}  # do not label cached original timings as current work
    result.setdefault('timings_ms', {})['total_ms'] = round((time.perf_counter()-started)*1000,2)
    return result


def render(out):
    """Plain text for the chat widget (it renders textContent, never HTML)."""
    if out["refused"]:
        msg = out.get("message") or "I couldn't verify an answer to that from official Penn State Engineering pages."
        if out.get("fallback"):
            label = "Official page" if out.get("status", "").startswith("model_") else "Closest official page"
            msg += f"\n{label}: {out['fallback']['title']}\n{out['fallback']['url']}"
        return msg
    lines = [out["answer"]]
    if out.get("answer_note"):
        lines.extend(["", out["answer_note"]])
    if out["citations"]:
        lines.extend(["", "Sources:"])
    lines += [f"[{c['n']}] {c['title']}\n{c['url']}" for c in out["citations"]]
    return "\n".join(lines)


def _selfcheck():
    assert keep_cited("Post jobs on Nittany Lion Careers [1]. I think so. Fees apply [2][1].", 2) == \
        "Post jobs on Nittany Lion Careers [1]. Fees apply [2][1]."
    assert keep_cited("Made up fact [7].", 2) == ""
    fake_ev = [{"title": "T", "sources": [{"url": "https://x.psu.edu/a"}], "text": "t", "keyword_rank": 1, "vector_rank": 2}]
    fake_ret = lambda q, db, k: fake_ev
    out = answer("q", llm=lambda m: "ANSWERABLE\nYes [1].", retriever=fake_ret)
    assert out["answer"] == "Yes [1]." and out["citations"][0]["url"] == "https://x.psu.edu/a" and not out["refused"]
    out = answer("q", llm=lambda m: REFUSAL, retriever=fake_ret)
    assert out["refused"] and out["fallback"]["url"] == "https://x.psu.edu/a"
    weak = [{**fake_ev[0], "vector_rank": 20}]  # keyword-only hit: hand off to the contact page instead
    out = answer("q", llm=lambda m: REFUSAL, retriever=lambda q, db, k: weak)
    assert out["fallback"]["url"].endswith("/connect.aspx")
    print("selfcheck ok")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("question", nargs="?")
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--json", action="store_true")
    p.add_argument("--selfcheck", action="store_true")
    a = p.parse_args()
    if a.selfcheck:
        return _selfcheck()
    if not a.question:
        p.error("question required")
    out = answer(a.question, a.db)
    print(json.dumps(out, ensure_ascii=False, indent=2) if a.json else render(out))


if __name__ == "__main__":
    main()
