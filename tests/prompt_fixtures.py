"""Two screens for measuring the size of a step's prompt: the bench contact form in Chrome (after browser trimming)
and a native app with 60 elements. Shapes follow the real reads in docs/experiments.md and perception tests."""

from wingman.perception import Element, Observation


def bench_form() -> Observation:
    page = [Element(0, "AXHeading", "Contact form", "", 100, 150, 400, 30, interactive=False),
            Element(0, "AXStaticText", "Please fill in every field, then press Submit. We answer within two working "
                    "days; urgent matters are better handled by phone.", "", 100, 190, 600, 40, interactive=False)]
    y = 240
    for label, role, value in (("Full name", "AXTextField", ""), ("Email", "AXTextField", ""),
                               ("Plan", "AXPopUpButton", "Basic"), ("Newsletter", "AXCheckBox", "0"),
                               ("Message", "AXTextArea", "")):
        page.append(Element(0, "AXStaticText", label, "", 100, y, 120, 20, interactive=False))
        page.append(Element(0, role, label, value, 240, y, 300, 24))
        page.append(Element(0, "AXStaticText", f"{label} help: how this field is used and what format is expected "
                            "for it, shown below the field.", "", 240, y + 26, 400, 16, interactive=False))
        y += 70
    page += [Element(0, "AXButton", "Submit", "", 240, y, 100, 30), Element(0, "AXImage", "", "", 600, 150, 80, 80),
             Element(0, "AXStaticText", "Not sent yet", "", 240, y + 40, 200, 20, interactive=False),
             Element(0, "AXLink", "Privacy policy", "", 100, y + 80, 120, 20)]
    controls = [Element(0, "AXButton", n, "", 10 + 30 * i, 80, 28, 28) for i, n in enumerate(("Back", "Forward",
                                                                                              "Reload", "Home"))]
    controls += [Element(0, "AXTextField", "Address and search bar", "localhost:8000/form.html", 140, 80, 600, 28),
                 Element(0, "AXRadioButton", "Wingman bench: Contact form", "1", 80, 40, 200, 30),
                 Element(0, "AXButton", "Close", "", 260, 44, 16, 16),
                 Element(0, "AXButton", "New Tab", "", 300, 40, 28, 28)]
    els = page + controls
    for i, e in enumerate(els, 1):
        e.id = i
    return Observation("Google Chrome", els, pid=42, content=len(page))


def native_app(n: int = 60) -> Observation:
    els = []
    for i in range(n):
        kind = i % 6
        if kind == 0:
            els.append(Element(0, "AXButton", f"Toolbar action {i}", "", 20 * i, 50, 30, 30))
        elif kind == 1:
            els.append(Element(0, "AXStaticText", f"Row {i}: a description of the item that can run fairly long "
                               "in a list view", "", 100, 100 + 10 * i, 500, 18, interactive=False))
        elif kind == 2:
            els.append(Element(0, "AXCheckBox", f"Option {i}", "1" if i % 4 else "0", 600, 100 + 10 * i, 20, 20))
        elif kind == 3:
            els.append(Element(0, "AXTextField", f"Field {i}", f"value {i}" if i % 2 else "", 300, 100 + 10 * i,
                               200, 22))
        elif kind == 4:
            els.append(Element(0, "AXImage", "", "", 700, 100 + 10 * i, 16, 16))
        else:
            els.append(Element(0, "AXMenuBarItem", f"Menu {i}", "", 40 * i, 0, 40, 22))
    els = [e for e in els if e.role != "AXMenuBarItem"] + [e for e in els if e.role == "AXMenuBarItem"]  # as read
    for i, e in enumerate(els, 1):
        e.id = i
    return Observation("Notes", els, pid=7, content=sum(1 for e in els if e.role != "AXMenuBarItem"))


RECENT = [f"[Google Chrome] Typing “some text number {i} for the field” into field {i} -> ok" for i in range(12)]
LESSONS = [f"(Google Chrome) Lesson {i}: a short reusable note about this app's behaviour" for i in range(6)]
SKILLS = [f"skill_{i}(arg): what skill {i} does [routine, worked 2/3, ~4s]" for i in range(6)]
