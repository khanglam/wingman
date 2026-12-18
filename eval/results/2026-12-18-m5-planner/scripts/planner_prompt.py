"""A representative Planner step built with Wingman's own prompt code, from a FAKE page (no real screen).

The live text brain (live/session.py -> live/brains.py ClientBrain -> models.OllamaClient) sends three messages:
  system  = protocol.live_system_prompt(vision, coord_scale, live_max_batch)       byte-identical every pass
  user    = LiveContext.stable_text()   (the request, lessons, ...)                 same while the task runs
  user    = LiveContext.volatile_text() (app, element lines, what it did, plan)     changes each pass
Element lines come from protocol.step_elements over perception.Element objects, as on a real page; here the
elements are invented: a made-up flight-booking page in a browser, 60 elements (controls, text, browser chrome).
No screenshot (the brain reads elements as text); frame gating and engine-drawn marks are not applicable.

variant(kind, i):
  "cold"     a unique nonce starts the system prompt, so nothing of the prompt can be reused from a cache
  "newpage"  same system + stable; the page changed (field values, result rows, a status line) and one more action
  "tail"     same system + stable + page; only what it did and its plan change (the next pass on an unchanged screen)
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../../../../src")))

from wingman.live.protocol import LiveContext, live_system_prompt, step_elements  # noqa: E402
from wingman.perception import Element, Observation  # noqa: E402

REQUEST = "Book the cheapest nonstop flight from Denver to Austin on March 3 for one adult, economy, and stop before paying"
CITIES = ["Denver", "Austin", "Boise", "Tucson", "Omaha", "Reno", "Fresno", "Wichita"]
AIRLINES = ["Skyline Air", "Mesa Jet", "Prairie Wings", "Lone Star Connect", "Frontier Peak"]
SYSTEM = live_system_prompt(vision=True, coord_scale=1000, max_batch=6)  # qwen3-vl-fast: vision, 0-1000 grid


def _elements(i: int) -> list[Element]:
    """60 invented elements; i varies values and the result rows (a page that changed)."""
    r = random.Random(i)
    els, n = [], 0

    def add(role, label, value="", interactive=True, enabled=True):
        nonlocal n
        n += 1
        els.append(Element(n, role, label, value, 100 + 10 * n, 100 + 12 * n, 80, 20, interactive=interactive,
                           enabled=enabled))

    add("AXLink", "Fake Flights home")
    for t in ("Flights", "Hotels", "Cars", "Deals", "Sign in"):
        add("AXLink", t)
    add("AXStaticText", "Find your flight", interactive=False)
    add("AXRadioButton", "Round trip", "0")
    add("AXRadioButton", "One way", "1")
    add("AXTextField", "From", "Denver (DEN)" if i % 3 else "")
    add("AXTextField", "To", "Austin (AUS)" if i % 4 else "Aus")
    add("AXTextField", "Depart", "03/03" if i % 2 else "")
    add("AXPopUpButton", "Travelers", "1 adult")
    add("AXPopUpButton", "Cabin", "Economy")
    add("AXCheckBox", "Nonstop only", str(i % 2))
    add("AXButton", "Search flights")
    add("AXStaticText", f"{8 + i % 5} results, sorted by price", interactive=False)
    add("AXPopUpButton", "Sort by", "Price (lowest)")
    add("AXCheckBox", "Morning", "0")
    add("AXCheckBox", "Afternoon", "0")
    add("AXCheckBox", "Evening", "0")
    for k in range(5):  # five result rows: airline, times, price, a Select button
        dep = 6 + r.randrange(14)
        add("AXStaticText", f"{r.choice(AIRLINES)} · {dep:02d}:{r.choice(['05','20','40'])} → "
            f"{dep + 2:02d}:{r.choice(['10','35','55'])} · {r.choice(['Nonstop', '1 stop'])}", interactive=False)
        add("AXStaticText", f"${89 + r.randrange(240)}", interactive=False)
        add("AXButton", f"Select flight {k + 1}")
    add("AXLink", "Show more results")
    add("AXStaticText", "Prices include taxes and fees", interactive=False)
    for t in ("Baggage policy", "Change fees", "Privacy", "Terms", "Help center", "Contact us"):
        add("AXLink", t)
    add("AXStaticText", "© Fake Flights, a made-up site for this test", interactive=False)
    add("AXSearchField", "Search the site", "")
    add("AXButton", "Close banner")
    add("AXStaticText", "Low fares to " + r.choice(CITIES) + " this spring", interactive=False)
    content = len(els)
    # browser chrome around the page
    for t in ("Back", "Forward", "Reload"):
        add("AXButton", t)
    add("AXTextField", "Address and search bar", "fakeflights.example/search")
    for t in ("Bookmark this tab", "Extensions", "Profile", "New Tab", "Tab: Fake Flights", "Tab: Notes",
              "Downloads", "Menu"):
        add("AXButton", t)
    add("AXMenuBarItem", "File")
    add("AXMenuBarItem", "Edit")
    add("AXMenuBarItem", "View")
    while len(els) < 60:
        add("AXStaticText", f"Deal {len(els)}: {r.choice(CITIES)} from ${49 + r.randrange(100)}", interactive=False)
    obs = Observation("Google Chrome", els, geometry=None, content=content)
    return obs, step_elements(obs, with_image=False)


ACTIONS = ['clicked "One way" -> ok', 'typed "Denver" into "From" -> ok', 'typed "Austin" into "To" -> ok',
           'typed "03/03" into "Depart" -> ok', 'clicked "Nonstop only" -> ok', 'clicked "Search flights" -> page changed',
           'clicked "Sort by" -> menu opened', 'selected "Price (lowest)" in "Sort by" -> ok',
           'scrolled down 5 -> ok', 'find "nonstop" -> 4 matches']


def context(page: int, step: int) -> LiveContext:
    _, lines = _elements(page)
    recent = [f"{ACTIONS[(step + k) % len(ACTIONS)]} (pass {step + k})" for k in range(6)]
    return LiveContext(requests=[REQUEST], recent=recent, app="Google Chrome", elements=lines,
                       lessons=["On booking sites, sort by price before choosing.",
                                "Stop at the payment page and tell the user."],
                       plan=f"compare the nonstop fares, select the cheapest, stop at payment (pass {step})")


def messages(kind: str, i: int) -> list[dict]:
    """system, stable, volatile as OllamaClient._request sends them (chat roles)."""
    if kind == "cold":
        ctx, system = context(1000 + i, 1000 + i), f"[run {i}-{random.random():.6f}]\n{SYSTEM}"
    elif kind == "newpage":
        ctx, system = context(2 * i + 3, i), SYSTEM
    elif kind == "tail":
        ctx, system = context(1, i), SYSTEM
    else:
        raise ValueError(kind)
    return [{"role": "system", "content": system}, {"role": "user", "content": ctx.stable_text()},
            {"role": "user", "content": ctx.volatile_text()}]


if __name__ == "__main__":
    m = messages("tail", 0)  # page 1: the form filled in
    for x in m:
        print(f"--- {x['role']} ({len(x['content'])} chars)\n{x['content']}")
    print("element lines:", len(_elements(0)[1]))
