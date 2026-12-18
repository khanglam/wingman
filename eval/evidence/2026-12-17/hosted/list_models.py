import json, httpx
from wingman import secrets
D="/private/tmp/claude-502/s/031750170331/scratchpad/hosted/"
out={}
for p,url in [("openai","https://api.openai.com/v1/models"),("openrouter","https://openrouter.ai/api/v1/models")]:
    k=secrets.get(p)
    r=httpx.get(url,headers={"Authorization":f"Bearer {k}"},timeout=30)
    print(p,r.status_code)
    out[p]=r.json() if r.status_code==200 else {"status":r.status_code}
# key check for openrouter
k=secrets.get("openrouter")
r=httpx.get("https://openrouter.ai/api/v1/key",headers={"Authorization":f"Bearer {k}"},timeout=30)
print("openrouter /key",r.status_code, json.dumps(r.json())[:600] if r.status_code==200 else r.text[:200])
json.dump(out,open(D+"models_raw.json","w"))
