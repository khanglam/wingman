"""Did an action visibly change anything? A cheap print of the window's pixels, compared cell by cell.

The window is shrunk to a grid of COLS x ROWS cells and each cell keeps its mean colour. Two prints taken before an
action, with no action of ours between them (one when the screen was read for the pass, one just before acting),
show which cells were already changing on their own: a video, a spinner, a clock, a caret. After the action those
cells are ignored, so "the screen changed" means a change the action could have caused.
"""

from __future__ import annotations

import numpy as np

COLS, ROWS = 32, 20
TOLERANCE = 6.0  # mean colour difference per cell (0-255) still counted as the same: compression, anti-aliasing


def fingerprint(image) -> np.ndarray | None:
    """The mean colour of each grid cell of a PIL image (ROWS x COLS x 3, float32), or None for no image."""
    if image is None:
        return None
    small = image.convert("RGB").resize((COLS, ROWS), resample=2)  # BILINEAR: averages the pixels under each cell
    return np.asarray(small, dtype=np.float32)


def moving(a: np.ndarray | None, b: np.ndarray | None) -> np.ndarray | None:
    """The cells that differ between two prints of the same window (True = changed), or None if they cannot be
    compared (a missing print, a window that changed size)."""
    if a is None or b is None or a.shape != b.shape:
        return None
    return np.abs(a - b).max(axis=2) > TOLERANCE


def changed(before: np.ndarray | None, after: np.ndarray | None, busy: np.ndarray | None = None) -> bool | None:
    """Whether any cell that was not already changing (busy) differs after the action. None: cannot tell."""
    diff = moving(before, after)
    if diff is None:
        return None
    if busy is not None and busy.shape == diff.shape:
        diff = diff & ~busy
    return bool(diff.any())
