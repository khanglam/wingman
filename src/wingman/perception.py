"""What the agent sees: a screenshot of the main display plus the Accessibility tree of the frontmost app.

The Accessibility tree is the fast, exact channel (real buttons and fields with labels and positions).
The screenshot, with each element's id drawn on it, is for vision models and for UIs the tree doesn't cover.
"""

from __future__ import annotations

import io
import os
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable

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
BROWSER_BUNDLES = CHROMIUM_BUNDLES | {"com.apple.Safari", "com.apple.SafariTechnologyPreview", "org.mozilla.firefox"}
# The browser's own controls the agent may need for a page; everything else around the page (your bookmarks,
# extension buttons, the profile button, the menu bar) is left out of the list. A first real run's first action was
# a click on the bookmarks bar's "Apps" button.
BROWSER_CONTROL_LABELS = {"back", "forward", "reload", "reload this page", "stop", "stop loading this page", "home",
                          "new tab", "close", "close tab"}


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
    enabled: bool = True  # AXEnabled; False for a greyed-out control
    secure: bool = False  # a password field (role or subrole AXSecureTextField): its value is never read out
    editable: bool = False  # text can go into it: a field, a value it lets be set, or inside an editable region
    unread: bool = False  # it has a value that could not be read (the app did not answer, or went away)

    @property
    def masked(self) -> bool:
        return self.secure or self.role == "AXSecureTextField"

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def line(self, geo: "Geometry | None" = None, coords: bool = True, clip: int = 70) -> str:
        """The element as the brain sees it (element_line). With `geo`, its centre in screenshot pixels, so the
        model can relate it to the image; otherwise in screen points."""
        x, y = geo.to_image(*self.center) if geo is not None else self.center
        role = "AXSecureTextField" if self.masked else self.role
        return element_line(self.id, role, self.label, self.value, self.enabled, x, y, coords, clip)


# Roles whose state must always be visible, empty included: a blank field and a field whose content is not shown
# must not look alike (both models took an empty form for a filled one when they did).
SECURE_MARK = "•"
TEXT_INPUT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField"}
CHOICE_ROLES = {"AXPopUpButton"}
VALUE_ROLES = {"AXSlider", "AXIncrementor", "AXValueIndicator", "AXProgressIndicator"}
TOGGLE_ROLES = {"AXCheckBox", "AXRadioButton", "AXSwitch"}
TOGGLE_STATES = {"1": "checked", "0": "unchecked", "": "unchecked", "2": "mixed"}


def element_line(eid: int, role: str, label: str, value: str, enabled: bool, x: float, y: float,
                 coords: bool = True, clip: int = 70) -> str:
    """One literal line per element, the same for the live brain and for routine authors:

        [3] Button text="X" x=160 y=100              what it shows ("" when nothing)
        [5] TextField label="Email" value="" x=.. y=..  inputs, pop-ups, sliders: always label and value
        [7] CheckBox label="Newsletter" unchecked x=.. y=..
        [9] Button text="Submit" disabled x=.. y=..

    coords=False leaves the position out (a step without a screenshot); clip caps the main text's length.
    """
    short = role.removeprefix("AX")
    if role in TEXT_INPUT_ROLES or role in CHOICE_ROLES or role in VALUE_ROLES:
        shown_value = "•" * min(len(value), 8) if role == "AXSecureTextField" else value.replace("\n", "\\n")
        cap = 300 if role == "AXTextArea" else 80  # what was typed must be checkable, a whole message included
        shown = f'label="{_quote(label, 60)}" value="{_quote(shown_value, cap)}"'
    elif role in TOGGLE_ROLES:
        state = TOGGLE_STATES.get(value.strip(), f'value="{_quote(value, 20)}"')
        shown = f'label="{_quote(label, 60)}" {state}'
    elif label and value and value != label:
        shown = f'label="{_quote(label, clip)}" value="{_quote(value, min(50, clip))}"'
    else:
        shown = f'text="{_quote(label or value, clip)}"'
    return f"[{eid}] {short} {shown}" + ("" if enabled else " disabled") + (f" x={x:.0f} y={y:.0f}" if coords else "")


def _quote(s: str, n: int) -> str:
    return _clip(s, n).replace('"', "'")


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
    content: int | None = None  # elements inside the page (or window content): few = a canvas or custom UI
    page: bool | None = None  # a browser: whether its page has a web area yet (False right after a load); else None
    hidden: list = field(default_factory=list)  # browser chrome left out of `elements` (trim_browser_chrome)
    window: int | None = None  # the number (Quartz's kCGWindowNumber) of the window read; None: not known
    cut_short: bool = False  # the read ran out of time: a password field may be missing from it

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
        self.browser_trim = True  # in a browser with a page: list the page and only the browser's basic controls
        self._bundles: dict[int, str] = {}

    def observe(self, vision: bool, pid: int | None = None, window: int | None = None) -> Observation:
        """The frontmost app, or the app with `pid` (even in the background) when given. window: read that window of
        it, by its number (raises LookupError when the app has no such window open); else its focused window."""
        app_name, front_pid = frontmost_app()
        if pid is not None and pid != front_pid:
            app_name = app_name_for(pid)
            if not app_name:
                pid = None
        if pid is None:
            app_name, pid = frontmost_app()
        self._content, self._hidden, self._page, self._number, self._cut = None, [], None, None, False
        elements = self._elements(pid, window) if pid else []
        obs = Observation(app=app_name, elements=elements, pid=pid, content=self._content, hidden=self._hidden,
                          page=self._page, window=self._number, cut_short=self._cut)
        if vision:
            from wingman.live.screen_stream import grab_main_display

            raw, width_pt, height_pt = grab_main_display()  # sRGB, like every other capture
            img = resize_to_width(raw, self.screenshot_width)
            geo = Geometry(img.width, img.height, width_pt, height_pt)
            obs.geometry = geo
            obs.image_jpeg = to_jpeg(draw_marks(img, elements, geo))
        return obs

    def recheck(self, el: Element) -> Element | None:
        """`el` read again through its own handle: its role, text and place now, in a handful of Accessibility reads
        instead of the whole tree (before acting on it). None when it is gone or cannot be read."""
        if el.ref is None:
            return el  # nothing to read it through: cannot tell, so as it was
        role = _ax(el.ref, "AXRole")
        return None if role is None else _make_element(el.ref, str(role), el.id, el.interactive)

    def read_all(self, pid: int | None, max_text: int = 1000, budget_s: float = 4.0,
                 window: int | None = None) -> Observation:
        """One read with a far higher cap on static text (and more time): for finding a text anywhere on a long
        page, where the usual read keeps the first max_text lines."""
        saved = self.max_text, self.budget_s
        self.max_text, self.budget_s = max_text, budget_s
        try:
            return self.observe(vision=False, pid=pid, window=window)
        finally:
            self.max_text, self.budget_s = saved

    def _bundle(self, pid: int) -> str:
        if pid not in self._bundles:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            self._bundles[pid] = str(app.bundleIdentifier() or "") if app is not None else ""
        return self._bundles[pid]

    def _elements(self, pid: int, number: int | None = None) -> list[Element]:
        from ApplicationServices import AXUIElementCreateApplication

        app = AXUIElementCreateApplication(pid)
        if pid not in self._manual_ax_pids:
            self._manual_ax_pids.add(pid)
            if _enable_web_accessibility(app, pid):
                _wait_for_web_area(app, timeout=2.5)

        pages: list[tuple[float, list]] = []  # (area, elements) per top-level web area: the page, side panels
        app_ui: list = []  # the app's own windows, toolbars, sheets
        menus: list = []   # the menu bar: listed last
        deadline = time.monotonic() + self.budget_s
        counts = {"interactive": 0, "text": 0}

        def visit(el, depth: int, bucket: list, in_page: bool = False) -> None:
            if depth > 40:  # deeper than any read goes: what is below (a password field too) is not in it
                self._cut = True
                return
            if time.monotonic() > deadline:
                self._cut = True
                return
            role = _ax(el, "AXRole") or ""
            if role == "AXWebArea" and not in_page:  # an iframe's web area stays with its page
                bucket, in_page = [], True
                pages.append((_area(el), bucket))
            interactive = role in INTERACTIVE_ROLES
            is_text = role in TEXT_ROLES
            if (interactive and counts["interactive"] < self.max_elements) or (is_text and counts["text"] < self.max_text):
                e = _make_element(el, role, 0, interactive)
                if e is not None:
                    bucket.append(e)
                    counts["interactive" if interactive else "text"] += 1
            elif role in ("AXTextField", "AXSecureTextField"):  # past the cap: a password field is still kept, so it
                e = _make_element(el, role, 0, interactive)    # can be masked in a picture that leaves the Mac
                if e is not None and e.masked:
                    bucket.append(e)
            if role in ("AXMenuBarItem",):
                return  # don't expand closed menus
            for child in _ax(el, "AXChildren") or []:
                visit(child, depth + 1, bucket, in_page)

        if number is not None:
            window = next((w for w in _ax(app, "AXWindows") or [] if ax_window_number(w, pid) == number), None)
            if window is None:
                raise WindowGone(f"window {number} is not open (closed, or it cannot be told apart from another)")
        else:
            window = _ax(app, "AXFocusedWindow") or next(iter(_ax(app, "AXWindows") or []), None)
        if window is not None:
            self._number = number if number is not None else ax_window_number(window, pid)
            visit(window, 0, app_ui)
        for sheet_or_menu in _ax(app, "AXChildren") or []:
            if _ax(sheet_or_menu, "AXRole") in ("AXMenu", "AXSheet"):
                visit(sheet_or_menu, 0, app_ui)
        menubar = _ax(app, "AXMenuBar")
        if menubar is not None:
            for item in _ax(menubar, "AXChildren") or []:
                visit(item, 0, menus)
        browser = self._bundle(pid) in BROWSER_BUNDLES
        page, side = main_page(pages) if browser else ([e for _, els in pages for e in els], [])
        if page and self.browser_trim and browser:
            out, self._hidden = trim_browser_chrome(page, app_ui, menus)
            self._hidden += side
        else:
            out = page + side + app_ui + menus
        self._content = len(page) if page else len(app_ui)
        self._page = bool(page) if browser else None
        for i, e in enumerate(out, 1):
            e.id = i
        return out


def main_page(pages: list[tuple[float, list[Element]]]) -> tuple[list[Element], list[Element]]:
    """(the page, the rest) among a browser window's web areas: the largest is the page; the others are panels
    docked beside it (e.g. Chrome's "Customize Chrome" side panel), whose content is not the page's."""
    if not pages:
        return [], []
    biggest = max(range(len(pages)), key=lambda i: pages[i][0])
    return pages[biggest][1], [e for i, (_, els) in enumerate(pages) if i != biggest for e in els]


def _area(el) -> float:
    from ApplicationServices import AXValueGetValue, kAXValueCGSizeType

    size = _ax(el, "AXSize")
    if size is None:
        return 0.0
    ok, s = AXValueGetValue(size, kAXValueCGSizeType, None)
    return float(s.width * s.height) if ok else 0.0


def trim_browser_chrome(page: list[Element], app_ui: list[Element],
                        menus: list[Element]) -> tuple[list[Element], list[Element]]:
    """(listed, left out) for a browser showing a page: the page, then only the address field, back, forward,
    reload, home, the tabs and their close buttons, and new tab."""
    kept, dropped = [], []
    for e in app_ui:
        keep = (e.role in TEXT_INPUT_ROLES or e.role in ("AXRadioButton", "AXTab", "AXTabButton")
                or (e.role == "AXButton" and " ".join(e.label.lower().split()) in BROWSER_CONTROL_LABELS))
        (kept if keep else dropped).append(e)
    return page + kept, dropped + menus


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


def window_number(window) -> int | None:
    """The window number (CGWindowID, the one Quartz and the frame capture use) of an Accessibility window element;
    None if it cannot be read. _AXUIElementGetWindow (HIServices) is private but stable since 10.6 and used widely."""
    if window is None:
        return None
    try:
        import ctypes

        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        get = lib._AXUIElementGetWindow
        get.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        get.restype = ctypes.c_int32
        wid = ctypes.c_uint32(0)
        if get(window.__c_void_p__(), ctypes.byref(wid)) != 0 or not wid.value:
            return None
        return int(wid.value)
    except Exception:  # noqa: BLE001 - cannot tell
        return None


AX_NO_VALUE = (-25205, -25212)  # kAXErrorAttributeUnsupported, kAXErrorNoValue: it has no value, not a failed read


def _ax_value(el) -> tuple[object, bool]:
    """AXValue, and whether it could not be read: any error but "it has none"."""
    from ApplicationServices import AXUIElementCopyAttributeValue

    err, value = AXUIElementCopyAttributeValue(el, "AXValue", None)
    return (value, False) if err == 0 else (None, err not in AX_NO_VALUE)


def _editable(el, role: str) -> bool:
    """Text can go into it: a text role, a value it lets be set (not a slider's or a checkbox's), or an editable
    region around it (a web page's contenteditable)."""
    return role in TEXT_INPUT_ROLES or (role not in VALUE_ROLES | TOGGLE_ROLES and _settable(el, "AXValue")) \
        or _ax(el, "AXEditableAncestor") is not None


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
    # A password field: Cocoa's NSSecureTextField and a web page's <input type=password> both report role
    # AXTextField with subrole AXSecureTextField (one extra read, text fields only). Its value is never kept: only
    # bullets for how many characters it holds, so no prompt, log or advisor request can carry it.
    secure = role == "AXSecureTextField" or (role == "AXTextField" and _ax(el, "AXSubrole") == "AXSecureTextField")
    value, unread = _ax_value(el)
    value = str(int(value)) if isinstance(value, bool) else str(value) if isinstance(value, (str, int, float)) else ""
    if secure:
        value = SECURE_MARK * min(len(value), 8)
    editable = (interactive or label or value or unread) and _editable(el, role)
    if not interactive and not (label or value or editable):  # an editable one whose value failed is still counted
        return None
    enabled = _ax(el, "AXEnabled") is not False if interactive else True  # one extra read, controls only
    return Element(eid, role, label, value, p.x, p.y, s.width, s.height, interactive, el, enabled, secure,
                   bool(editable), unread)


LIGHT_READ_TIMEOUT_S = 0.25  # an app that does not answer a light read within this is not waited for


def _timed(el, deadline: float | None = None):
    """`el` with its own messaging timeout: LIGHT_READ_TIMEOUT_S, or what is left until `deadline` when that is less
    (not the process-wide default of 6 s)."""
    from ApplicationServices import AXUIElementSetMessagingTimeout

    if el is not None:
        left = LIGHT_READ_TIMEOUT_S if deadline is None else min(LIGHT_READ_TIMEOUT_S, deadline - time.monotonic())
        AXUIElementSetMessagingTimeout(el, max(0.01, left))
    return el


def _app_element(pid: int, deadline: float | None = None):
    from ApplicationServices import AXUIElementCreateApplication

    return _timed(AXUIElementCreateApplication(pid), deadline)


def light_element(el, deadline: float | None = None) -> Element | None:
    """An element's role, name (title, description, placeholder, help), place and whether it is a password field, in a
    handful of reads: never its value (a field's text is what you typed), never its children."""
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType

    el = _timed(el, deadline)
    role = str(_ax(el, "AXRole") or "") if el is not None else ""
    if not role:
        return None
    pos, size = _ax(el, "AXPosition"), _ax(el, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    ok2, sz = AXValueGetValue(size, kAXValueCGSizeType, None)
    if not (ok1 and ok2):
        return None
    label = next((str(v) for a in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp")
                  if (v := _ax(el, a)) not in (None, "")), "")
    secure = role == "AXSecureTextField" or (role in ("AXTextField", "AXComboBox")
                                             and _ax(el, "AXSubrole") == "AXSecureTextField")
    return Element(0, role, label, "", p.x, p.y, sz.width, sz.height, role in INTERACTIVE_ROLES, el, True, secure,
                   _editable(el, role))


def _settable(el, attr: str) -> bool:
    from ApplicationServices import AXUIElementIsAttributeSettable

    err, settable = AXUIElementIsAttributeSettable(el, attr, None)
    return err == 0 and bool(settable)


def pid_at_point(x: float, y: float) -> int | None:
    """The app whose window is frontmost at a screen point, from the window server (no Accessibility read)."""
    from Quartz import (CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListExcludeDesktopElements,
                        kCGWindowListOptionOnScreenOnly)

    for w in CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements,
                                        kCGNullWindowID) or []:
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowLayer", 0) == 0 and b.get("X", 0) <= x <= b.get("X", 0) + b.get("Width", 0) \
                and b.get("Y", 0) <= y <= b.get("Y", 0) + b.get("Height", 0):
            return int(w.get("kCGWindowOwnerPID"))
    return None


def element_at_point(x: float, y: float, deadline: float | None = None) -> tuple[Element | None, int | None]:
    """The control under a screen point and its app's pid, in a few light reads of that app only, none past `deadline`:
    the control the deepest element there belongs to (a button's text is the button), else that element itself (None
    when it cannot be read in time). Values are never read."""
    from ApplicationServices import AXUIElementCopyElementAtPosition

    pid = pid_at_point(x, y)
    if pid is None:
        return None, None
    err, hit = AXUIElementCopyElementAtPosition(_app_element(pid, deadline), x, y, None)
    if err != 0 or hit is None:
        return None, pid
    el = hit
    for _ in range(5):
        if deadline is not None and time.monotonic() >= deadline:
            return None, pid
        role = str(_ax(_timed(el, deadline), "AXRole") or "")
        if role in INTERACTIVE_ROLES:
            return light_element(el, deadline), pid
        el = None if role in ("AXWebArea", "AXWindow", "AXApplication") else _ax(el, "AXParent")
        if el is None:
            break
    return light_element(hit, deadline), pid


def focused_field(deadline: float | None = None) -> tuple[Element | None, int | None]:
    """The element with keyboard focus in the app in front, and that app's pid: its role, subrole (a password field),
    name and place only, none of it read past `deadline` (None when it cannot be read in time). Never its value."""
    _, pid = frontmost_app()
    if pid is None:
        return None, None
    return light_element(_ax(_app_element(pid, deadline), "AXFocusedUIElement"), deadline), pid


def window_context(pid: int, near=None, budget_s: float = 0.3) -> tuple[str, str, str]:
    """(app name, focused window title, page address) of an app now, in light reads within `budget_s` in all: the
    address is the AXURL of the web area `near` (an element's AX ref) lies in, found by walking up from it; without
    one, of the first web area a small breadth-first search of the window finds (a browser), else ""."""
    deadline = time.monotonic() + budget_s
    window = _ax(_app_element(pid), "AXFocusedWindow")
    if window is None:
        return app_name_for(pid), "", ""
    title = str(_ax(_timed(window), "AXTitle") or "")
    area = _web_area_above(near, deadline) if near is not None else None
    queue, seen = [(window, 0)], 0
    while area is None and queue and seen < 150 and time.monotonic() < deadline:
        el, depth = queue.pop(0)  # the web area sits a few levels below the window, the page's tree below it
        seen += 1
        if _ax(_timed(el), "AXRole") == "AXWebArea":
            area = el
        elif depth < 8:
            queue.extend((c, depth + 1) for c in _ax(el, "AXChildren") or [])
    return app_name_for(pid), title, _url_of(area) if area is not None else ""


def _web_area_above(el, deadline: float):
    """The web area `el` lies in (walking up its parents), or None: it is in the browser's own toolbar or not a page."""
    for _ in range(40):
        if el is None or time.monotonic() >= deadline:
            return None
        role = _ax(_timed(el), "AXRole")
        if role == "AXWebArea":
            return el
        if role in ("AXWindow", "AXApplication", None):
            return None
        el = _ax(el, "AXParent")
    return None


def in_web_area(el, deadline: float | None = None) -> bool:
    """Whether an element lies inside a page (a web area), not in the browser's toolbar. Unknown counts as inside."""
    deadline = deadline if deadline is not None else time.monotonic() + LIGHT_READ_TIMEOUT_S
    node = el
    for _ in range(40):
        if node is None or time.monotonic() >= deadline:
            return True
        role = _ax(_timed(node, deadline), "AXRole")
        if role == "AXWebArea":
            return True
        if role in ("AXWindow", "AXApplication"):
            return False
        node = _ax(node, "AXParent")
    return True


def content_size(el, deadline: float | None = None) -> int | None:
    """How many characters (UTF-16 units) a text field holds (AXNumberOfCharacters), without reading them; None if it
    does not say."""
    value = _ax(_timed(el, deadline), "AXNumberOfCharacters") if el is not None else None
    return int(value) if isinstance(value, int) else None


def menu_command_char(el, deadline: float | None = None) -> str:
    """A menu item's shortcut key ("V" for Paste and Paste and Match Style, in any language), or ""."""
    return str(_ax(_timed(el, deadline), "AXMenuItemCmdChar") or "") if el is not None else ""


def _url_of(web_area) -> str:
    value = _ax(web_area, "AXURL")
    return str(value.absoluteString()) if hasattr(value, "absoluteString") else str(value or "")


def frontmost_app() -> tuple[str, int | None]:
    """The app in front: (name, pid), current from any thread. NSWorkspace's frontmostApplication is not: it learns
    of app switches from notifications handled on the main thread's run loop, which `wingman run` and the benchmark
    block (pumping the calling thread's run loop does not help off the main thread). LaunchServices' record of each
    process, asked for by pid, says whether it is the active app (_regular_apps)."""
    for pid in _all_pids():
        app = _app_for_pid(pid)
        if app is not None and not app.isTerminated() and app.isActive():
            return str(app.localizedName() or ""), int(pid)
    return "", None


def app_name_for(pid: int) -> str:
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return "" if app is None or app.isTerminated() else str(app.localizedName())


def _all_pids() -> list[int]:
    """Every process id on this Mac, from the kernel (libproc), ascending (about launch order)."""
    import ctypes

    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    n = lib.proc_listallpids(None, 0)
    buf = (ctypes.c_int * (n + 64))()
    n = lib.proc_listallpids(buf, ctypes.sizeof(buf))
    return sorted(buf[i] for i in range(max(n, 0)) if buf[i] > 0)


def _app_for_pid(pid: int):
    """LaunchServices' record of a process (an NSRunningApplication), or None when it is not an app."""
    from AppKit import NSRunningApplication

    return NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)


def _regular_apps() -> list[tuple[str, int]]:
    """Every regular app process (one with a Dock icon and menu bar): (name, pid), current from any thread.
    NSWorkspace.runningApplications is not: it is updated by notifications handled on the main thread's run loop,
    and `wingman run` and the benchmark block that thread, so an app launched during a task never appeared in it
    (UAT round 1). LaunchServices' record of each process, asked for by pid, is current (about 5 ms for all)."""
    out = []
    for pid in _all_pids():
        app = _app_for_pid(pid)
        if app is not None and not app.isTerminated() and app.activationPolicy() == 0:
            out.append((str(app.localizedName() or ""), int(pid)))
    return out


def pids_of_bundle(bundle: str) -> list[int]:
    """The running processes of the app with this bundle identifier, oldest first, current from any thread (as
    _regular_apps)."""
    out = []
    for pid in _all_pids():
        app = _app_for_pid(pid)
        if app is not None and not app.isTerminated() and str(app.bundleIdentifier() or "") == bundle:
            out.append(int(pid))
    return out


def pid_for_app(name: str, timeout: float = 3.0) -> int | None:
    """The process of a running app by name ("Notes", "Google Chrome"), waiting for it to launch."""
    wanted = name.lower().removesuffix(".app")
    deadline = time.monotonic() + timeout
    while True:
        pid = next((p for n, p in _regular_apps() if n.lower() == wanted), None)
        if pid is not None or time.monotonic() >= deadline:
            return pid
        time.sleep(0.1)


class WindowGone(LookupError):
    """The window asked for by number is not open (closed, or it cannot be told apart from another)."""


_GET_WINDOW: list = []  # HIServices' _AXUIElementGetWindow, once loaded ([None] when it is not there)


def ax_window_number(window, pid: int) -> int | None:
    """The Quartz window number (kCGWindowNumber) of an Accessibility window of app `pid`: from HIServices'
    _AXUIElementGetWindow, else the one on-screen window of the app with the same title and frame. None when it
    cannot be told (two windows alike, or nothing matches): such a window is never taken for another."""
    if not _GET_WINDOW:
        try:
            import ctypes

            lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
            fn = lib._AXUIElementGetWindow
            fn.argtypes, fn.restype = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32
            _GET_WINDOW.append(fn)
        except (OSError, AttributeError):
            _GET_WINDOW.append(None)
    fn = _GET_WINDOW[0]
    if fn is not None:
        try:
            import ctypes

            import objc

            out = ctypes.c_uint32(0)
            if fn(objc.pyobjc_id(window), ctypes.byref(out)) == 0 and out.value:
                return int(out.value)
        except Exception:  # noqa: BLE001 - told by title and frame below
            pass
    return _number_by_frame(window, pid)


def _number_by_frame(window, pid: int) -> int | None:
    import Quartz
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType

    pos, size = _ax(window, "AXPosition"), _ax(window, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    ok2, sz = AXValueGetValue(size, kAXValueCGSizeType, None)
    if not (ok1 and ok2):
        return None
    title = str(_ax(window, "AXTitle") or "")
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
    return match_window(title, (p.x, p.y, sz.width, sz.height),
                        [(int(i["kCGWindowNumber"]), str(i.get("kCGWindowName") or ""), i.get("kCGWindowBounds") or {})
                         for i in infos if i.get("kCGWindowOwnerPID") == pid and i.get("kCGWindowLayer") == 0])


def match_window(title: str, frame: tuple, windows: list[tuple[int, str, dict]]) -> int | None:
    """The one window (number, Quartz title, bounds) with this Accessibility title ("Page - Google Chrome" is
    "Page" to Quartz) and frame; None when none or several match."""
    own = title.rsplit(" - ", 1)[0].strip()
    hits = [n for n, name, b in windows
            if all(abs(float(a) - float(b.get(k, -1e9))) <= 1.0 for a, k in zip(frame, ("X", "Y", "Width", "Height")))
            and (not name or name.strip() in (title.strip(), own))]
    return hits[0] if len(hits) == 1 else None


def running_apps() -> list[tuple[str, int]]:
    """Every regular app process: (name, pid). Two processes may share a name (a second Chrome, for a test)."""
    return _regular_apps()


def window_titles(pid: int) -> list[str]:
    """The titles of a process's windows, its focused window first (read through Accessibility)."""
    from ApplicationServices import AXUIElementCreateApplication

    app = AXUIElementCreateApplication(pid)
    focused = _ax(app, "AXFocusedWindow")
    windows = list(_ax(app, "AXWindows") or [])
    if focused is not None:
        windows = [focused] + [w for w in windows if w != focused]
    titles = [str(_ax(w, "AXTitle") or "") for w in windows]
    return list(dict.fromkeys(t for t in titles if t))


class MacWindows:
    """The session's view of apps and their windows: which processes run under which name, their window titles,
    and raising one window by its title."""

    def running(self) -> list[tuple[str, int]]:
        return running_apps()

    def titles(self, pid: int) -> list[str]:
        return window_titles(pid)

    def raise_window(self, pid: int, title: str) -> bool:
        from wingman.etiquette import raise_window

        return raise_window(pid, title)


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
