import ssl, truststore, httpx, json
ctx=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
c=httpx.Client(verify=ctx,timeout=30)
r=c.get("https://openrouter.ai/api/v1/models")
print(r.status_code, r.headers.get("content-type"), len(r.content))
if r.status_code==200:
    json.dump(r.json(),open("/private/tmp/claude-502/s/031750170331/scratchpad/hosted/or_models.json","w"))
else: print(r.text[:500])
