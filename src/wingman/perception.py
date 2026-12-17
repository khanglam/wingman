"""What the agent sees: a screenshot of the main display plus the Accessibility tree of the frontmost app.

The Accessibility tree is the fast, exact channel (real buttons and fields with labels and positions).
The screenshot, with each element's id drawn on it, is for vision models and for UIs the tree doesn't cover.
"""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

INTERACTIVE_ROLES = {
    "AXButton", "AXTextField", "AXTextArea", "AXSearchField", "AXSecureTextField", "AXLink", "AXCheckBox",
    "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXMenuBarItem", "AXComboBox",
    "AXSlider", "AXTab", "AXTabButton", "AXDisclosureTriangle", "AXIncrementor", "AXColorWell", "AXCell",
    "AXRow", "AXImage",
}
TEXT_ROLES = {"AXStaticText", "AXHeading"}
# Chromium browsers build their web-page accessibility tree only when asked, and asynchronously.
CHROMIUM_BUNDLES = {"com.google.Chrome", "com.google.Chrome.canary", "com.brave.Browser", "com.microsoft.edgemac",
                    "company.thebrowser.Browser", "com.vivaldi.Vivaldi", "org.chromium.Chromium", "com.operasoftware.Opera"}


@dataclass
class Element:
    id: int
    role: str
    label: str
    value: str
    x: float  # points, global top-left origin
    y: float
    w: float
    h: float
    interactive: bool = True
    ref: object = field(default=None, repr=False, compare=False)

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def line(self, geo: "Geometry | None" = None) -> str:
        """'[12] Button "Send" @640,300' - with `geo`, the centre in screenshot pixels, so the model can reason
        about layout (rows, grids, "the one on the left") even when elements have no label."""
        role = self.role.removeprefix("AX")
        s = f"[{self.id}] {role}"
        if self.label:
            s += f' "{_clip(self.label, 70)}"'
        if self.value and self.value != self.label:
            s += f" value={_clip(self.value, 50)!r}"
        if self.interactive and not self.label and not self.value:
            s += " (no label, empty)"
        if geo is not None:
            cx, cy = geo.to_image(*self.center)
            s += f" @{cx:.0f},{cy:.0f}"
        return s


def _clip(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass
class Geometry:
    """Maps between screenshot pixels (what the model sees) and screen points (what CGEvent uses)."""

    image_w: int
    image_h: int
    points_w: float
    points_h: float
    origin_x: float = 0.0  # where the captured area starts on screen (points): 0,0 for the whole display,
    origin_y: float = 0.0  # a window's top-left corner when only that window was captured

    def to_points(self, x: float, y: float) -> tuple[float, float]:
        return (self.origin_x + x * self.points_w / self.image_w,
                self.origin_y + y * self.points_h / self.image_h)

    def to_image(self, px: float, py: float) -> tuple[float, float]:
        return ((px - self.origin_x) * self.image_w / self.points_w,
                (py - self.origin_y) * self.image_h / self.points_h)


@dataclass
class Observation:
    app: str
    elements: list[Element]
    geometry: Geometry | None = None
    image_jpeg: bytes | None = None
    pid: int | None = None

    def element(self, eid: int) -> Element | None:
        return next((e for e in self.elements if e.id == eid), None)

    def element_at(self, px: float, py: float) -> Element | None:
        hits = [e for e in self.elements if e.interactive and e.contains(px, py)]
        return min(hits, key=lambda e: e.w * e.h, default=None)


def resize_to_width(img: Image.Image, width: int) -> Image.Image:
    if img.width <= width:
        return img
    return img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)


def draw_marks(img: Image.Image, elements: list[Element], geo: Geometry) -> Image.Image:
    """Set-of-Marks: outline each interactive element and label it with its id. Small models click far more
    accurately when they can say "element 12" instead of guessing pixel coordinates."""
    out = img.copy()
    draw = ImageDraw.Draw(out)
    font = ImageFont.load_default(size=13)
    for e in elements:
        if not e.interactive:
            continue
        x0, y0 = geo.to_image(e.x, e.y)
        x1, y1 = geo.to_image(e.x + e.w, e.y + e.h)
        if x1 < 0 or y1 < 0 or x0 > img.width or y0 > img.height:
            continue
        draw.rectangle([x0, y0, x1, y1], outline=(255, 0, 128), width=1)
        x0, y0 = max(x0, 0), max(y0, 0)  # keep the id visible for elements scrolled partly off screen
        tag = str(e.id)
        tw = draw.textlength(tag, font=font) + 4
        draw.rectangle([x0, y0, x0 + tw, y0 + 15], fill=(255, 0, 128))
        draw.text((x0 + 2, y0), tag, fill=(255, 255, 255), font=font)
    return out


def to_jpeg(img: Image.Image, quality: int = 80) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


class MacObserver:
    def __init__(self, screenshot_width: int = 1280, max_elements: int = 150, max_text: int = 60, budget_s: float = 1.5):
        self.screenshot_width = screenshot_width
        self.max_elements = max_elements
        self.max_text = max_text
        self.budget_s = budget_s
        self._manual_ax_pids: set[int] = set()

    def observe(self, vision: bool, pid: int | None = None) -> Observation:
        """The frontmost app, or the app with `pid` (even in the background) when given."""
        app_name, front_pid = frontmost_app()
        if pid is not None and pid != front_pid:
            app_name = app_name_for(pid)
            if not app_name:
                pid = None
        if pid is None:
            app_name, pid = frontmost_app()
        elements = self._elements(pid) if pid else []
        obs = Observation(app=app_name, elements=elements, pid=pid)
        if vision:
            raw = capture_main_display()
            import Quartz

            bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
            img = resize_to_width(raw, self.screenshot_width)
            geo = Geometry(img.width, img.height, bounds.size.width, bounds.size.height)
            obs.geometry = geo
            obs.image_jpeg = to_jpeg(draw_marks(img, elements, geo))
        return obs

    def _elements(self, pid: int) -> list[Element]:
        from ApplicationServices import AXUIElementCreateApplication

        app = AXUIElementCreateApplication(pid)
        if pid not in self._manual_ax_pids:
            self._manual_ax_pids.add(pid)
            if _enable_web_accessibility(app, pid):
                _wait_for_web_area(app, timeout=2.5)

        page: list = []   # (role, element, interactive) inside a web page: listed first
        app_ui: list = []  # the app's own windows, toolbars, sheets
        menus: list = []   # the menu bar: listed last
        deadline = time.monotonic() + self.budget_s
        counts = {"interactive": 0, "text": 0}

        def visit(el, depth: int, bucket: list) -> None:
            if depth > 40 or time.monotonic() > deadline:
                return
            role = _ax(el, "AXRole") or ""
            if role == "AXWebArea":
                bucket = page
            interactive = role in INTERACTIVE_ROLES
            is_text = role in TEXT_ROLES
            if (interactive and counts["interactive"] < self.max_elements) or (is_text and counts["text"] < self.max_text):
                e = _make_element(el, role, 0, interactive)
                if e is not None:
                    bucket.append(e)
                    counts["interactive" if interactive else "text"] += 1
            if role in ("AXMenuBarItem",):
                return  # don't expand closed menus
            for child in _ax(el, "AXChildren") or []:
                visit(child, depth + 1, bucket)

        window = _ax(app, "AXFocusedWindow") or next(iter(_ax(app, "AXWindows") or []), None)
        if window is not None:
            visit(window, 0, app_ui)
        for sheet_or_menu in _ax(app, "AXChildren") or []:
            if _ax(sheet_or_menu, "AXRole") in ("AXMenu", "AXSheet"):
                visit(sheet_or_menu, 0, app_ui)
        menubar = _ax(app, "AXMenuBar")
        if menubar is not None:
            for item in _ax(menubar, "AXChildren") or []:
                visit(item, 0, menus)
        out = page + app_ui + menus
        for i, e in enumerate(out, 1):
            e.id = i
        return out


def _enable_web_accessibility(app, pid: int) -> bool:
    """Ask a Chromium browser or Electron app to build its web accessibility tree. True if we asked a browser."""
    from AppKit import NSRunningApplication
    from ApplicationServices import AXUIElementSetAttributeValue
    from CoreFoundation import kCFBooleanTrue

    AXUIElementSetAttributeValue(app, "AXManualAccessibility", kCFBooleanTrue)  # Electron
    running = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if running is None or str(running.bundleIdentifier() or "") not in CHROMIUM_BUNDLES:
        return False
    # Chrome answers with an error code but still switches its web accessibility on, ~1-2 s later.
    AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", kCFBooleanTrue)
    return True


def _wait_for_web_area(app, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        window = _ax(app, "AXFocusedWindow")
        if window is not None and _find_role(window, "AXWebArea", 40):
            return True
        time.sleep(0.15)
    return False


def _find_role(el, role: str, depth: int) -> bool:
    if _ax(el, "AXRole") == role:
        return True
    if depth <= 0:
        return False
    return any(_find_role(c, role, depth - 1) for c in (_ax(el, "AXChildren") or []))


def _ax(el, attr: str):
    from ApplicationServices import AXUIElementCopyAttributeValue

    err, value = AXUIElementCopyAttributeValue(el, attr, None)
    return value if err == 0 else None


def _make_element(el, role: str, eid: int, interactive: bool) -> Element | None:
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType

    pos, size = _ax(el, "AXPosition"), _ax(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    ok2, s = AXValueGetValue(size, kAXValueCGSizeType, None)
    if not (ok1 and ok2) or s.width < 2 or s.height < 2:
        return None
    label = next((str(v) for a in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp")
                  if (v := _ax(el, a)) not in (None, "")), "")
    value = _ax(el, "AXValue")
    value = str(value) if isinstance(value, (str, int, float)) else ""
    if not interactive and not (label or value):
        return None
    return Element(eid, role, label, value, p.x, p.y, s.width, s.height, interactive, el)


def frontmost_app() -> tuple[str, int | None]:
    from AppKit import NSDate, NSRunLoop, NSWorkspace

    # NSWorkspace only learns about app switches by processing notifications on the run loop. A CLI has no
    # running run loop, so without this pump the answer stays frozen at whatever was in front at startup.
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return "", None
    return str(app.localizedName()), int(app.processIdentifier())


def app_name_for(pid: int) -> str:
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return "" if app is None or app.isTerminated() else str(app.localizedName())


def pid_for_app(name: str, timeout: float = 3.0) -> int | None:
    """The process of a running app by name ("Notes", "Google Chrome"), waiting for it to launch."""
    from AppKit import NSDate, NSRunLoop, NSWorkspace

    wanted = name.lower().removesuffix(".app")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
        for app in NSWorkspace.sharedWorkspace().runningApplications():
            if str(app.localizedName() or "").lower() == wanted and app.activationPolicy() == 0:
                return int(app.processIdentifier())
        time.sleep(0.1)
    return None


def host_app_pid() -> int | None:
    """The GUI app (Terminal, iTerm, VS Code, ...) this process runs inside, found by walking up parent pids."""
    from AppKit import NSRunningApplication

    pid = os.getppid()
    for _ in range(20):
        if pid <= 1:
            return None
        if NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) is not None:
            return pid
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not out:
            return None
        pid = int(out)
    return None


def capture_main_display() -> Image.Image:
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        subprocess.run(["screencapture", "-x", "-m", "-t", "png", path], check=True, capture_output=True)
        img = Image.open(path)
        img.load()
        return img
    finally:
        os.unlink(path)
