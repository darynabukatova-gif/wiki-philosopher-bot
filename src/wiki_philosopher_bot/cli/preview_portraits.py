"""Read-only bounded portrait audit. Outputs only outside the input data folder."""
import argparse
import hashlib
import json
from pathlib import Path
from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.portraits import PortraitResolver
from wiki_philosopher_bot.utils import RateLimiter


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-folder',type=Path,required=True)
    p.add_argument('--qid',action='append',required=True)
    p.add_argument('--json',type=Path,required=True)
    a=p.parse_args(argv)
    folder=a.data_folder.resolve(); output=a.json.resolve()
    if output==folder or folder in output.parents or len(a.qid)>5:
        p.error('output must be outside data folder; maximum five QIDs')
    path=folder/'database.jsonl'; before=hashlib.sha256(path.read_bytes()).hexdigest()
    database=load_database(path.name,str(folder))
    resolver=PortraitResolver(limiter=RateLimiter(2))
    records=[]
    for qid in a.qid:
        matches=[e for e in database.values() if e.get('wikidata',{}).get('qid')==qid]
        if len(matches)!=1:
            p.error('QID must identify one canonical record')
        records.append(resolver.resolve(qid))
    after=hashlib.sha256(path.read_bytes()).hexdigest()
    if after!=before:
        raise RuntimeError('database changed during preview')
    output.write_text(json.dumps({'read_only':True,'sha256_before':before,'sha256_after':after,'records':records},indent=2)+'\n')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
