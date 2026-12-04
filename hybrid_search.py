"""Search by meaning and keywords, using your existing Chroma database.

Run: python hybrid_search.py "How can an employer post jobs for engineering students?"
Requires vector_search.py in the same folder and an existing vector_db.
Keyword scoring is restricted to vector candidates, exact person matches and
at most four candidates from relevant indexed URL routes.
It returns evidence candidates, not generated answers or calibrated confidence.
"""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import sys
from vector_search import MODEL, embedding_tools
from candidate_index import snapshot
from retrieval_records import named_person, event_window, choose_results
from person_lookup import profile_title_match
from engagement_routing import route_queries, route_evidence

STOP = set('a an the how can could would should my our your their its it i we you they to of on in at for from by with and or is are be do does have has will what which please me us about'.split())


class RetrievalResults(list):
    """List-compatible evidence with diagnostics even when every hit is rejected."""
    def __init__(self, rows, search_stats):
        super().__init__(rows)
        self.search_stats = search_stats


def terms(text):
    result = []
    for word in re.findall(r'[a-z0-9]+', text.lower()):
        if word in STOP:
            continue
        if len(word) > 4 and word.endswith('ies'):
            word = word[:-3] + 'y'
        elif len(word) > 3 and word.endswith('s') and not word.endswith('ss'):
            word = word[:-1]
        if len(word) > 5 and word.endswith('ing'):
            word = word[:-3]
        result.append(word)
    return result


def keyword_scores(question, documents, metadatas):
    # Weight page titles so an exact topic match helps identify the right page.
    bags = [Counter(terms(meta['title']) * 3 + terms(text))
            for text, meta in zip(documents, metadatas)]
    lengths = [sum(b.values()) for b in bags]
    average = sum(lengths) / max(len(lengths), 1) or 1
    frequency = Counter(term for bag in bags for term in bag)
    scores = []
    for bag, length in zip(bags, lengths):
        score = 0.0
        for term in set(terms(question)):
            tf = bag[term]
            if not tf:
                continue
            df = frequency[term]
            idf = math.log(1 + (len(bags) - df + 0.5) / (df + 0.5))
            score += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * length / average))
        scores.append(score)
    return scores


def retrieve(question, db, top_k=3):
    if top_k < 1:
        raise ValueError('top_k must be positive')
    db = Path(db)
    manifest_path = db / 'active_index.json'
    if not manifest_path.exists():
        raise ValueError('Build the database first: python vector_search.py index chunks.json')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('embedding_model') != MODEL:
        raise ValueError('Index embedding model does not match vector_search.py.')
    if not question.strip():
        raise ValueError('Enter a question.')
    ef, tokenizer = embedding_tools()
    if len(tokenizer.encode(question).ids) > 256:
        raise ValueError('Question is too long. Please shorten it.')
    collection, side = snapshot(str(db.resolve()), manifest['collection'])
    if not side.total:
        raise ValueError('The active database is empty.')
    limit = int(os.environ.get('NAVIGATOR_SEARCH_CANDIDATES', '20'))
    if not 1 <= limit <= 1000:
        raise ValueError('NAVIGATOR_SEARCH_CANDIDATES must be between 1 and 1000.')
    window = event_window(question)
    options = {}
    count = side.total
    if window:
        event_ids = side.event_ids(window)
        if not event_ids:
            return []
        options['where'] = {'passage_id': {'$in': event_ids}}
        count = len(event_ids)
    embedding = ef([question])
    vector = collection.query(
        query_embeddings=embedding, n_results=min(limit, count),
        include=['distances', 'documents', 'metadatas'], **options)
    ids = vector['ids'][0]
    vector_ranks = {rid: rank for rank, rid in enumerate(ids, 1)}
    distances = dict(zip(ids, vector['distances'][0]))
    candidates = {rid: (text, meta) for rid, text, meta in zip(
        ids, vector['documents'][0], vector['metadatas'][0])}
    route_candidates = set()
    route_lookups = 0
    route_lookup_status = 'not_requested'
    routes = [] if window else route_queries(question)
    if routes:
        # The scalar URL field is present in current vector_search.py indexes.
        # Older indexes without it retain semantic retrieval and a diagnostic.
        if any(meta.get('url') for _, meta in candidates.values()):
            route_lookup_status = 'searched'
            for _, urls, route_limit in routes:
                extra = collection.query(query_embeddings=embedding, n_results=min(route_limit, side.total),
                    where={'url': {'$in': urls}}, include=['distances', 'documents', 'metadatas'])
                route_lookups += 1
                for rid, text, meta, distance in zip(extra['ids'][0], extra['documents'][0],
                        extra['metadatas'][0], extra['distances'][0]):
                    if rid not in candidates:
                        route_candidates.add(rid)
                        candidates[rid] = (text, meta)
                    distances.setdefault(rid, distance)
        else:
            route_lookup_status = 'url_metadata_unavailable'
    named_ids, ambiguous_ids = (set(), set()) if window else side.named_ids(question)
    missing = sorted(named_ids - candidates.keys())
    if missing:
        extra = collection.get(ids=missing, include=['documents', 'metadatas'])
        candidates.update({rid: (text, meta) for rid, text, meta in zip(
            extra['ids'], extra['documents'], extra['metadatas'])})
    candidate_ids = list(candidates)
    documents = [candidates[rid][0] for rid in candidate_ids]
    metadatas = [candidates[rid][1] for rid in candidate_ids]
    lexical = keyword_scores(question, documents, metadatas)
    keyword_order = sorted(range(len(lexical)), key=lambda i: (-lexical[i], candidate_ids[i]))
    keyword_ranks = {candidate_ids[i]: rank for rank, i in enumerate(
        [i for i in keyword_order if lexical[i] > 0], 1)}
    stats = {'mode': 'candidate_rerank', 'index_passages': side.total,
             'candidate_limit': limit, 'vector_candidates': len(ids),
             'keyword_candidates': len(candidate_ids), 'extra_name_candidates': len(missing),
             'extra_route_candidates': len(route_candidates), 'route_lookup_queries': route_lookups,
             'route_lookup_status': route_lookup_status}
    results = []
    for rid, (text, meta) in candidates.items():
        vr, kr = vector_ranks.get(rid), keyword_ranks.get(rid)
        record = json.loads(meta.get('record_json', '{}'))
        exact = named_person(question, record) or profile_title_match(question, meta['title'])
        score = (1 / (60 + vr) if vr else 0) + (1 / (60 + kr) if kr else 0)
        sources = json.loads(meta['sources_json'])
        if not sources:
            continue
        result = {'passage_id': rid, 'text': text,
            'title': meta['title'], 'sources': sources,
            'fusion_score': score, 'keyword_rank': kr, 'vector_rank': vr,
            'cosine_similarity': 1 - distances[rid] if rid in distances else None,
            'document_id': meta['document_id'],
            'entity_id': meta.get('entity_id', meta['document_id']),
            'record': record, 'exact_name_match': exact,
            'ambiguous_contact': rid in ambiguous_ids,
            'scraped_at': meta.get('scraped_at'),
            'content_type': meta.get('content_type', 'page'), 'search_stats': stats}
        if record.get('type') == 'event':
            result['text'] += '\nEvent details: ' + meta.get('event_text', '{}')
        if record.get('type') in ('person', 'organization'):
            card = meta.get('contact_text', '')
            if card and card not in result['text']:
                result['text'] += '\n' + card
        results.append(result)
    # Existing entity deduplication runs before topic routing so its sort cannot
    # undo the broad overview's recruitment/capstone/research source diversity.
    results = choose_results(results, len(results)) if results else []
    results, routing = route_evidence(question, results)
    selected = results[:top_k]
    # Report gaps in the actual returned budget, not in discarded candidates.
    _, selected_routing = route_evidence(question, selected)
    routing['missing_topics'] = selected_routing['missing_topics']
    routing['warning'] = selected_routing['warning']
    stats['routing'] = routing
    return RetrievalResults(selected, stats)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('question')
    parser.add_argument('--db', type=Path, default=Path('vector_db'))
    parser.add_argument('--top-k', type=int, default=3)
    parser.add_argument('--json', action='store_true', help='Print structured results')
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error('--top-k must be positive.')
    try:
        results = retrieve(args.question, args.db, args.top_k)
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return
        for i, result in enumerate(results, 1):
            print(f'\nRESULT {i}: {result["title"]}')
            print(f'Keyword rank: {result["keyword_rank"]}; meaning rank: {result["vector_rank"]}')
            for source in result['sources']:
                print(f'Source: {source["url"]}')
            print(result['text'])
        print('\nEvidence candidates only. Review support before generating an answer.')
    except Exception as error:
        parser.exit(1, f'Error: {error}\n')


if __name__ == '__main__':
    main()
