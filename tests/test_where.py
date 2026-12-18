"""Which window a request means (where.meant, docs/working-window.md D1-D3): the reviewer's ~145 requests and ours,
each with the result under the rule that fails toward asking, and the property that nothing else falls to the
window in front."""

import pytest

from wingman.live.where import app_in, apps_in, meant

RUNNING = ["Google Chrome", "TextEdit", "Notes", "Mail", "Messages", "Finder", "Terminal", "Safari", "Music", "Slack",
           "Preview", "Photos"]
INSTALLED = RUNNING + ["Weather", "Pages", "Maps", "Home", "Books", "Clock", "Numbers", "Stocks", "Shortcuts", "Arc",
                       "Microsoft Edge", "Brave Browser", "Opera", "Calculator", "Keynote", "Reminders", "Calendar",
                       "Contacts", "News", "Podcasts", "TV", "FaceTime", "Freeform", "Zoom", "Microsoft Word",
                       "Visual Studio Code"]

# (request, kind, app, names)
TABLE = [
    ("what's on my screen?", 'front', '', ()),
    ('what is this?', 'front', '', ()),
    ("read me what's in front", 'front', '', ()),
    ('what does this say?', 'front', '', ()),
    ("summarize what I'm looking at", 'front', '', ()),
    ('open Notes and make a list of groceries', 'own', 'Notes', ()),
    ('open Mail and write to bob@example.com saying hi', 'own', 'Mail', ()),
    ('in Notes, add milk to my shopping list', 'named', 'Notes', ('shopping',)),
    ('in Safari, go to apple.com', 'url', 'Safari', ()),
    ('go to youtube.com/watch?v=abc', 'url', '', ()),
    ('search google for cheap flights', 'url', '', ()),
    ('look up the price on amazon', 'url', '', ()),
    ('open the link in this email', 'front', '', ()),
    ('reply to that message', 'front', '', ()),
    ('click here', 'front', '', ()),
    ('use the current window', 'front', '', ()),
    ('in the front window, click OK', 'front', '', ()),
    ("type 'open Mail' into the box", 'front', '', ()),
    ('type "this document is done" in the search field', 'front', '', ()),
    ('write: in Notes, this page is mine', 'ask', '', ()),
    ('search for Notes app tips', 'own', 'Notes', ()),
    ('type hello into the search box', 'front', '', ()),
    ('add this to my notes', 'ask', '', ()),
    ('send a message to Mom saying hi', 'ask', '', ()),
    ('find directions home in Maps', 'own', 'Maps', ()),
    ('open Maps and find directions home', 'own', 'Maps', ()),
    ('play some music', 'ask', '', ()),
    ('open Music and play jazz', 'own', 'Music', ()),
    ('show me my photos', 'ask', '', ()),
    ('open Photos', 'own', 'Photos', ()),
    ('set a timer on the clock', 'ask', '', ()),
    ('check the weather in Hanoi', 'ask', '', ()),
    ('open Finder and make a new folder', 'own', 'Finder', ()),
    ('open Terminal and run ls', 'own', 'Terminal', ()),
    ('preview the file', 'ask', '', ()),
    ('open Preview', 'own', 'Preview', ()),
    ('copy this from Safari into Notes', 'own', 'Safari', ()),
    ('copy the text from this page into TextEdit', 'front', 'TextEdit', ()),
    ('copy the title of my Safari window into Notes', 'named', 'Safari', ('Safari',)),
    ('move this file to the Desktop', 'front', '', ()),
    ('try again', 'ask', '', ()),
    ('do it again', 'ask', '', ()),
    ('now make it bold', 'ask', '', ()),
    ('undo that', 'ask', '', ()),
    ('resume', 'ask', '', ()),
    ('In TextEdit, make the title bold', 'own', 'TextEdit', ()),
    ('make the title bold in TextEdit', 'own', 'TextEdit', ()),
    ('mở Notes và viết lời chào', 'own', 'Notes', ()),
    ('abre Notas y escribe hola', 'ask', '', ()),
    ('open Textedit and write hi', 'own', 'TextEdit', ()),
    ('open text edit and write hi', 'own', 'TextEdit', ()),
    ('open the Stocks app', 'own', 'Stocks', ()),
    ('add a shortcut to Shortcuts', 'own', 'Shortcuts', ()),
    ('in Arc open a new tab', 'own', 'Arc', ()),
    ('open Edge and go to bing.com', 'url', 'Microsoft Edge', ()),
    ('open Brave and search for cats', 'own', 'Brave Browser', ()),
    ('open the Home app and turn on the lights', 'own', 'Home', ()),
    ('read the first page of my book in Books', 'own', 'Books', ()),
    ('open Opera', 'own', 'Opera', ()),
    ('open my budget spreadsheet', 'named', '', ('budget',)),
    ('open notes.txt and add a line', 'named', '', ('notes.txt',)),
    ('email the report.pdf to Bob', 'named', '', ('report.pdf',)),
    ("what's the weather? open Weather", 'own', 'Weather', ()),
    ('Fill in the form', 'front', '', ()),
    ('close this window', 'front', '', ()),
    ('close the window', 'front', '', ()),
    ('close all windows', 'ask', '', ()),
    ('save this', 'front', '', ()),
    ('quit Safari', 'own', 'Safari', ()),
    ('open a new window in Chrome', 'own', 'Google Chrome', ()),
    ('open Chrome', 'own', 'Google Chrome', ()),
    ('Chrome: open a new tab', 'own', 'Google Chrome', ()),
    ("tell me what's in my inbox", 'ask', '', ()),
    ("what's in my Gmail", 'url', '', ()),
    ('open gmail', 'url', '', ()),
    ('check my email', 'ask', '', ()),
    ('check my messages', 'ask', '', ()),
    ('summarize my Slack messages', 'named', '', ('Slack',)),
    ('reply in Slack saying ok', 'own', 'Slack', ()),
    ('on this page, click Sign in', 'front', '', ()),
    ('press the button that says Submit on the page', 'front', '', ()),
    ('write a note saying go to example.com tomorrow', 'ask', '', ()),
    ('type the URL example.com in the address bar', 'front', '', ()),
    ("write 'meeting at 5' in Notes", 'own', 'Notes', ()),
    ('in the document called Budget, add a row', 'named', '', ('Budget',)),
    ('switch to the Budget window', 'named', '', ('Budget',)),
    ('go back to the other window', 'ask', '', ()),
    ('in that window, click Save', 'front', '', ()),
    ('paste it there', 'ask', '', ()),
    ('send messages to the team on Slack', 'own', 'Slack', ()),
    ('check mail in Safari', 'own', 'Safari', ()),
    ('open my notes in TextEdit', 'own', 'TextEdit', ()),
    ('email bob@gmail.com the photos', 'ask', '', ()),
    ('write to jane.doe@company.co.uk', 'ask', '', ()),
    ('open TextEdit and paste this', 'own', 'TextEdit', ()),
    ("open TextEdit and paste what's on this page", 'front', 'TextEdit', ()),
    ('in TextEdit type: open this document in Mail', 'own', 'TextEdit', ()),
    ('open TextEdit and type "go to my Mail window"', 'own', 'TextEdit', ()),
    ('type the numbers 1 to 10 in TextEdit', 'own', 'TextEdit', ()),
    ('in Finder, open the Pages folder', 'named', 'Finder', ('Pages',)),
    ('find the preview button', 'front', '', ()),
    ('Preview this page in Safari', 'front', 'Safari', ()),
    ('open the Photos folder in Finder', 'named', 'Finder', ('Photos',)),
    ('write a poem in a new TextEdit document', 'own', 'TextEdit', ()),
    ('make a new TextEdit document', 'own', 'TextEdit', ()),
    ('Open Text Edit', 'own', 'TextEdit', ()),
    ('Open TextEdit. Write hello. Then save it as hello.txt', 'own', 'TextEdit', ()),
    ('save it as hello.txt', 'ask', '', ()),
    ('save the document as report.docx on the Desktop', 'ask', '', ()),
    ('rename this file to old.txt', 'front', '', ()),
    ('TextEdit: write hello', 'own', 'TextEdit', ()),
    ('write hello in textedit', 'own', 'TextEdit', ()),
    ('textedit write hello', 'own', 'TextEdit', ()),
    ('open Wingman.app', 'named', '', ('Wingman.app',)),
    ('go to localhost:8000', 'url', '', ()),
    ('open 192.168.1.1', 'url', '', ()),
    ('go to news.ycombinator.com', 'url', '', ()),
    ('visit apple.com.au', 'url', '', ()),
    ('open example.org in Chrome', 'url', 'Google Chrome', ()),
    ('search youtube for cats in this tab', 'front', '', ()),
    ('open the YouTube tab', 'named', '', ('YouTube',)),
    ('close my YouTube tab', 'named', '', ('YouTube',)),
    ('what time is it in Tokyo', 'ask', '', ()),
    ('click the blue button', 'front', '', ()),
    ('on the Mail window, click Reply', 'named', 'Mail', ('Mail',)),
    ('in my Mail, archive the first email', 'own', 'Mail', ()),
    ('use Terminal to list files', 'own', 'Terminal', ()),
    ('in Terminal, type ls', 'own', 'Terminal', ()),
    ("Open TextEdit and write 'hello from this page'", 'own', 'TextEdit', ()),
    ('open terminal', 'own', 'Terminal', ()),
    ('open safari and go to my bank', 'own', 'Safari', ()),
    ('here is what I want: open Notes', 'own', 'Notes', ()),
    ('right here', 'front', '', ()),
    ('type here: hello', 'front', '', ()),
    ('scroll down', 'front', '', ()),
    ('add a line to this document', 'front', '', ()),
    ('summarise this page', 'front', '', ()),
    ('what does it say here?', 'front', '', ()),
    ('fill in the form on the current page', 'front', '', ()),
    ('In TextEdit, add a line to this document', 'front', 'TextEdit', ()),
    ('type this text: hello', 'ask', '', ()),
    ('write this note: buy milk', 'ask', '', ()),
    ('put this one at the top', 'ask', '', ()),
    ("type 'this page is great' in the box", 'front', '', ()),
    ('reply to this email saying I agree with this page', 'front', '', ()),
    ('open a new tab', 'front', '', ()),
    ('go to the next page of the article', 'front', '', ()),
    ('look up the weather', 'ask', '', ()),
    ('check the weather', 'ask', '', ()),
    ('make a new note saying hi', 'ask', '', ()),
    ('Open TextEdit and write a two-line note saying hello from Wingman.', 'own', 'TextEdit', ()),
    ('Open TextEdit and write a note about this weekend', 'own', 'TextEdit', ()),
    ('Open TextEdit and write this note: buy milk', 'own', 'TextEdit', ()),
    ('Open TextEdit and write a note saying add it to this document', 'own', 'TextEdit', ()),
    ('In Calculator, work out 2 plus 2', 'own', 'Calculator', ()),
    ('open Weather', 'own', 'Weather', ()),
    ('Open Pages and write a letter', 'own', 'Pages', ()),
    ('open Chrome and search for cats', 'own', 'Google Chrome', ()),
    ('go to example.com and find the price', 'url', '', ()),
    ('play lo-fi on YouTube', 'url', '', ()),
    ('open https://news.ycombinator.com in this tab', 'front', '', ()),
    ('switch to my YouTube tab and pause it', 'named', '', ('YouTube',)),
    ('press Start on the reaction page', 'named', '', ('reaction',)),
    ('press Start in the "Reaction" window', 'named', '', ('Reaction',)),
    ('In TextEdit, in my notes.txt, add a line saying hi', 'named', 'TextEdit', ('notes.txt',)),
    ('open the budget.xlsx file', 'named', '', ('budget.xlsx',)),
    ("search for 'my YouTube tab'", 'ask', '', ()),
    ('Please do this: open TextEdit and write hello', 'own', 'TextEdit', ()),
    ('open Brave and play music', 'own', 'Brave Browser', ()),
    ('Note: buy milk', 'ask', '', ()),
    ('open Zoom', 'own', 'Zoom', ()),
    ('Zoom in on the map', 'front', '', ()),
    ('press the Save button', 'front', '', ()),
    ('close this', 'front', '', ()),
    ('create a spreadsheet', 'ask', '', ()),
    ('write a note', 'ask', '', ()),
    ('open Flurble and write hi', 'ask', '', ()),
    ('launch Flurble', 'ask', '', ()),
    ('start Flurble', 'ask', '', ()),
    ('what am I looking at?', 'front', '', ()),
    ('open word and write a letter', 'own', 'Microsoft Word', ()),
    ('open VS Code', 'own', 'Visual Studio Code', ()),
    ('the Notes app: add milk', 'own', 'Notes', ()),
    ('please open text edit', 'own', 'TextEdit', ()),
]


@pytest.mark.parametrize("request_, kind, app, said", TABLE)
def test_each_request_means_the_window_the_table_says(request_, kind, app, said):
    m = meant(request_, RUNNING, INSTALLED)
    assert (m.kind, m.app, m.names) == (kind, app, said)


def test_the_table_is_the_reviewers_whole_list_and_counts_by_result():
    kinds = {k: sum(1 for _, kind, _, _ in TABLE if kind == k) for k in ("front", "own", "url", "named", "ask")}
    assert len(TABLE) >= 145 and sum(kinds.values()) == len(TABLE)


FRONT_EVIDENCE = {"pointing", "screen", "ui"}


@pytest.mark.parametrize("request_", [r for r, *_ in TABLE] + [
    "", "hello", "do the thing", "Note: buy milk", "Please do this: write hello", "open Flurble", "abre Notas",
    "make it nicer", "summarize everything", "check my email", "what time is it in Tokyo", "write a poem",
    "open Text Edit", "now make it bold", "try again", "delete everything", "send it", "reply to him", "do it",
    "tidy up my desktop", "fix the typo", "translate it to French", "sort by date", "book a table"])
def test_anything_that_is_not_front_on_evidence_nor_own_url_or_named_is_asked(request_):
    m = meant(request_, RUNNING, INSTALLED)
    if m.kind == "front":
        assert m.why in FRONT_EVIDENCE
    else:
        assert m.kind in ("own", "url", "named", "ask")
        if m.kind == "own":
            assert m.app
        if m.kind == "url":
            assert m.url.startswith(("http://", "https://"))


@pytest.mark.parametrize("request_", ["try again", "do it again", "now make it bold", "undo that", "again",
                                      "one more time", "make it bigger", "paste it there"])
def test_a_follow_up_keeps_the_previous_tasks_place_and_with_none_is_asked(request_):
    assert meant(request_, RUNNING, INSTALLED, previous="Open TextEdit and write hello").kind == "again"
    assert meant(request_, RUNNING, INSTALLED).kind == "ask"


def test_a_follow_up_that_points_names_or_opens_is_not_taken_for_one():
    prev = "Open TextEdit and write hello"
    assert meant("close this window", RUNNING, INSTALLED, previous=prev).kind == "front"
    assert meant("now open Safari", RUNNING, INSTALLED, previous=prev).kind == "own"
    assert meant("then go to example.com", RUNNING, INSTALLED, previous=prev).kind == "url"
    assert meant("switch to my YouTube tab", RUNNING, INSTALLED, previous=prev).kind == "named"


@pytest.mark.parametrize("request_, kind", [
    ("Please do this: open TextEdit and write hello", "own"),   # a colon at the start is not a payload
    ("Note: open Notes and add milk", "own"),
    ("type here: hello", "front"),
    ("type: open this document in Mail", "ask"),                # after a typing verb it is
    ("in TextEdit type: open this document in Mail", "own"),
    ("write this note: buy milk", "ask"),
])
def test_a_colon_marks_what_to_type_only_after_a_typing_verb_or_this_x(request_, kind):
    assert meant(request_, RUNNING, INSTALLED).kind == kind


@pytest.mark.parametrize("request_, app", [
    ("open Text Edit", "TextEdit"), ("open textedit", "TextEdit"), ("open TEXTEDIT", "TextEdit"),
    ("open Brave", "Brave Browser"), ("open Chrome", "Google Chrome"), ("open VS Code", "Visual Studio Code"),
    ("open Word", "Microsoft Word"), ("in notes, add milk", "Notes"), ("in Notes, add milk", "Notes"),
    ("summarize my Slack messages", ""), ("check my messages", ""), ("play some music", ""),
    ("show me my photos", ""), ("set a timer on the clock", ""), ("preview the file", ""),
    ("look at the stocks", ""), ("check the weather", ""), ("go home", ""), ("read my books", ""),
    ("open Wingman.app", ""), ("email bob@mail.com", ""), ("send it to jane@notes.io", ""),
    ("in Finder, open the Pages folder", "Finder"), ("open the Stocks app", "Stocks"), ("open terminal", "Terminal"),
])
def test_an_app_is_named_only_as_a_proper_name_or_in_an_apps_place(request_, app):
    assert app_in(request_, RUNNING, INSTALLED) == app


def test_which_app_a_spelling_means_does_not_depend_on_order():
    names = ["Google Chrome", "Chrome Browser", "Brave Browser", "Microsoft Edge"]
    for order in (names, list(reversed(names)), sorted(names), sorted(names, key=len)):
        assert app_in("open Chrome", [], order) == "Google Chrome"  # the shorter name, whatever the order
        assert app_in("open Chrome", ["Chrome Browser"], order) == "Chrome Browser"  # the running one first
        assert app_in("open Brave", [], order) == "Brave Browser"


def test_the_same_function_names_the_app_for_the_engine_the_place_and_the_instant_table():
    from wingman.live import instant
    from wingman.live.engine_parts import _named_app
    from wingman.live.place import named_app

    for request_ in ("open Text Edit", "In Calculator, add 2", "summarize my Slack messages", "open Brave"):
        assert _named_app(request_, INSTALLED) == named_app(request_, INSTALLED) == app_in(request_, INSTALLED)
    assert instant._installed("text edit", lambda: INSTALLED) == "TextEdit"
    assert instant._installed("Brave", lambda: INSTALLED) == "Brave Browser"


def test_file_names_and_email_addresses_are_not_apps_or_sites():
    assert meant("email bob@gmail.com the photos", RUNNING, INSTALLED).kind == "ask"
    assert meant("open Wingman.app", RUNNING, INSTALLED).kind == "named"
    assert apps_in("open notes.txt in TextEdit", RUNNING, INSTALLED) == ["TextEdit"]
    assert apps_in("open the Pages backup.txt file", RUNNING, INSTALLED) == []  # words of a file name


def test_an_unknown_app_after_open_is_asked_about_by_its_word():
    m = meant("open Flurble and write hi", RUNNING, INSTALLED)
    assert (m.kind, m.why, m.wanted) == ("ask", "unknown app", "Flurble")
    assert meant("abre Notas y escribe hola", RUNNING, INSTALLED).wanted == "Notas"


def test_addresses_are_taken_whole():
    assert meant("go to localhost:8000", RUNNING).url == "http://localhost:8000"
    assert meant("open 192.168.1.1", RUNNING).url == "http://192.168.1.1"
    assert meant("visit apple.com.au", RUNNING).url == "https://apple.com.au"
    assert meant("play lo-fi on YouTube", RUNNING).url == "https://www.youtube.com"
