"""Pixel searches run in numpy inside Wingman, at full resolution, behind an object routine code can only read
plain values from."""

import time

import numpy as np
import pytest

from wingman.routines import RoutineError, validate
from wingman.world import PixelGrid

RED_HERE, RED_THERE, GREEN = (234, 51, 35), (255, 18, 18), (40, 200, 60)


def catch_frame():
    """A 480x360 pt canvas at 2x: a red square near the top, a red one lower down, a green paddle at the bottom."""
    rgb = np.full((720, 960, 3), 250, dtype=np.uint8)
    rgb[100:140, 200:240] = RED_HERE      # (100..120, 50..70) pt
    rgb[400:440, 600:640] = RED_THERE     # (300..320, 200..220) pt
    rgb[680:700, 380:580] = GREEN         # paddle (190..290, 340..350) pt
    return PixelGrid(10.0, 20.0, 2.0, rgb, scale=2.0)  # the region starts at (10, 20) on screen


def test_box_on_a_480x360_region_takes_milliseconds_and_builds_no_tuples():
    grid = catch_frame()
    started = time.perf_counter()
    for _ in range(10):
        grid.box(GREEN)
    took = (time.perf_counter() - started) / 10
    assert took < 0.02  # a Python loop over the tuples took tens of milliseconds
    assert grid._rows is None  # searched only: no tuples were made


def test_searches_return_screen_points():
    grid = catch_frame()
    assert grid.box(GREEN) == (200.0, 360.0, 100.0, 10.0)
    assert grid.centroid(GREEN) == (250.0, 365.0)
    assert grid.lowest([RED_HERE, RED_THERE]) == (320.0, 239.75)  # the lower red square, its bottom pixel row
    assert grid.highest([RED_HERE, RED_THERE]) == (120.0, 70.25)
    assert grid.count(GREEN) == 100 * 10 // (2 * 2)  # points of the grid (step 2)
    assert grid.box((0, 0, 255)) is None and grid.centroid((0, 0, 255)) is None and grid.lowest((0, 0, 255)) is None


def test_one_scan_for_a_list_of_colours_and_a_capped_point_list():
    grid = catch_frame()
    both = grid.find_color([RED_HERE, RED_THERE], tol=40)
    assert len(both) == 2 * (20 // 2) * (20 // 2) and all(isinstance(v, float) for p in both for v in p)
    assert len(grid.find_color([RED_HERE, RED_THERE], limit=7)) == 7
    assert grid.at(120, 80) == RED_HERE and isinstance(grid.at(120, 80)[0], int)


def test_rows_are_built_on_request_as_plain_tuples():
    grid = catch_frame()
    rows = grid.rows
    assert isinstance(rows, tuple) and isinstance(rows[0][0], tuple) and type(rows[0][0][0]) is int
    assert (grid.width, grid.height) == (240, 180)


@pytest.mark.parametrize("code", ["def run(w):\n    w.pixels(0, 0, 9, 9)._rgb\n",
                                  "def run(w):\n    w.pixels(0, 0, 9, 9)._mask((1, 2, 3), 9)\n"])
def test_the_array_is_out_of_reach_of_routine_code(code):
    with pytest.raises(RoutineError):
        validate(code)


# ---------------------------------------------------------------- lean real-time loops


def test_a_slow_pixel_loop_gets_its_loop_rate_as_a_repair_fact():
    from fakes import FakeApp, FakeModel, make_world
    from wingman.develop import develop, loop_rate
    from wingman.routines import API_DOC
    from wingman.sims import SimClock

    class Pixels:
        def window(self, pid):
            return (0.0, 0.0, 100.0, 100.0)

        def grab(self, pid, region=None):
            from wingman.pixels import WindowFrame

            return WindowFrame(np.full((20, 20, 3), 200, dtype=np.uint8), *region, 0.0)

    app = FakeApp()
    app.add("AXImage", "Catch playfield")
    app.add("AXStaticText", "Score 0")
    clock = SimClock()

    def world(memory):
        w = make_world(app, clock=clock, memory=memory)
        w._pixels = Pixels()
        return w

    slow = ('```python\ndef run(w):\n    for i in range(40):\n        pf = w.find(text="Catch playfield")[0]\n'
            '        w.find(text="Score")\n        w.pixels(0, 0, 10, 10)\n        w.wait(0.2)\n'
            '    w.fail("missed most")\n```')
    coder = FakeModel([slow, slow.replace("missed most", "still slow")])
    develop(coder, "play catch", world, 2)
    repair = coder.prompts[1][1]
    assert "LOOP RATE: your loop ran 5.0 rounds a second with 2.0 element reads per round; a lean loop reaches 30" \
        in repair
    lean = make_world(app, clock=SimClock())
    lean.pixel_reads, lean.element_reads = 900, 2
    assert loop_rate(lean, 30.0) == ""  # 30 rounds a second: nothing to say
    assert "Keys reach the app without\nclicking the canvas" in API_DOC and "elements rarely" in API_DOC
