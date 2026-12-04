"""Reuse immutable Chroma snapshots and BM25 statistics until collection changes."""
from collections import Counter, defaultdict
from functools import lru_cache
import math

class KeywordIndex:
    def __init__(self, documents, metadatas, terms):
        bags=[Counter(terms(m['title'])*3+terms(t)) for t,m in zip(documents,metadatas)]
        self.lengths=[sum(b.values()) for b in bags]
        self.average=sum(self.lengths)/max(len(bags),1) or 1
        self.postings=defaultdict(list)
        for i,bag in enumerate(bags):
            for term,tf in bag.items():self.postings[term].append((i,tf))
        self.n=len(bags)

    def score(self, query_terms, indices=None):
        scores=defaultdict(float)
        allowed=None if indices is None else set(indices)
        for term in set(query_terms):
            posting=self.postings.get(term,[])
            idf=math.log(1+(self.n-len(posting)+0.5)/(len(posting)+0.5))
            for i,tf in posting:
                if allowed is not None and i not in allowed:continue
                scores[i]+=idf*tf*2.5/(tf+1.5*(0.25+0.75*self.lengths[i]/self.average))
        return [scores[i] for i in (range(self.n) if indices is None else indices)]


@lru_cache(maxsize=2)
def snapshot(db_path, collection_name):
    import chromadb
    from hybrid_search import terms
    client=chromadb.PersistentClient(path=db_path,settings=chromadb.Settings(anonymized_telemetry=False))
    collection=client.get_collection(collection_name,embedding_function=None)
    corpus=collection.get(include=['documents','metadatas'])
    return collection,corpus,KeywordIndex(corpus['documents'],corpus['metadatas'],terms)
