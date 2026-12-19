"""Practice a reviewed model-authored route planner locally, then transfer and test in Chrome.

uv run --with playwright python -m uat.bench_navigation /tmp/wingman-navigation
"""

import argparse
import base64
import json
import shutil
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from wingman.learning import practice

from .bench_tidewatch import GAME, KEYS
from .compare_tidewatch import grade

DRAFTS = GAME.parent / "navigation"
SKILL = "Tidewatch route"


def board(page, seed):
    page.goto((GAME / "index.html").as_uri() + f"?seed={seed}")
    page.wait_for_function("document.querySelector('#clock').textContent.includes('Turn')")
    return base64.b64encode(page.locator("#map").screenshot()).decode()


def train(page, root, contract, first, source=None):
    folder = root / contract
    folder.mkdir()
    cases = []
    pins = [806] if contract == "ore" else []
    for seed in [*range(first, first + 16), *pins]:
        path = folder / f"{seed}.b64"
        path.write_text(board(page, seed))
        cases.append(dict(seed=seed, path=str(path)))
    evaluator = (DRAFTS / "evaluator.py").read_text()
    config = dict(CASES=cases, CONTRACT=contract, REFERENCE=str(root / "reference.b64"),
                  REFEREE=str(root / "grade.js"), KEYS=KEYS)
    with (folder / "grader.py").open("x") as file:
        file.write(evaluator)
        for key, value in config.items():
            file.write(f"\n{key} = {value!r}")
    if source:
        practice(folder, skill=SKILL, action="copy", file="route.py", source_task=source.name)
    else:
        shutil.copyfile(DRAFTS / "route.py", folder / "route.py")
    result = practice(folder, skill=SKILL, action="compare", file="route.py", grader="grader.py",
                      regression_seeds=pins, lesson=f"Plan delivery of {contract} from two rendered maps.")
    (folder / "assessment.json").write_text(json.dumps(result, indent=2))
    print(contract, result["reason"], result["scores"], flush=True)
    if not result["success"]:
        raise RuntimeError(f"Rejected {contract} planner. See {folder / 'assessment.json'}")
    (folder / "route.py").unlink()
    return folder


def play(page, folder, seed):
    screen = board(page, seed)
    data = dict(reference=(folder.parent / "reference.b64").read_text(), screen=screen, contract=folder.name)
    start = time.monotonic()
    answer = practice(folder, skill=SKILL, action="apply", input_json=json.dumps(data))
    sequence = answer["result"]
    elapsed = round(1000 * (time.monotonic() - start), 1)
    if not isinstance(sequence, str) or len(sequence) > 120 or any(k not in KEYS for k in sequence):
        raise ValueError("Invalid key sequence")
    for symbol in sequence:
        page.keyboard.press("Space" if symbol == "." else KEYS[symbol])
    page.keyboard.press("Escape")
    with page.expect_download() as download:
        page.locator("#save").click()
    path = folder / f"run-{seed}.json"
    download.value.save_as(path)
    record = json.loads(path.read_text())
    if record["seed"] != seed or record["keys"] != [KEYS[k] for k in sequence]:
        raise AssertionError("Exported gameplay did not match the submitted keys")
    result = grade(record)
    result.update(contract=folder.name, planning_ms=elapsed, active=answer["active"])
    result["success"] = (result["items"] == [folder.name] and not result["deaths"]
                         and not result["invalid"] and not result["blocked"])
    print(seed, folder.name, result["turns"], elapsed, result["success"], flush=True)
    return result


def main(root):
    root.mkdir()
    for name in ("grade.js", "world.js"):
        shutil.copyfile(GAME / name, root / name)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 760}, offline=True)
        (root / "reference.b64").write_text(board(page, 17))
        fish = train(page, root, "fish", 501)
        ore = train(page, root, "ore", 601, fish)
        results = []
        for folder, first in ((fish, 1001), (ore, 1101)):
            for seed in range(first, first + 10):
                results.append(play(page, folder, seed))
        browser.close()
    (root / "results.json").write_text(json.dumps(results, indent=2))
    if not all(row["success"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    main(parser.parse_args().out.resolve())
