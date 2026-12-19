import json
import sys

pixels = json.load(sys.stdin)
print(sum(p == [217, 69, 69] for p in pixels) / len(pixels))
