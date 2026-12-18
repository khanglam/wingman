import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl
import json,glob
out=[]
q=[];calc=[]
for f in sorted(glob.glob(RUNS + '/20261218-01*/run.jsonl')):
    run=f.split('/')[-2]
    if '012412' in run: continue
    n=0
    for l in open(f):
        r=json.loads(l)
        if r.get('event')!='pass': continue
        n+=1
        p=r['prompt']
        if 'SCREENSHOT:' in p: continue
        raw=r.get('raw') or []
        complete=any('"complete": true' in x for x in raw)
        rec=dict(run=run[:15],pass_no=n,prompt=p,orig_raw=raw,orig_action=any('"action"' in x for x in raw),
                 orig_complete=complete,nudged=bool(r.get('nudged')),noact_note='HAD NO ACTION LINE' in p)
        (q if 'what-app' in run else calc).append(rec)
step=len(calc)/15
picked=q+[calc[int(i*step)] for i in range(15)]
print(len(q),len(calc),len(picked))
for i,r in enumerate(picked):
    for cut in ("\n\nNEW FROM THE USER:","\n\nFRONTMOST APP:"):
        k=r['prompt'].find(cut)
        if k>=0: break
    r['stable'],r['volatile']=r['prompt'][:k],r['prompt'][k+2:]
    assert r['stable'].startswith('WHAT THE USER ASKED'), r['prompt'][:80]
    r['id']=i
json.dump(picked,open(OUT + '/prompts.json','w'))
import collections
print(collections.Counter((r['run'][9:],r['orig_action'],r['orig_complete'],r['nudged']) for r in picked))
print(sum(not r['orig_action'] and not r['orig_complete'] for r in picked),'check-only originally')
