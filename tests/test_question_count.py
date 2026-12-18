"""Questions per task, start to finish, in his own windows (the usability review's 20 tasks, r11): at most one each,
except where a panel opens over his window (A5: a panel over his window is his) or a risky label is pressed in a
window already confirmed (the risky-label confirmation is not weakened)."""

import pytest

from test_working_window import Windows, multi_session, run  # noqa: F401

DONE = [{"action": "done", "summary": "ok", "success": True}]


def textedit():
    a = Windows(name="TextEdit", pid=9, browser=False)
    a.window(1, "Essay.rtf", page=[("AXTextArea", "", "My Title\nfirst para\nlast para")], kind="document")
    return a


def chrome(page):
    a = Windows(name="Google Chrome", pid=42)
    a.window(7, "Page", page=page, tabs=["Page"], selected="Page")
    return a


def mail():
    a = Windows(name="Mail", pid=30, browser=False, bundle="com.apple.mail")
    a.window(4, "Inbox", page=[("AXButton", "Reply", ""), ("AXButton", "Archive", ""),
                               ("AXMenuItem", "Mark All as Read", "")], kind="document")
    real = a.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Reply":
            a.window(5, "Re: lunch", page=[("AXTextArea", "", ""), ("AXButton", "Send", "")], kind="document")
            a.focus = 5
        return out
    a.execute = execute
    return a


def finder():
    a = Windows(name="Finder", pid=50, browser=False, bundle="com.apple.finder")
    a.window(6, "Downloads", page=[("AXRow", "scan.pdf", ""), ("AXTextField", "", "")], kind="")
    return a


def excel():
    a = Windows(name="Microsoft Excel", pid=60, browser=False, bundle="com.microsoft.Excel")
    a.window(8, "Budget.xlsx", page=[("AXButton", "B", ""), ("AXMenuItem", "Sort A to Z", "")], kind="document")
    return a


def te_with_panel():
    a = textedit()
    real = a.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and (action.keys or "").replace(" ", "") in ("cmd+t", "cmd+shift+s"):
            a.window(9, "Fonts" if action.keys == "cmd+t" else "Save", page=[("AXTextField", "", ""),
                                                                              ("AXButton", "Save", "")], kind="")
            a.focus = 9
        return out
    a.execute = execute
    return a


def messages():
    a = Windows(name="Messages", pid=70, browser=False, bundle="com.apple.MobileSMS")
    a.window(3, "Alex", page=[("AXTextField", "iMessage", "")], kind="document")
    return a


def notes():
    a = Windows(name="Notes", pid=20, browser=False, bundle="com.apple.Notes")
    a.window(3, "Shopping list", page=[("AXTextArea", "", "eggs")], kind="document")
    return a


def settings_app():
    a = Windows(name="System Settings", pid=80, browser=False, bundle="com.apple.systempreferences")
    a.window(2, "Appearance", page=[("AXRadioButton", "Dark", "0")], kind="")
    return a


def stocks():
    a = Windows(name="Stocks", pid=90, browser=False, bundle="com.apple.stocks")
    a.window(2, "Stocks", page=[("AXTextField", "Search", ""), ("AXButton", "Add", "")], kind="")
    return a


T = lambda **k: k  # noqa: E731

TASKS = [
    T(req="make the title bold", front=textedit, steps=[
        [{"action": "key", "keys": "cmd+up"}], [{"action": "key", "keys": "shift+down"}],
        [{"action": "key", "keys": "cmd+b"}]]),
    T(req="reply to this email saying thanks", front=mail, steps=[
        [{"action": "click", "label": "Reply"}], [{"action": "type", "element": 1, "text": "Thanks!"}],
        [{"action": "click", "label": "Send"}]]),
    T(req="fill in this form with my details", front=lambda: chrome([("AXTextField", "Name", ""),
                                                                     ("AXTextField", "Email", ""),
                                                                     ("AXButton", "Submit", "")]), steps=[
        [{"action": "click", "label": "Name"}], [{"action": "type", "element": 1, "text": "Sam"}],
        [{"action": "click", "label": "Email"}], [{"action": "type", "element": 2, "text": "me@example.com"}],
        [{"action": "click", "label": "Submit"}]]),
    T(req="rename this file to taxes.pdf", front=finder, steps=[
        [{"action": "click", "label": "scan.pdf"}], [{"action": "key", "keys": "return"}],
        [{"action": "type", "element": 2, "text": "taxes.pdf"}], [{"action": "key", "keys": "return"}]]),
    T(req="sort this sheet by column B", front=excel, steps=[
        [{"action": "click", "label": "B"}], [{"action": "click", "label": "Sort A to Z"}]]),
    T(req="delete the last paragraph", front=textedit, steps=[
        [{"action": "key", "keys": "cmd+down"}], [{"action": "key", "keys": "shift+up"}],
        [{"action": "key", "keys": "delete"}]]),
    T(req="save this as budget.txt", front=te_with_panel, steps=[
        [{"action": "key", "keys": "cmd+shift+s"}], [{"action": "type", "element": 1, "text": "budget.txt"}],
        [{"action": "click", "label": "Save"}]]),
    T(req="archive this email", front=mail, steps=[[{"action": "click", "label": "Archive"}]]),
    T(req="play this game", front=lambda: chrome([("AXButton", "Start", ""), ("AXButton", "Green box", "")]),
      steps=[[{"action": "click", "label": "Start"}]] + [[{"action": "click", "label": "Green box"}]] * 5),
    T(req="change the font to Helvetica", front=te_with_panel, steps=[
        [{"action": "key", "keys": "cmd+a"}], [{"action": "key", "keys": "cmd+t"}],
        [{"action": "type", "element": 1, "text": "Helvetica"}], [{"action": "key", "keys": "return"}]]),
    T(req="reply to Alex saying ok", front=messages, steps=[
        [{"action": "click", "label": "iMessage"}], [{"action": "type", "element": 1, "text": "ok"}],
        [{"action": "key", "keys": "return"}]]),
    T(req="in Notes, add milk to my shopping list", front=textedit, others=[notes], steps=[
        [{"action": "type", "element": 1, "text": "milk"}]]),
    T(req="accept the cookies", front=lambda: chrome([("AXButton", "Accept all", "")]), steps=[
        [{"action": "click", "label": "Accept all"}]]),
    T(req="mark all as read", front=mail, steps=[[{"action": "click", "label": "Mark All as Read"}]]),
    T(req="fix the typos", front=textedit, steps=[
        [{"action": "type", "element": 1, "text": "fixed"}], [{"action": "type", "element": 1, "text": "fixed2"}]]),
    T(req="turn on dark mode in System Settings", front=textedit, others=[settings_app], steps=[
        [{"action": "click", "label": "Dark"}]]),
    T(req="open Mail and reply to the first email saying thanks", front=textedit, others=[mail], steps=[
        [{"action": "click", "label": "Reply"}], [{"action": "type", "element": 1, "text": "Thanks!"}],
        [{"action": "click", "label": "Send"}]]),
    T(req="in Stocks, add Apple", front=textedit, others=[stocks], steps=[
        [{"action": "click", "label": "Search"}], [{"action": "type", "element": 1, "text": "AAPL"}],
        [{"action": "click", "label": "Add"}]]),
    T(req="undo that", front=textedit, steps=[[{"action": "key", "keys": "cmd+z"}]]),
    T(req="scroll down and tell me the last line", front=textedit, steps=[
        [{"action": "scroll", "direction": "down"}]]),
]



# why some ask more than once: the Save and Fonts panels open over his document (A5: his); replying opens a compose
# window his click made (his: Mail's windows send as him) and Send is a risky label in it; Submit is a risky label;
# a menu item off yours.ALLOWED_MENU ("Sort A to Z") is asked about every time (it cannot be told from an app-wide one)
EXPECTED = {
    'make the title bold': 1,
    'reply to this email saying thanks': 3,
    'fill in this form with my details': 2,
    'rename this file to taxes.pdf': 1,
    'sort this sheet by column B': 2,
    'delete the last paragraph': 1,
    'save this as budget.txt': 2,
    'archive this email': 1,
    'play this game': 1,
    'change the font to Helvetica': 2,
    'reply to Alex saying ok': 1,
    'in Notes, add milk to my shopping list': 1,
    'accept the cookies': 1,
    'mark all as read': 1,
    'fix the typos': 1,
    'turn on dark mode in System Settings': 1,
    'open Mail and reply to the first email saying thanks': 3,
    'in Stocks, add Apple': 1,
    'undo that': 1,
    'scroll down and tell me the last line': 0,
}


@pytest.mark.parametrize("task", TASKS, ids=[t["req"] for t in TASKS])
def test_each_task_asks_as_few_questions_as_the_rules_allow(tmp_path, task):
    front = task["front"]()
    others = [o() for o in task.get("others", [])]
    sess, brain, logs = multi_session(tmp_path, task["steps"] + [DONE], front, *others)
    asked = []

    def confirm(d, r):
        asked.append(d)
        return True
    confirm.asks_him = True
    sess.runner.confirm = confirm
    run(sess, task["req"])
    where = [line for line in logs if line.startswith("🪟") and ("?" in line or "say" in line.lower())]
    assert where == [] and not sess.task_active
    assert len(asked) == EXPECTED[task["req"]], asked
    assert not any("element [" in q or " 0”" in q for q in asked)  # plain words: no element dumps, no values
