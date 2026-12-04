"""Read-only check for legacy naming and missing crawl timestamps before reindexing."""
import argparse
import json
import re
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('input',type=Path);a=p.parse_args()
    rows=json.loads(a.input.read_text(encoding='utf-8-sig'))
    stale={r.get('url','') for r in rows if re.search(r'\bSEDTAPP\b',r.get('text',r.get('content',''))+' '+r.get('title',''),re.I)}
    print(json.dumps({'records':len(rows),'legacy_name_sources':sorted(stale),
                     'missing_scrape_timestamps':sum(not r.get('scraped_at') for r in rows),
                     'action':'Re-fetch flagged sources; do not assign a new scrape date to old data.'},indent=2))
if __name__=='__main__':main()
