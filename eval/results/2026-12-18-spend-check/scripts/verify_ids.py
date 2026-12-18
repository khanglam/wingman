"""Verify each model id exists (single-model lookups, no listings printed) and print only its prices."""
import json, httpx
from wingman import secrets
oa, orr = secrets.get("openai"), secrets.get("openrouter")
assert oa and orr, "keys missing"
r = httpx.get("https://api.openai.com/v1/models/gpt-4.1-mini", headers={"Authorization": f"Bearer {oa}"}, timeout=30)
print("openai gpt-4.1-mini:", r.status_code, r.json().get("id") if r.status_code == 200 else "")
for m in ("qwen/qwen4-35b-a3b", "google/gemini-2.5-flash-lite"):
    r = httpx.get(f"https://openrouter.ai/api/v1/models/{m}/endpoints", headers={"Authorization": f"Bearer {orr}"}, timeout=30)
    print(m, r.status_code)
    if r.status_code != 200:
        continue
    d = r.json()["data"]
    print("  id", d.get("id"))
    for e in d.get("endpoints", []):
        p = e.get("pricing", {})
        print("  ", e.get("provider_name"), "in", float(p.get("prompt", 0))*1e6, "out", float(p.get("completion", 0))*1e6,
              "cache_read", p.get("input_cache_read"), "reasoning", float(p.get("internal_reasoning", 0) or 0)*1e6,
              "zdr?", e.get("supports_zdr", e.get("zdr")), "params_has_reasoning", "reasoning" in (e.get("supported_parameters") or []))
r = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {orr}"}, timeout=30)
print("key endpoint", r.status_code, "fields:", sorted(r.json().get("data", {}).keys()))
