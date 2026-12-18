import httpx
from wingman import secrets
k = secrets.get("openrouter")
d = httpx.get("https://openrouter.ai/api/v1/models", headers={"Authorization": f"Bearer {k}"}, timeout=60).json()["data"]
for m in d:
    if m["id"] in ("qwen/qwen4-35b-a3b", "google/gemini-2.5-flash-lite"):
        p = m["pricing"]; print(m["id"], {k: float(v)*1e6 for k, v in p.items() if v not in (None, "")})
