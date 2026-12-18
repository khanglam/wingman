"""Usage: python ollama_bench.py <model> <modes> <sizes> <reps> <out.jsonl>"""
import json, sys, statistics as st, subprocess
from frames import make_frame, view, uniq
from ollama_harness import OllamaDecider
model, modes, sizes, reps, out = sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(","), int(sys.argv[4]), sys.argv[5]
sizes = [int(s) if s.isdigit() else s for s in sizes]
STATES = ["blue", "red", "green", "toosoon", "result"]
d = OllamaDecider(model)
print(subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip(), "\n", subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
with open(out, "a") as f:
    for size in sizes:
        imgs = {s: view(make_frame(s), size) for s in STATES}
        for mode in modes:
            for s in STATES:
                d.decide(imgs[s], mode)
            rows = []
            for r in range(reps):
                for s in STATES:
                    res = d.decide(uniq(imgs[s]), mode)
                    res.update(repo=model, mode=mode, size=str(size), state=s, rep=r,
                               correct=(res["action"] == ("click" if s == "green" else "wait")))
                    rows.append(res); f.write(json.dumps(res) + "\n")
            tot = [x["total_ms"] for x in rows]
            fc = sum(1 for x in rows if x["state"] != "green" and x["action"] == "click")
            fcr = sum(1 for x in rows if x["state"] == "red" and x["action"] == "click")
            miss = sum(1 for x in rows if x["state"] == "green" and x["action"] != "click")
            ex = {s: next(x["detail"] for x in rows if x["state"] == s) for s in ("red", "green", "blue")}
            print(f"{model:24s} {mode:8s} {str(size):8s} ntok={rows[0]['ntok']} pre={st.median(x['pre_ms'] for x in rows):5.1f} "
                  f"ttft={st.median(x['ttft_ms'] for x in rows):6.1f} med={st.median(tot):7.1f} min={min(tot):7.1f} max={max(tot):7.1f} "
                  f"srv_prompt={st.median(x['srv_prompt_ms'] for x in rows):6.1f} srv_eval={st.median(x['srv_eval_ms'] for x in rows):6.1f} "
                  f"falseclick(non-green)={fc} red_fc={fcr} miss={miss} | {ex}", flush=True)
