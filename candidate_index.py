"""Cached name/date lookups; ordinary page text is never loaded as a corpus.

One metadata-only, paginated read per immutable collection indexes people/events.
Normal queries read text only for the vector candidates and exact name matches.
"""
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import json
import re

from retrieval_records import TZ
from person_lookup import name_aliases


def words(text):
    return tuple(re.findall(r'\w+', text.casefold()))


class SideIndex:
    def __init__(self, collection, batch_size=1000):
        self.total = collection.count()
        self.names = defaultdict(dict)
        self.events = defaultdict(list)
        self.name_lengths = set()
        self.detail_lengths = {}
        self.metadata_rows = 0
        offset = 0
        while True:
            batch = collection.get(
                where={'content_type': {'$in': ['person', 'event']}},
                include=['metadatas'], limit=batch_size, offset=offset)
            ids = batch['ids']
            for rid, meta in zip(ids, batch['metadatas']):
                self.metadata_rows += 1
                record = json.loads((meta or {}).get('record_json', '{}'))
                if record.get('type') == 'person':
                    aliases = name_aliases(record.get('name', ''))
                    if not aliases:
                        continue
                    # Multiple embedding slices of one contact card need one fetch.
                    signature = (record.get('profile_url', ''),
                                 tuple(record.get('emails', [])),
                                 tuple(record.get('phones', [])))
                    self.detail_lengths[rid] = len(str(record.get('details') or ''))
                    for alias in aliases:
                        previous = self.names[alias].get(signature)
                        if previous is None or self.detail_lengths[rid] > self.detail_lengths[previous]:
                            self.names[alias][signature] = rid
                        self.name_lengths.add(len(alias))
                elif record.get('type') == 'event':
                    if str(record.get('status', '')).endswith(('EventCancelled', 'EventPostponed')):
                        continue
                    value = record.get('start_at')
                    if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}(?:T|$)', value):
                        continue
                    try:
                        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                        day = parsed.astimezone(TZ).date() if parsed.tzinfo else parsed.date()
                    except ValueError:
                        continue
                    self.events[day].append(rid)
            offset += len(ids)
            if len(ids) < batch_size:
                break
        self.event_days = sorted(self.events)

    def named_ids(self, question):
        """Probe question n-grams, not every person's name."""
        tokens = words(question)
        found = set()
        ambiguous = set()
        for length in self.name_lengths:
            for start in range(len(tokens) - length + 1):
                matches = self.names.get(tokens[start:start + length])
                if matches:
                    found.update(matches.values())
                    if len(matches) > 1:
                        ambiguous.update(matches.values())
        return found, ambiguous

    def event_ids(self, window):
        left = bisect_left(self.event_days, window[0])
        right = bisect_left(self.event_days, window[1])
        return [rid for day in self.event_days[left:right] for rid in self.events[day]]


@lru_cache(maxsize=2)
def snapshot(db_path, collection_name):
    import chromadb
    client = chromadb.PersistentClient(
        path=db_path, settings=chromadb.Settings(anonymized_telemetry=False))
    collection = client.get_collection(collection_name, embedding_function=None)
    return collection, SideIndex(collection)
