import os
import sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
H.setup("keyread")
u = H.or_key_usage()
p = H.SC / "out" / "keyreads.json"
reads = json.loads(p.read_text()) if p.exists() else []
reads.append([time.time(), sys.argv[1] if len(sys.argv) > 1 else "", u]); p.write_text(json.dumps(reads))
print(sys.argv[1:], "delta vs previous read:", (u - reads[-2][2]) if len(reads) > 1 else None)
