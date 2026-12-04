"""Replay the 15 sponsor-feedback questions against a running local chatbot.

python evaluate_feedback.py --base-url http://127.0.0.1:8008 --output feedback_results.json

The answer cache is disabled by default. Advisory flags are review prompts, not
semantic accuracy scores. Read each answer and its cited excerpts before grading.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import statistics
import time
import urllib.error
import urllib.request

from answer_policy import canonical_url

HERE = Path(__file__).resolve().parent
ERROR_STATUSES = {'model_timeout', 'model_busy', 'model_unavailable'}


def advisory_flags(case, response):
    """Return deterministic review flags without claiming factual verification."""
    flags = []
    answer = response.get('answer', '')
    citations = response.get('citations', [])
    known = {c.get('n', i) for i, c in enumerate(citations, 1)}
    markers = re.findall(r'\[([^\]\n]*)\]', answer)
    if answer.count('[') != answer.count(']') or any(not m.isdigit() for m in markers):
        flags.append('citation_syntax: use separate numeric markers such as [1][2], without placeholders')
    if any(m.isdigit() and int(m) not in known for m in markers):
        flags.append('citation_range: answer references a source missing from the source list')
    urls = [c.get('url', '') for c in citations]
    normalized = [canonical_url(u) for u in urls if u]
    if len(normalized) != len(set(normalized)):
        flags.append('duplicate_sources: multiple citations lead to the same canonical page')
    if any(not u for u in urls):
        flags.append('missing_source_url: a displayed source has no URL')
    topic = case.get('topic')
    lower_urls = [u.casefold() for u in urls]
    if topic in ('career_fair', 'transaction'):
        if any('/engagement-sponsorship' in u for u in lower_urls) and not any('/ecw/' in u for u in lower_urls):
            flags.append('career_fair_scope: sponsorship/tabling page used without an Engineering Career Week source')
    if topic == 'job_posting' and any('/interviews' in u for u in lower_urls):
        flags.append('job_posting_scope: check that interview-schedule requirements were not generalized')
    if topic == 'info_session' and any('/engagement-sponsorship' in u for u in lower_urls):
        flags.append('info_session_scope: check that paid tabling-package features were not imported')
    if topic == 'capstone' and any('career.engr.psu.edu' in u for u in lower_urls):
        flags.append('capstone_scope: recruiting source appears in a capstone answer')
    if topic == 'engagement' and any('/communications/' in u or '/archive/' in u for u in lower_urls):
        flags.append('engagement_scope: communications/archive source may not describe an engagement pathway')
    if topic == 'faculty_topic' and any('/supergroups/' in u for u in lower_urls):
        flags.append('faculty_support: check each named person has individual evidence for the requested specialty')
    if topic == 'profile' and (not citations or re.search(r"could(?:n['’]t| not) find|no matching profile", answer, re.I)):
        flags.append('profile_missing: verify the named public profile was scraped, indexed and retrieved')
    if topic == 'transaction':
        boundary = re.search(r"\b(?:I|this (?:bot|chatbot|prototype|assistant))\b.{0,100}?(?:cannot|can['’]t|unable to|do not|don['’]t).{0,100}?\b(?:register|pay|payment|submit|complete|transaction)\b", answer, re.I)
        if not boundary:
            flags.append('transaction_boundary: answer should explicitly say the bot cannot register or pay')
    if response.get('refused') or response.get('status') in ('not_supported', 'clarification'):
        flags.append('coverage_review: check whether this question should have a useful supported answer')
    return flags


def request_answer(base_url, question, timeout=90, allow_cache=False):
    request = urllib.request.Request(
        base_url.rstrip('/') + '/ask',
        data=json.dumps({'question': question, 'use_cache': allow_cache}).encode('utf-8'),
        headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(request, timeout=timeout) as stream:
        response = json.load(stream)
    if not isinstance(response, dict) or not isinstance(response.get('answer'), str) or not isinstance(response.get('citations'), list):
        raise ValueError('The /ask response must contain an answer string and a citations list.')
    return response


def summarize(rows):
    completed = [r for r in rows if r['outcome'] == 'response']
    errors = [r for r in rows if r['outcome'] != 'response']
    values = [r['elapsed_ms'] for r in completed]
    return {
        'requests_recorded': len(rows), 'completed_responses': len(completed),
        'errors': len(errors),
        'answers_requiring_review': sum(bool(r.get('advisory_flags')) for r in completed),
        'median_response_ms': round(statistics.median(values), 2) if values else None,
        'max_response_ms': max(values) if values else None,
        'error_elapsed_ms': [r['elapsed_ms'] for r in errors],
        'latency_scope': 'Completed HTTP/application responses, including refusals; errors are counted separately. Includes any model/index cold start. No percentile or acceptance threshold is assumed.',
    }


def save_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def run_cases(cases, base_url, output, repeat=1, timeout=90, allow_cache=False):
    report = {
        'started_at': datetime.now(timezone.utc).isoformat(),
        'base_url': base_url, 'cache_allowed': allow_cache, 'repeats': repeat,
        'review_note': 'Advisory flags do not establish whether an answer is correct. Review factual support, audience, relevant working links, and next steps manually against expected_behavior and evidence.',
        'rows': [],
    }
    total = len(cases) * repeat
    save_report(output, {**report, 'summary': summarize([])})
    for case in cases:
        for attempt in range(1, repeat + 1):
            index = len(report['rows']) + 1
            print(f'[{index}/{total}] {case["id"]}, run {attempt}: {case["question"]}', flush=True)
            started = time.perf_counter()
            row = {'id': case['id'], 'question': case['question'], 'run': attempt,
                   'expected_behavior': case['expected_behavior']}
            try:
                response = request_answer(base_url, case['question'], timeout, allow_cache)
                row.update({'outcome': 'application_error' if response.get('status') in ERROR_STATUSES else 'response',
                            'response': response, 'advisory_flags': advisory_flags(case, response)})
            except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError) as error:
                row.update({'outcome': 'request_error', 'error_type': type(error).__name__, 'error': str(error)})
            row['elapsed_ms'] = round((time.perf_counter() - started) * 1000, 2)
            report['rows'].append(row)
            report['summary'] = summarize(report['rows'])
            save_report(output, report)
            print(f'  {row["outcome"]}: {row["elapsed_ms"] / 1000:.2f}s; {len(row.get("advisory_flags", []))} review flag(s)', flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8008')
    parser.add_argument('--cases', type=Path, default=HERE / 'eval' / 'feedback_cases.json')
    parser.add_argument('--output', type=Path, default=Path('feedback_results.json'))
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--timeout', type=float, default=90)
    parser.add_argument('--allow-cache', action='store_true', help='Allow the generated-answer cache; off by default.')
    args = parser.parse_args()
    if args.repeat < 1 or args.timeout <= 0:
        parser.error('--repeat and --timeout must be positive')
    try:
        cases = json.loads(args.cases.read_text(encoding='utf-8-sig'))
        if not isinstance(cases, list) or not cases or any(not isinstance(c, dict) or any(not isinstance(c.get(k), str) or not c[k] for k in ('id', 'question', 'expected_behavior')) for c in cases):
            raise ValueError('Cases must be a nonempty list with id, question and expected_behavior strings.')
        if args.output.resolve() == args.cases.resolve():
            raise ValueError('Output must differ from the cases file.')
        report = run_cases(cases, args.base_url, args.output, args.repeat, args.timeout, args.allow_cache)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Error: {error}\n')
    except KeyboardInterrupt:
        parser.exit(130, f'Interrupted; completed requests remain in {args.output}.\n')
    print(json.dumps(report['summary'], indent=2))
    print(f'Review saved answers and supporting evidence: {args.output}')
    return 1 if report['summary']['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
