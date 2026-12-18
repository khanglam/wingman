"""Runs evidence/2026-12-17/pointing/dground.py unchanged, but writes its raw files and report here.

Usage: uv run python run_dground.py <out_dir> <dground args...>   then: uv run python run_dground.py <out_dir> --report
"""
import os, sys

EVID = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../evidence/2026-12-17/pointing"))
sys.path.insert(0, EVID)
out = os.path.abspath(sys.argv[1])
import pointeval as pe  # noqa: E402

pe.OUT, pe.RAW, pe.LEDGER = out, os.path.join(out, "raw"), os.path.join(out, "ledger.json")
if sys.argv[2:] == ["--report"]:
    pe.report()  # results.md / results.json from the raw files; no API calls
else:
    import dground  # noqa: E402

    sys.argv = ["dground.py"] + sys.argv[2:]
    dground.main()
