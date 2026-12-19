"""Visual Tidewatch planner. Reviewed Sol draft with the game clock fixed to count acceptance."""

import base64
import io
import json
import sys

from PIL import Image

data = json.load(sys.stdin)


def tiles(key):
    im = Image.open(io.BytesIO(base64.b64decode(data[key]))).convert("RGB")
    w, h = im.size
    dy = w / 15 if abs(h - w * 11 / 15) <= 3 else h / 11
    return {
        (x, y): list(
            im.crop(
                (
                    round(x * w / 15),
                    round(y * dy),
                    round((x + 1) * w / 15),
                    round((y + 1) * dy),
                )
            )
            .resize((48, 48), Image.Resampling.NEAREST)
            .getdata()
        )
        for y in range(11)
        for x in range(15)
    }


ref, screen = tiles("reference"), tiles("screen")
floor = set().union(
    *(
        set(ref[p])
        for p in [(2, 1), (3, 1), (4, 1), (9, 1), (2, 2), (3, 2), (4, 2), (8, 3)]
    )
)


def template(pos, box=(5, 3, 43, 46), ignore=floor):
    x0, y0, x1, y1 = box
    tile = ref[pos]
    return [
        (i, tile[i])
        for y in range(y0, y1)
        for x in range(x0, x1)
        if tile[i := y * 48 + x] not in ignore
    ]


def score(tile, pattern):
    return sum(tile[i] == color for i, color in pattern) / max(1, len(pattern))


contract = data["contract"]
board = template((7, 8))
resource = template((1, 1) if contract == "fish" else (13, 2))
start = max(screen, key=lambda p: score(screen[p], board))
goal = max(screen, key=lambda p: score(screen[p], resource))

tree = template((6, 1))
bridge = template((3, 5), (6, 3, 41, 45))
flood = template((11, 5), (6, 10, 42, 46), floor | set(ref[3, 5]))
enemy = template((1, 3), (17, 2, 31, 17))
badges = [enemy, template((1, 3)), template((13, 3))]
open_tiles = [bridge] + [template(p) for p in [(7, 3), (7, 5), (5, 8), (9, 8), (11, 7)]]
sample = [y * 48 + x for y in range(3, 46, 3) for x in range(3, 46, 3)]
steps = [(0, -1, "U"), (0, 1, "D"), (-1, 0, "L"), (1, 0, "R")]
enemies, walkable = set(), set()
for p, tile in screen.items():
    if any(score(tile, t) >= 0.78 for t in badges):
        enemies.add(p)
    elif score(tile, flood) < 0.72 and score(tile, tree) < 0.75:
        if sum(tile[i] in floor for i in sample) > len(sample) * 0.55 or any(
            score(tile, t) >= 0.76 for t in open_tiles
        ):
            walkable.add(p)


def plan():
    if score(screen[start], board) < 0.60 or score(screen[goal], resource) < 0.60:
        return ""
    if start in enemies or goal in enemies:
        return ""
    walkable.update((start, goal))
    prefix = "1" if contract == "fish" else "2"
    threat = {p: [0, 0] for p in walkable}
    for x, y in enemies:
        kind = max(
            range(2),
            key=lambda i: (
                score(screen[x, y], badges[i + 1]),
                i == (contract != "fish"),
            ),
        )
        for dx, dy, _ in steps:
            p = (x + dx, y + dy)
            if p in threat:
                threat[p][kind] += 1

    damage = {
        p: tuple(3 * crabs * (t % 3 == 0) + 5 * wolves * (t % 2 == 0) for t in range(6))
        for p, (crabs, wolves) in threat.items()
    }
    moves = {
        (x, y): [
            ((x + dx, y + dy), key)
            for dx, dy, key in steps
            if (x + dx, y + dy) in walkable
        ]
        for x, y in walkable
    }

    # First gather → two replenishment turns → second gather → return.
    outbound, wait_one, wait_two, ready, inbound = range(5)
    initial = (start, outbound, True, 24)
    frontier = {initial: prefix}
    seen = {(1, initial)}
    # Accepting the contract consumes turn one. Enemies repeat every six turns.
    # Stay inside the first tide so the observed bridge layout is still valid.
    for turn in range(2, 43):
        following = {}
        finished = []
        tick = turn % 6
        for (p, phase, tonic, hp), path in frontier.items():
            wait_phase = phase + 1 if phase in (wait_one, wait_two) else phase
            actions = [(p, ".", wait_phase)]
            if phase in (outbound, inbound):
                actions.extend((q, key, phase) for q, key in moves[p])
            if p == goal and phase in (outbound, ready):
                actions.append((p, "E", phase + 1))
            if p == start and phase == inbound:
                finished.append((hp, tonic, path + "E"))
                continue
            if tonic and hp < 24:
                actions.append((p, "Q", wait_phase))
            for q, key, next_phase in actions:
                heal = key == "Q"
                remaining = min(24, hp + 12 * heal) - damage[q][tick]
                if remaining <= 0:
                    continue
                state = (q, next_phase, tonic and not heal, remaining)
                marker = (tick, state)
                if marker not in seen:
                    seen.add(marker)
                    following[state] = path + key
        if finished:
            return max(finished, key=lambda r: r[:2])[2]
        if not following:
            break
        frontier = following
    return ""


json.dump(plan(), sys.stdout)
