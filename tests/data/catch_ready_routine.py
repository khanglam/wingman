def run(w):
    b = w.find(role="Button", text="Start")
    if not b:
        w.fail("no Start button on screen")
    w.click(b[0])
    w.wait_change()
    pf = w.find(role="Image", text="Catch playfield")
    if not pf:
        w.fail("no playfield image after Start")
    pf = pf[0]
    gw = max(8, int(pf.w)); gh = max(8, int(pf.h))
    x0 = int(pf.x - pf.w / 2); y0 = int(pf.y - pf.h / 2)
    w.note(f"playfield {gw}x{gh} at {x0},{y0}")
    held = None
    for _ in range(900):
        if not w.find(role="StaticText", text="Ready"):
            break
        grid = w.pixels(x0, y0, gw, gh)
        reds = []
        greens = []
        for yy in range(0, gh, 4):
            for xx in range(0, gw, 4):
                r, g, bl = grid.at(xx, yy)
                if r > 140 and g < 90 and bl < 90:
                    reds.append((xx, yy))
                elif g > 140 and r < 90 and bl < 90:
                    greens.append((xx, yy))
        px = gw / 2.0
        if greens:
            px = sum(p[0] for p in greens) / len(greens)
        want = None
        if reds:
            low = max(p[1] for p in reds)
            near = [p for p in reds if p[1] >= low - 8]
            tx = sum(p[0] for p in near) / len(near)
            if tx < px - 10:
                want = "left"
            elif tx > px + 10:
                want = "right"
        if want != held:
            if held:
                w.key_up(held)
            if want:
                w.key_down(want)
            held = want
        w.wait(0.03)
    if held:
        w.key_up(held)
    w.wait(0.6)
    txt = w.texts()
    w.note("end screen: " + " | ".join(txt[:14]))
    if w.find(role="Button", text="Start") or not w.find(role="StaticText", text="Ready"):
        w.done("time is up; screen now shows: " + " | ".join(txt[:10]))
    w.fail("game still running after the loop ended")
