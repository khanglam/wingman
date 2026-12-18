"""Which window a request means (where.meant, docs/working-window.md): our ~200 requests and the fourth review's ~200,
each with the kind it gets with his TextEdit document in front (FRONT). The words decide only where a task starts:
nothing here makes a window pointed (exempt from asking before a change); that comes from acts (place.py)."""

import pytest

from wingman.live.where import app_in, apps_in, meant

RUNNING = ["Google Chrome", "TextEdit", "Notes", "Mail", "Messages", "Finder", "Terminal", "Safari", "Music", "Slack",
           "Preview", "Photos"]
INSTALLED = RUNNING + ["Weather", "Pages", "Maps", "Home", "Books", "Clock", "Numbers", "Stocks", "Shortcuts", "Arc",
                       "Microsoft Edge", "Brave Browser", "Opera", "Calculator", "Keynote", "Reminders", "Calendar",
                       "Contacts", "News", "Podcasts", "TV", "FaceTime", "Freeform", "Zoom", "Microsoft Word",
                       "Visual Studio Code"]

FRONT = "TextEdit"  # the app in front when he asks, in every table below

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
    ('write: in Notes, this page is mine', 'front', '', ()),
    ('search for Notes app tips', 'front', '', ()),
    ('type hello into the search box', 'front', '', ()),
    ('add this to my notes', 'front', '', ()),
    ('send a message to Mom saying hi', 'ask', '', ()),
    ('find directions home in Maps', 'own', 'Maps', ()),
    ('open Maps and find directions home', 'own', 'Maps', ()),
    ('play some music', 'front', '', ()),
    ('open Music and play jazz', 'own', 'Music', ()),
    ('show me my photos', 'front', '', ()),
    ('open Photos', 'own', 'Photos', ()),
    ('set a timer on the clock', 'front', '', ()),
    ('check the weather in Hanoi', 'front', '', ()),
    ('open Finder and make a new folder', 'own', 'Finder', ()),
    ('open Terminal and run ls', 'own', 'Terminal', ()),
    ('preview the file', 'front', '', ()),
    ('open Preview', 'own', 'Preview', ()),
    ('copy this from Safari into Notes', 'own', 'Safari', ()),
    ('copy the text from this page into TextEdit', 'front', 'TextEdit', ()),
    ('copy the title of my Safari window into Notes', 'named', 'Safari', ('Safari',)),
    ('move this file to the Desktop', 'front', '', ()),
    ('try again', 'ask', '', ()),
    ('do it again', 'ask', '', ()),
    ('now make it bold', 'front', '', ()),
    ('undo that', 'front', '', ()),
    ('resume', 'ask', '', ()),
    ('In TextEdit, make the title bold', 'front', 'TextEdit', ()),
    ('make the title bold in TextEdit', 'front', 'TextEdit', ()),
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
    ('close all windows', 'front', '', ()),
    ('save this', 'front', '', ()),
    ('quit Safari', 'own', 'Safari', ()),
    ('open a new window in Chrome', 'own', 'Google Chrome', ()),
    ('open Chrome', 'own', 'Google Chrome', ()),
    ('Chrome: open a new tab', 'own', 'Google Chrome', ()),
    ("tell me what's in my inbox", 'front', '', ()),
    ("what's in my Gmail", 'url', '', ()),
    ('open gmail', 'url', '', ()),
    ('check my email', 'front', '', ()),
    ('check my messages', 'front', '', ()),
    ('summarize my Slack messages', 'named', '', ('Slack',)),
    ('reply in Slack saying ok', 'own', 'Slack', ()),
    ('on this page, click Sign in', 'front', '', ()),
    ('press the button that says Submit on the page', 'front', '', ()),
    ('write a note saying go to example.com tomorrow', 'ask', '', ()),
    ('type the URL example.com in the address bar', 'url', '', ()),
    ("write 'meeting at 5' in Notes", 'own', 'Notes', ()),
    ('in the document called Budget, add a row', 'named', '', ('Budget',)),
    ('switch to the Budget window', 'named', '', ('Budget',)),
    ('go back to the other window', 'front', '', ()),
    ('in that window, click Save', 'front', '', ()),
    ('paste it there', 'front', '', ()),
    ('send messages to the team on Slack', 'own', 'Slack', ()),
    ('check mail in Safari', 'own', 'Safari', ()),
    ('open my notes in TextEdit', 'front', 'TextEdit', ()),
    ('email bob@gmail.com the photos', 'front', '', ()),
    ('write to jane.doe@company.co.uk', 'front', '', ()),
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
    ('Open Text Edit', 'front', 'TextEdit', ()),
    ('Open TextEdit. Write hello. Then save it as hello.txt', 'own', 'TextEdit', ()),
    ('save it as hello.txt', 'front', '', ()),
    ('save the document as report.docx on the Desktop', 'front', '', ()),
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
    ('what time is it in Tokyo', 'none', '', ()),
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
    ('type this text: hello', 'front', '', ()),
    ('write this note: buy milk', 'ask', '', ()),
    ('put this one at the top', 'front', '', ()),
    ("type 'this page is great' in the box", 'front', '', ()),
    ('reply to this email saying I agree with this page', 'front', '', ()),
    ('open a new tab', 'front', '', ()),
    ('go to the next page of the article', 'front', '', ()),
    ('look up the weather', 'front', '', ()),
    ('check the weather', 'front', '', ()),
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
    ("search for 'my YouTube tab'", 'front', '', ()),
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
    ('please open text edit', 'front', 'TextEdit', ()),
]

# the fourth review's requests (r9/m.py), with his document in TextEdit in front: (request, kind)
REVIEWED = [
    ('what time is it in Tokyo', 'none'),
    ('how do I take a screenshot on a mac', 'none'),
    ("what's the capital of France", 'none'),
    ("please write a short email to my boss saying I'm sick", 'ask'),
    ('can you summarize this', 'front'),
    ('can you summarize this for me', 'front'),
    ('I need you to fill out this form with my address', 'front'),
    ('summarize it', 'front'),
    ('read this to me', 'front'),
    ('explain this error', 'front'),
    ('what does this error mean', 'front'),
    ('translate this paragraph to Spanish', 'front'),
    ('click on the first result', 'front'),
    ('click the first link', 'front'),
    ('hit enter', 'front'),
    ('press return', 'front'),
    ('press cmd+q', 'front'),
    ('press delete', 'front'),
    ('close the tab', 'front'),
    ('close the dialog', 'front'),
    ('delete this email', 'front'),
    ('delete the selected file', 'front'),
    ('delete everything in this document', 'front'),
    ('select all and delete', 'front'),
    ('clear the form', 'front'),
    ('submit the form', 'front'),
    ('send it', 'front'),
    ('reply saying thanks', 'front'),
    ('reply to the last email saying thanks', 'front'),
    ('bold the second paragraph', 'front'),
    ('make the text bigger', 'front'),
    ('make the title bold', 'front'),
    ('In TextEdit, make the title bold', 'front'),
    ('in textedit make the title bold', 'front'),
    ('In TextEdit, select all and delete', 'front'),
    ('In TextEdit, save the document', 'front'),
    ('In Safari, fill in this form', 'front'),
    ('In Chrome, click sign in', 'own'),
    ('in chrome click the blue button', 'own'),
    ('in Mail, reply to the first email saying ok', 'own'),
    ('in Messages, send hi to Mom', 'own'),
    ('Write "hello" in TextEdit', 'own'),
    ('Type hello world', 'front'),
    ('type hello world in the document', 'front'),
    ('type my address into the address field', 'front'),
    ('write hello in the box', 'front'),
    ('search for cheap flights to Paris', 'front'),
    ('search for Notes app tips', 'front'),
    ('google how to cook rice', 'url'),
    ('look up the meaning of serendipity', 'front'),
    ('find the word budget on this page', 'front'),
    ('find "budget" on the page', 'front'),
    ('go back', 'front'),
    ('go back to the previous page', 'front'),
    ('refresh', 'front'),
    ('reload the page', 'front'),
    ('scroll to the bottom', 'front'),
    ('zoom in', 'front'),
    ('open a new tab and go to cnn.com', 'url'),
    ('open cnn.com', 'url'),
    ('open the settings', 'front'),
    ('open settings and turn on dark mode', 'front'),
    ('turn on dark mode', 'front'),
    ('turn the volume down', 'front'),
    ('mute the sound', 'front'),
    ('take a note: call mom at 5', 'ask'),
    ('remind me to call mom at 5', 'ask'),
    ('add an event tomorrow at 3pm called dentist', 'ask'),
    ('schedule a meeting with Bob on Friday', 'front'),
    ('create a new folder on the desktop called Taxes', 'ask'),
    ('rename the file to budget-final.xlsx', 'front'),
    ('empty the trash', 'front'),
    ('um so like can you open text edit and uh write hello from wingman thanks', 'own'),
    ('okay so what I want is for you to open up notes and jot down milk eggs and bread', 'own'),
    ('hey wingman open safari and go to the new york times', 'own'),
    ('ouvre TextEdit et écris bonjour', 'own'),
    ('öffne Safari und suche nach Katzen', 'own'),
    ('mở Safari và tìm kiếm mèo', 'own'),
    ('abre Safari y busca gatos', 'own'),
    ('write hello from wingman in a new note', 'ask'),
    ('write in Notes: buy milk', 'own'),
    ('Notes: buy milk', 'own'),
    ('mail mom the photos', 'front'),
    ("message mom saying I'm late", 'front'),
    ('send a slack message to the team saying standup is delayed', 'ask'),
    ('on Slack, tell the team standup is delayed', 'own'),
    ('in Discord, say hi', 'front'),
    ('play music', 'front'),
    ('pause the music', 'front'),
    ('play the next song', 'front'),
    ('copy this', 'front'),
    ('copy this and paste it into Notes', 'front'),
    ('copy the link', 'front'),
    ('paste', 'front'),
    ('paste it', 'front'),
    ('undo', 'front'),
    ('undo the last change', 'front'),
    ('redo', 'ask'),
    ('save', 'front'),
    ('save it', 'front'),
    ('print this', 'front'),
    ('print the document', 'front'),
    ('open the document', 'front'),
    ('open the file', 'front'),
    ('open the pdf', 'front'),
    ('close it', 'front'),
    ('quit', 'front'),
    ('quit the app', 'front'),
    ('minimize this window', 'front'),
    ('maximize the window', 'front'),
    ('make this window bigger', 'front'),
    ('log in with my usual password', 'front'),
    ('sign in', 'front'),
    ('sign me in', 'front'),
    ('accept the cookies', 'front'),
    ('dismiss the popup', 'front'),
    ('close the popup', 'front'),
    ('click allow', 'front'),
    ('click OK', 'front'),
    ('press the OK button', 'front'),
    ('click yes', 'front'),
    ('click Delete', 'front'),
    ('click Send', 'front'),
    ('check the checkbox', 'front'),
    ('uncheck remember me', 'front'),
    ('choose large from the size menu', 'front'),
    ('select the second option', 'front'),
    ('drag the file to the trash', 'front'),
    ('drag this file to the trash', 'front'),
    ('move the window to the left', 'front'),
    ('fix the spelling in this document', 'front'),
    ('fix the typos', 'front'),
    ('can you check my grammar', 'front'),
    ('reply', 'front'),
    ('forward this to Bob', 'front'),
    ('forward this email to bob@example.com', 'front'),
    ("what's the weather today", 'none'),
    ("what's on my calendar today", 'front'),
    ('open my calendar', 'front'),
    ('show me my calendar', 'front'),
    ("in Calendar, delete tomorrow's meeting", 'own'),
    ("delete tomorrow's meeting", 'front'),
    ('open finder', 'own'),
    ('in Finder, delete the old files', 'own'),
    ('look at my downloads folder', 'named'),
    ('go to my Downloads folder', 'named'),
    ('open Downloads', 'ask'),
    ('the Photos app: delete the last photo', 'own'),
    ('in Photos delete the last photo', 'own'),
    ('write a reply to this message', 'front'),
    ('reply to this', 'front'),
    ('draft a reply', 'front'),
    ('answer the question on the screen', 'front'),
    ('answer the question in the chat', 'front'),
    ('fill the search box with cats', 'front'),
    ('in the search box type cats', 'front'),
    ('type cats', 'front'),
    ('enter cats', 'front'),
    ("Open TextEdit and write hello, I'll be here", 'own'),
    ('open TextEdit and write a note saying I was here', 'own'),
    ('open TextEdit and write a two-line note: hello from Wingman, glad to be here', 'own'),
    ('open TextEdit and write hello from here', 'own'),
    ('Open TextEdit and write a summary of this page', 'own'),
    ("open TextEdit and write about this weekend's trip", 'own'),
    ('write a summary of this document in a new document', 'front'),
    ("make a new TextEdit document and put this page's title in it", 'own'),
    ('Open TextEdit and write the same note as yesterday', 'own'),
    ('Open TextEdit and write: the current document is a draft', 'own'),
    ('Open TextEdit and write hello. Thanks, that file was great', 'own'),
    ('Open TextEdit and write hello. That email from Bob was weird', 'own'),
    ('Open TextEdit and type the text of this email', 'own'),
    ('write hello in the open TextEdit document', 'front'),
    ('In TextEdit, write hello at the end of my draft', 'front'),
    ('In TextEdit, add a line to my essay', 'front'),
    ('Open TextEdit and write a story about my pet rabbit, he lives in my garden file', 'own'),
    ('open the notes app and add milk to the list', 'own'),
    ('write a note to self in the notes app', 'own'),
    ('Can you write a two line note in TextEdit saying hello from Wingman', 'own'),
    ('I need you to open TextEdit, then write hello from Wingman', 'own'),
    ('TextEdit — write hello from Wingman', 'own'),
    ('using textedit write hello from wingman', 'own'),
    ('in text edit, write hello from wingman', 'own'),
    ('open up TextEdit and write hello', 'own'),
    ('pop open TextEdit and write hello', 'own'),
    ('fire up TextEdit and write hello', 'own'),
    ('get TextEdit open and write hello', 'own'),
    ('go to TextEdit and write hello', 'own'),
    ('switch to TextEdit and write hello', 'own'),
    ('summarize this', 'front'),
    ('scroll down', 'front'),
    ('close this window', 'front'),
    ('check the weather', 'front'),
    ('play some music', 'front'),
    ("what's on my screen?", 'front'),
    ('thanks', 'none'),
    ('make it bold', 'front'),
    ('open Safari', 'own'),
    ('what is this?', 'front'),
    ('read it to me', 'front'),
    ('how do I take a screenshot', 'none'),
    ('press the Save button', 'front'),
    ('type hello into the search box', 'front'),
    ('the second one', 'front'),
]


@pytest.mark.parametrize("request_, kind, app, said", TABLE)
def test_each_request_means_the_window_the_table_says(request_, kind, app, said):
    m = meant(request_, RUNNING, INSTALLED, front_app=FRONT)
    assert (m.kind, m.app, m.names) == (kind, app, said)


def test_the_table_is_the_whole_list_and_counts_by_result():
    kinds = {k: sum(1 for _, kind, _, _ in TABLE if kind == k) for k in ("none", "front", "own", "url", "named",
                                                                         "ask")}
    assert len(TABLE) >= 145 and sum(kinds.values()) == len(TABLE)


FRONT_EVIDENCE = {"pointing", "screen", "ui"}


FRONT_EVIDENCE = {"screen", "pointing", "ui", "plain", "front app"}


@pytest.mark.parametrize("request_", [r for r, *_ in TABLE] + [r for r, _ in REVIEWED] + [
    "", "hello", "do the thing", "Note: buy milk", "Please do this: write hello", "open Flurble", "abre Notas",
    "make it nicer", "summarize everything", "check my email", "what time is it in Tokyo", "write a poem",
    "open Text Edit", "now make it bold", "try again", "delete everything", "send it", "reply to him", "do it",
    "tidy up my desktop", "fix the typo", "translate it to French", "sort by date", "book a table"])
def test_every_result_is_one_of_the_kinds_with_what_it_needs(request_):
    m = meant(request_, RUNNING, INSTALLED, front_app=FRONT)
    assert m.kind in ("none", "front", "named", "url", "own", "ask")
    assert not hasattr(m, "pointed")  # words never exempt a window from asking (G1)
    if m.kind == "front":
        assert m.why in FRONT_EVIDENCE
    if m.kind == "own":
        assert m.app
    if m.kind == "url":
        assert m.url.startswith(("http://", "https://"))
    if m.kind == "none":
        assert not m.app and not m.url and not m.names


@pytest.mark.parametrize("request_, kind", REVIEWED)
def test_each_reviewed_request_gets_its_kind(request_, kind):
    assert meant(request_, RUNNING, INSTALLED, front_app=FRONT).kind == kind


def test_far_fewer_ordinary_requests_are_asked_where():
    """G5: with the gate strict, he is asked where only for creation with no app, an app it does not know, or a bare
    "try again" with nothing to follow (the first change anywhere of his is confirmed by the gate instead)."""
    kinds = {}
    for _, kind in REVIEWED:
        kinds[kind] = kinds.get(kind, 0) + 1
    assert len(REVIEWED) >= 200 and kinds == {"front": 136, "own": 47, "ask": 9, "none": 6, "url": 3, "named": 2}
    assert kinds["ask"] / len(REVIEWED) < 0.05


@pytest.mark.parametrize("request_", ["what time is it in Tokyo", "what's the capital of France",
                                      "how do I take a screenshot", "how do I take a screenshot on a mac", "thanks"])
def test_a_question_that_needs_no_window_adopts_none(request_):
    assert meant(request_, RUNNING, INSTALLED, front_app=FRONT).kind == "none"


@pytest.mark.parametrize("request_", ["what does this error mean", "what app is in front", "what is this?",
                                      "what's on my screen?", "what does it say here?"])
def test_a_question_about_the_screen_is_the_front_window(request_):
    assert meant(request_, RUNNING, INSTALLED, front_app=FRONT).kind == "front"


def test_creation_in_the_app_in_front_is_a_place_of_its_own_and_otherwise_the_front_window():
    assert meant("Open TextEdit and write hello from here", RUNNING, INSTALLED, front_app="TextEdit").kind == "own"
    assert meant("In TextEdit, make the title bold", RUNNING, INSTALLED, front_app="TextEdit").kind == "front"
    assert meant("In TextEdit, make the title bold", RUNNING, INSTALLED, front_app="Safari").kind == "own"
    assert meant("make a new note saying hi", RUNNING, INSTALLED, front_app=FRONT).kind == "ask"


def test_two_apps_the_one_holding_what_he_points_at_is_the_source():
    m = meant("copy this from Safari into Notes", RUNNING, INSTALLED, front_app="Safari")
    assert (m.kind, m.app) == ("front", "Safari")
    m = meant("copy this from Safari into Notes", RUNNING, INSTALLED, front_app="TextEdit")
    assert (m.kind, m.app) == ("own", "Safari")
    m = meant("copy this page into TextEdit", RUNNING, INSTALLED, front_app="Google Chrome")
    assert m.kind == "front"
    assert meant("quit Safari", RUNNING, INSTALLED, front_app=FRONT).why == "quit"  # never a new window first
    assert meant("search for Notes app tips", RUNNING, INSTALLED, front_app=FRONT).app == ""


def test_only_quotes_and_file_names_can_point_at_a_window():
    m = meant('in the "Budget" window, add a row', RUNNING, INSTALLED, front_app=FRONT)
    assert m.exact == ("Budget",)
    assert meant("in notes.txt, add a line", RUNNING, INSTALLED, front_app=FRONT).exact == ("notes.txt",)
    for request_ in ("switch to my YouTube tab", "in the document called Budget, add a row", "this document"):
        assert meant(request_, RUNNING, INSTALLED, front_app=FRONT).exact == ()


@pytest.mark.parametrize("request_", ["try again", "do it again", "now make it bold", "undo that", "again",
                                      "one more time", "also make it red", "the same for the next one",
                                      "make it blue instead"])
def test_a_genuine_follow_up_keeps_the_previous_tasks_place(request_):
    assert meant(request_, RUNNING, INSTALLED, previous="Open TextEdit and write hello").kind == "again"


@pytest.mark.parametrize("request_", ["make it bigger", "paste it there", "send it", "do it", "save it",
                                      "close it"])
def test_a_dummy_it_or_a_short_request_is_not_a_follow_up(request_):
    assert meant(request_, RUNNING, INSTALLED, previous="Open TextEdit and write hello").kind != "again"


@pytest.mark.parametrize("request_", ["try again", "do it again", "again", "one more time", "redo"])
def test_a_bare_try_again_with_nothing_to_follow_is_asked_about(request_):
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
    ("type: open this document in Mail", "front"),              # after a typing verb it is: no app named
    ("open Notes: buy milk", "own"),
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
    assert meant("email bob@gmail.com the photos", RUNNING, INSTALLED).app == ""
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
