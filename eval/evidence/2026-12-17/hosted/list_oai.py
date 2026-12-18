import json, httpx
from wingman import secrets
r=httpx.get("https://api.openai.com/v1/models",headers={"Authorization":f"Bearer {secrets.get('openai')}"},timeout=30)
d=r.json()
json.dump(d,open("/private/tmp/claude-502/s/031750170331/scratchpad/hosted/oai_models.json","w"))
print(r.status_code, sorted(m["id"] for m in d["data"]))
