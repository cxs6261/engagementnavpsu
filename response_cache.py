"""Bounded short-lived cache, with per-key in-flight coalescing via striped locks."""
from collections import OrderedDict
from copy import deepcopy
import threading
import time

class ResponseCache:
    def __init__(self, ttl=300, capacity=128):
        self.ttl,self.capacity=ttl,capacity
        self.data=OrderedDict();self.guard=threading.Lock()
        self.stripes=[threading.Lock() for _ in range(32)]

    def get_or_create(self,key,create):
        with self.stripes[hash(key)%len(self.stripes)]:
            with self.guard:
                item=self.data.get(key)
                if item and item[0]>time.monotonic():
                    self.data.move_to_end(key)
                    return deepcopy(item[1]),True
            value=create()
            if not value.get('refused'):
                with self.guard:
                    self.data[key]=(time.monotonic()+self.ttl,deepcopy(value))
                    self.data.move_to_end(key)
                    while len(self.data)>self.capacity:self.data.popitem(last=False)
            return value,False
