"""Measure real HTTP latency. Start serve.py first; no benchmark uses a mock model.
Example: python benchmark_latency.py --base http://127.0.0.1:8008 --runs 5
"""
import argparse
import json
import statistics
import time
import urllib.request

QUERIES=['How do I post a job?','How do I attend a career fair?',
         'Is there a college of engineering career fair?','How do I host an information session?',
         'How can my company sponsor a capstone project?']

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',default='http://127.0.0.1:8008')
    p.add_argument('--runs',type=int,default=1)
    p.add_argument('--allow-cache',action='store_true',help='Allow generated-answer cache; default measures uncached answers')
    p.add_argument('--question',action='append',help='Use custom questions instead of the preset set')
    a=p.parse_args()
    if a.runs<1:p.error('runs must be positive')
    rows=[]
    for q in a.question or QUERIES:
        for run in range(a.runs):
            started=time.perf_counter()
            req=urllib.request.Request(a.base.rstrip('/')+'/ask',data=json.dumps({'question':q, 'use_cache':a.allow_cache}).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=90) as r:out=json.load(r)
            rows.append({'question':q,'run':run+1,'elapsed_ms':round((time.perf_counter()-started)*1000,2),
                         'method':out.get('method'),'timings_ms':out.get('timings_ms'),
                         'sources':len(out.get('citations',[])),'refused':out.get('refused'),
                         'status':out.get('status'),'answer_kind':out.get('answer_kind'),'search_stats':out.get('search_stats'),
                         'prompt_stats':out.get('prompt_stats')})
    values=sorted(r['elapsed_ms'] for r in rows)
    print(json.dumps({'cache_allowed':a.allow_cache,'rows':rows,'summary':{'requests':len(rows),'median_ms':statistics.median(values),
                        'p95_ms':values[max(0,__import__('math').ceil(.95*len(values))-1)],'max_ms':max(values)}},indent=2))
if __name__=='__main__':main()
