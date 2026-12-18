import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl
import json,glob,collections,statistics
rows=[]
for f in sorted(glob.glob(RUNS + '/20261218-01*/run.jsonl')):
    if '012412' in f: continue
    run=f.split('/')[-2][:15]
    n=0
    calls={}
    for l in open(f):
        r=json.loads(l)
        if r.get('event')=='e:call':
            calls.setdefault('list',[]).append(r)
        if r.get('event')!='pass': continue
        n+=1
        raw=r.get('raw') or []
        acts=[x for x in raw if '"action"' in x]
        checks=[x for x in raw if '"check"' in x]
        p=r.get('prompt','')
        rows.append(dict(run=run,i=n,lines=len(raw),acts=len(acts),checks=len(checks),finish=r.get('finish'),out=r.get('output_tokens'),
            nudged=r.get('nudged'),noact_note='HAD NO ACTION LINE' in p, image=r.get('tokens_est',{}).get('screen'),
            complete=any('"complete": true' in x for x in checks), stable_changed=r.get('stable_changed'),
            raw=raw, keys=sorted(r.keys())))
print(len(rows), rows[0]['keys'])
empty=[r for r in rows if r['acts']==0 and not r['complete']]
print('check-only (not complete):',len(empty),' complete-only:',sum(1 for r in rows if r['acts']==0 and r['complete']))
c=collections.Counter((r['finish'],r['lines']) for r in empty); print('finish/lines',c)
print('out tokens empty', sorted(r['out'] for r in empty))
print('out tokens with action', sorted((r['out'] or -1) for r in rows if r['acts']))
for key in ('i1','noact_note','nudged','stable_changed'):
    if key=='i1':
        f=lambda r:r['i']==1
    else: f=lambda r,key=key:bool(r[key])
    a=[r for r in rows if f(r)]; b=[r for r in rows if not f(r)]
    def rate(x): 
        x=[r for r in x if not r['complete']]
        return f"{sum(1 for r in x if r['acts']==0)}/{len(x)}"
    print(key,'yes',rate(a),'no',rate(b))
# by run
for run in sorted(set(r['run'] for r in rows)):
    x=[r for r in rows if r['run']==run]
    print(run, ''.join('A' if r['acts'] else ('C' if r['complete'] else '.') for r in x))
