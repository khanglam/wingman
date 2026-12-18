"""Where a task starts (where.meant, docs/working-window.md): the rules in order, and the usability review's 212
ordinary requests (r11), each with where it starts. The words decide only where a task starts: nothing here makes a
window exempt from asking before a change (yours.py)."""

import pytest

from wingman.live.where import app_in, apps_in, meant

RUNNING = ["Google Chrome", "TextEdit", "Notes", "Mail", "Messages", "Finder", "Terminal", "Safari", "Music",
           "Slack", "Preview", "Calendar", "Spotify"]
INSTALLED = RUNNING + ["Weather", "Pages", "Maps", "Numbers", "Calculator", "Keynote", "Reminders", "Contacts",
                       "Photos", "Zoom", "Microsoft Word", "Visual Studio Code", "System Settings", "Clock", "Books"]

# (request, kind, app): with his TextEdit document in front
REQUESTS = [
    ("what's the capital of Australia", 'none', ''),
    ('how many ounces in a cup?', 'none', ''),
    ('whats 15% of 80', 'none', ''),
    ('who won the world cup in 2022', 'none', ''),
    ('how do i make a folder on my mac', 'none', ''),
    ('is it going to rain tomorrow', 'none', ''),
    ("translate 'good morning' to vietnamese", 'none', ''),
    ('what day is christmas this year', 'none', ''),
    ('define serendipity', 'none', ''),
    ('remind me what a VPN is', 'none', ''),
    ('convert 100 usd to euros', 'none', ''),
    ('can you help me', 'none', ''),
    ('what can you do?', 'none', ''),
    ('who are you', 'none', ''),
    ('are you listening', 'none', ''),
    ("what's this error", 'front', ''),
    ('what does this button do', 'front', ''),
    ('read this to me', 'front', ''),
    ('summarize this article', 'front', ''),
    ("explain what's on my screen", 'front', ''),
    ('is this email a scam?', 'front', ''),
    ("what's the total on this invoice", 'front', ''),
    ('what song is playing', 'front', ''),
    ('how many unread emails do I have', 'app', 'Mail'),
    ('which tab has my bank', 'front', ''),
    ('click the blue Continue button', 'front', ''),
    ('scroll down', 'front', ''),
    ('scroll to the bottom', 'front', ''),
    ('press enter', 'front', ''),
    ('hit cancel', 'front', ''),
    ('close this window', 'front', ''),
    ('close the popup', 'front', ''),
    ('go back', 'front', ''),
    ('refresh', 'front', ''),
    ('zoom in', 'front', ''),
    ('select all', 'front', ''),
    ('copy that', 'front', ''),
    ('paste it here', 'front', ''),
    ('undo', 'front', ''),
    ('undo that', 'front', ''),
    ('make the title bold', 'front', ''),
    ('make this text bigger', 'front', ''),
    ('change the font to Helvetica', 'front', ''),
    ('fix the typos', 'front', ''),
    ('fix the spelling in this document', 'front', ''),
    ('add a heading at the top', 'front', ''),
    ('delete the last paragraph', 'front', ''),
    ('center the title', 'front', ''),
    ('highlight the second line in yellow', 'front', ''),
    ('save it', 'front', ''),
    ('save this as budget-2027.txt', 'front', ''),
    ('print this', 'front', ''),
    ('rename this file to taxes.pdf', 'front', ''),
    ('rename the file to invoice-march', 'front', ''),
    ('sort this sheet by column B', 'front', ''),
    ('sort by date', 'front', ''),
    ('fill in this form with my details', 'front', ''),
    ('fill out the form', 'front', ''),
    ('type my address in the shipping field', 'front', ''),
    ('enter my email in the box', 'front', ''),
    ('reply to this email saying thanks', 'front', ''),
    ("reply saying I'll be there at 5", 'front', ''),
    ('forward this to Alex', 'front', ''),
    ('archive this email', 'front', ''),
    ('mark all as read', 'front', ''),
    ('unsubscribe from this', 'front', ''),
    ('accept the cookies', 'front', ''),
    ('dismiss the notification', 'front', ''),
    ('log me in', 'front', ''),
    ('sign out', 'front', ''),
    ('turn on dark mode', 'front', ''),
    ('turn the volume down', 'front', ''),
    ('mute', 'front', ''),
    ('make the window full screen', 'front', ''),
    ('move this window to the left', 'front', ''),
    ('minimize everything', 'front', ''),
    ('play this game', 'front', ''),
    ('keep clicking the green box', 'front', ''),
    ('click the green box as fast as you can', 'front', ''),
    ('play the reaction time test', 'front', ''),
    ('beat my high score', 'front', ''),
    ('keep pressing space', 'front', ''),
    ('click when it turns green', 'front', ''),
    ('play snake', 'front', ''),
    ('play the next video', 'front', ''),
    ('pause the video', 'front', ''),
    ('skip the ad', 'front', ''),
    ('open Safari', 'app', 'Safari'),
    ('open safari', 'app', 'Safari'),
    ('launch chrome', 'app', 'Google Chrome'),
    ('open textedit', 'app', 'TextEdit'),
    ('open text edit and type a shopping list', 'new', 'TextEdit'),
    ('Open TextEdit and write a letter to my landlord', 'new', 'TextEdit'),
    ('open notes and write down my wifi password', 'new', 'Notes'),
    ('in Notes, make a new note called groceries', 'new', 'Notes'),
    ('start a new email to mom', 'new', 'Mail'),
    ('write an email to my boss asking for friday off', 'new', 'Mail'),
    ('compose an email in Mail to sarah@example.com', 'new', 'Mail'),
    ('open Mail and check for new messages', 'app', 'Mail'),
    ('check my mail', 'app', 'Mail'),
    ("text Sam I'm running late", 'new', 'Messages'),
    ('send Sam a message saying on my way', 'new', 'Messages'),
    ('open Messages and tell Alex happy birthday', 'app', 'Messages'),
    ('open calculator and work out 34 times 19', 'app', 'Calculator'),
    ('calculate 34*19', 'none', ''),
    ('open spotify and play lofi', 'app', 'Spotify'),
    ('play taylor swift on spotify', 'app', 'Spotify'),
    ('play jazz in Music', 'app', 'Music'),
    ('open System Settings and turn on Do Not Disturb', 'app', 'System Settings'),
    ('turn on bluetooth in settings', 'app', 'System Settings'),
    ('open Finder', 'app', 'Finder'),
    ('show me my downloads folder', 'front', ''),
    ('open my Downloads folder', 'front', ''),
    ('find the file called resume.pdf', 'front', ''),
    ('open resume.pdf', 'front', ''),
    ('open budget.xlsx in Numbers', 'app', 'Numbers'),
    ('open the pdf in preview', 'app', 'Preview'),
    ('open terminal', 'app', 'Terminal'),
    ('run ls in terminal', 'app', 'Terminal'),
    ('open vs code', 'app', 'Visual Studio Code'),
    ("open Slack and message the team I'm out today", 'app', 'Slack'),
    ('open zoom', 'app', 'Zoom'),
    ('open Calendar and add lunch with Jo on Friday at noon', 'app', 'Calendar'),
    ('add an event tomorrow at 3pm called dentist', 'new', 'Calendar'),
    ('set a reminder to call mom at 6', 'new', 'Reminders'),
    ('create a new reminder to buy milk', 'new', 'Reminders'),
    ('make a new spreadsheet with my monthly expenses', 'front', ''),
    ('make a new document', 'new', 'TextEdit'),
    ('write a poem about the ocean', 'new', 'TextEdit'),
    ('draft a cover letter', 'new', 'TextEdit'),
    ('write a story for my kid', 'new', 'TextEdit'),
    ('take a note: call the plumber', 'new', 'Notes'),
    ('jot down 555-1234', 'new', 'Notes'),
    ('open chrom', 'ask', ''),
    ('open txtedit and write hi', 'ask', ''),
    ('lauch safari', 'app', 'Safari'),
    ('open Flurble', 'ask', ''),
    ('open Photoshop', 'ask', ''),
    ('open Notes in a new window', 'new', 'Notes'),
    ('go to amazon.com', 'url', ''),
    ('go to youtube', 'url', ''),
    ('play lo-fi on youtube', 'url', ''),
    ('search google for best pizza near me', 'url', ''),
    ('google how to boil an egg', 'url', ''),
    ('look up flights to hanoi', 'front', ''),
    ('find me a cheap hotel in Da Nang', 'front', ''),
    ('check the weather', 'front', ''),
    ('whats the weather today', 'none', ''),
    ('show me the news', 'front', ''),
    ('open gmail', 'url', ''),
    ('check my gmail', 'url', ''),
    ('open reddit and find posts about macs', 'url', ''),
    ('open wikipedia page for Vietnam', 'url', ''),
    ('go to github.com/anthropics', 'url', ''),
    ('open https://example.com/form', 'url', ''),
    ('open localhost:3000', 'url', ''),
    ('go to 192.168.1.1 and log in', 'url', ''),
    ('watch netflix', 'url', ''),
    ('order paper towels on amazon', 'url', ''),
    ('in this tab go to bbc.com', 'url', ''),
    ('copy this into a new Notes note', 'front', ''),
    ('copy the address from Safari and paste it in Maps', 'app', 'Safari'),
    ('take the table from Chrome and put it in Numbers', 'app', 'Google Chrome'),
    ('save this page as a PDF', 'front', ''),
    ('attach resume.pdf to an email to bob@example.com', 'app', 'Mail'),
    ('copy my notes into TextEdit', 'app', 'TextEdit'),
    ('switch to my YouTube tab', 'front', ''),
    ('go to the Gmail tab', 'front', ''),
    ('switch to the "Budget" window', 'front', ''),
    ('in the document called Plan, add a line', 'front', ''),
    ('close my bank tab', 'front', ''),
    ('bring up the Zoom window', 'app', 'Zoom'),
    ('try again', 'none', ''),
    ('again', 'none', ''),
    ('do it again but slower', 'front', ''),
    ('now make it bold', 'front', ''),
    ('also add a title', 'front', ''),
    ('make it red', 'front', ''),
    ('send it', 'front', ''),
    ("that's wrong, undo", 'front', ''),
    ('no, the other one', 'front', ''),
    ('keep going', 'none', ''),
    ('continue', 'none', ''),
    ('stop', 'front', ''),
    ('first open Notes then write my todo list then email it to me', 'new', 'Notes'),
    ('open safari, go to apple.com and find the price of the macbook air', 'url', 'Safari'),
    ('mở Safari', 'app', 'Safari'),
    ('viết một bài thơ', 'new', 'TextEdit'),
    ('abre Chrome y busca recetas', 'app', 'Google Chrome'),
    ('écris bonjour dans TextEdit', 'new', 'TextEdit'),
    ('öffne Notizen', 'ask', ''),
    ('mở youtube', 'url', ''),
    ('what model are you using', 'none', ''),
    ('stop listening', 'none', ''),
    ('use the local model', 'none', ''),
    ('how much have you spent today', 'none', ''),
    ('show me my settings', 'none', ''),
    ('remember that my email is me@example.com', 'front', ''),
    ('watch me', 'front', ''),
    ('watch me do this', 'front', ''),
    ('thanks', 'none', ''),
    ('never mind', 'none', ''),
    ('hi', 'none', ''),
    ('ok', 'none', ''),
    ('yes', 'none', ''),
    ('help', 'none', ''),
    ('next', 'front', ''),
    ('down', 'front', ''),
    ('enter', 'front', ''),
    ('bold', 'front', ''),
    ('?', 'none', ''),
    ('', 'none', ''),
]


@pytest.mark.parametrize("request_, kind, app", REQUESTS)
def test_each_ordinary_request_starts_where_the_table_says(request_, kind, app):
    m = meant(request_, RUNNING, INSTALLED, front_app="TextEdit")
    assert (m.kind, m.app) == (kind, app)


@pytest.mark.parametrize("front", ["TextEdit", "Google Chrome", "Finder", "Terminal", ""])
def test_fewer_than_3_percent_of_ordinary_requests_ask_where(front):
    asks = [r for r, *_ in REQUESTS if meant(r, RUNNING, INSTALLED, front_app=front).kind == "ask"]
    assert len(REQUESTS) == 212 and len(asks) / len(REQUESTS) < 0.03
    assert all(meant(r, RUNNING, INSTALLED, front_app=front).why == "unknown app" for r in asks)


@pytest.mark.parametrize("request_", [r for r, *_ in REQUESTS] + [
    "", "do the thing", "Note: buy milk", "Please do this: write hello", "make it nicer", "now make it bold",
    "delete everything", "reply to him", "tidy up my desktop", "translate it to French", "book a table"])
def test_every_result_is_one_of_the_kinds_with_what_it_needs(request_):
    m = meant(request_, RUNNING, INSTALLED, front_app="TextEdit")
    assert m.kind in ("none", "front", "url", "new", "app", "ask")
    assert not hasattr(m, "pointed") and not hasattr(m, "exact")  # words never exempt a window
    if m.kind in ("new", "app"):
        assert m.app
    if m.kind == "url":
        assert m.url.startswith(("http://", "https://"))
    if m.kind == "ask":
        assert m.wanted


# ---------------------------------------------------------------- 1. app names first, the longest name first

@pytest.mark.parametrize("request_, kind", [("quit Google Chrome", "app"), ("open Google Chrome", "app"),
                                            ("in Google Chrome, click Compose", "app"),
                                            ("open google chrome and search for cats", "app"),
                                            ("in Microsoft Word, write a letter", "new"),
                                            ("open System Settings and turn on Do Not Disturb", "app")])
def test_full_app_names_are_apps_never_a_site_or_a_search(request_, kind):
    m = meant(request_, RUNNING, INSTALLED, front_app="TextEdit")
    want = "Microsoft Word" if "Word" in request_ else "System Settings" if "System" in request_ else "Google Chrome"
    assert (m.kind, m.app, m.url) == (kind, want, "")


@pytest.mark.parametrize("request_, wanted, suggest", [("open chrom", "chrom", "Google Chrome"),
                                                       ("open txtedit and write hi", "txtedit", "TextEdit"),
                                                       ("open Flurble", "Flurble", ""),
                                                       ("launch spotifi", "spotifi", "Spotify")])
def test_an_app_it_does_not_know_asks_with_the_closest_name(request_, wanted, suggest):
    m = meant(request_, RUNNING, INSTALLED)
    assert (m.kind, m.wanted, m.suggest) == ("ask", wanted, suggest)


# ---------------------------------------------------------------- 3. the destination; reading from a source

def test_the_destination_is_the_app_after_in_into_to_with_or_the_only_one():
    assert meant("open Notes and write hello", RUNNING, INSTALLED).app == "Notes"
    assert meant("write hello with TextEdit", RUNNING, INSTALLED).app == "TextEdit"
    m = meant("open Safari and write the price into TextEdit", RUNNING, INSTALLED)
    assert (m.kind, m.app) == ("new", "TextEdit")


@pytest.mark.parametrize("front", ["Safari", "TextEdit"])
def test_reading_from_one_app_into_another_starts_in_the_sources_window(front):
    for request_ in ("copy the address from Safari and paste it in Notes",
                     "take the table from Safari and put it in TextEdit"):
        m = meant(request_, RUNNING, INSTALLED, front_app=front)
        assert (m.kind, m.app) == ("app", "Safari"), request_  # its existing window, never a new empty one
    assert meant("copy this into a new Notes note", RUNNING, INSTALLED, front_app=front).kind == "front"


def test_making_something_in_an_app_is_its_own_new_window_else_its_main_window():
    assert meant("Open TextEdit and write hello from here", RUNNING, INSTALLED, front_app="TextEdit").kind == "new"
    assert meant("In TextEdit, make the title bold", RUNNING, INSTALLED, front_app="TextEdit").kind == "app"
    assert meant("In TextEdit, add a heading at the top", RUNNING, INSTALLED).kind == "app"
    assert meant("write hi in the open TextEdit document", RUNNING, INSTALLED).kind == "app"
    assert meant("quit Safari", RUNNING, INSTALLED).why == "quit"  # never a new window first


# ---------------------------------------------------------------- 4. the standard kinds of thing

@pytest.mark.parametrize("request_, kind, app", [
    ("write an email to my boss", "new", "Mail"), ("check my mail", "app", "Mail"),
    ("text Sam I'm late", "new", "Messages"), ("send Sam a message saying hi", "new", "Messages"),
    ("set a reminder to call mom", "new", "Reminders"), ("remind me to buy milk", "new", "Reminders"),
    ("add an event on Friday called lunch", "new", "Calendar"), ("what's on my calendar", "app", "Calendar"),
    ("make a new note saying hi", "new", "Notes"), ("take a note: call the plumber", "new", "Notes"),
    ("write a poem", "new", "TextEdit"), ("draft a cover letter", "new", "TextEdit"),
    ("is this email a scam?", "front", ""), ("enter my email in the box", "front", ""),
    ("remind me what a VPN is", "none", "")])
def test_a_request_for_a_standard_kind_of_thing_goes_to_its_app(request_, kind, app):
    m = meant(request_, RUNNING, INSTALLED, front_app="TextEdit")
    assert (m.kind, m.app) == (kind, app)


# ---------------------------------------------------------------- 5. no window

@pytest.mark.parametrize("request_", ["what time is it in Tokyo", "what's the capital of France", "how do I take a "
                                      "screenshot on my mac", "translate 'good morning' to French", "thanks",
                                      "help", "use the local model", "stop listening", "yes", "never mind",
                                      "try again", "continue", "what model are you using"])
def test_a_plain_question_or_a_request_to_wingman_needs_no_window(request_):
    assert meant(request_, RUNNING, INSTALLED, front_app="TextEdit").kind == "none"


@pytest.mark.parametrize("request_", ["what does this error mean", "what is this?", "what's on my screen?",
                                      "what does it say here?", "which tab has my bank"])
def test_a_question_about_the_screen_is_the_front_window(request_):
    assert meant(request_, RUNNING, INSTALLED, front_app="TextEdit").kind == "front"


# ---------------------------------------------------------------- follow-ups

@pytest.mark.parametrize("request_", ["try again", "do it again", "now make it bold", "undo that", "again",
                                      "one more time", "also make it red", "the same for the next one",
                                      "make it blue instead"])
def test_a_genuine_follow_up_keeps_the_previous_tasks_place(request_):
    assert meant(request_, RUNNING, INSTALLED, previous="Open TextEdit and write hello").kind == "again"


@pytest.mark.parametrize("request_", ["make it bigger", "paste it there", "send it", "do it", "save it",
                                      "close it", "close this window", "now open Safari", "then go to example.com"])
def test_a_dummy_it_or_a_request_that_names_or_opens_is_not_a_follow_up(request_):
    assert meant(request_, RUNNING, INSTALLED, previous="Open TextEdit and write hello").kind != "again"


# ---------------------------------------------------------------- the words themselves

@pytest.mark.parametrize("request_, kind", [
    ("Please do this: open TextEdit and write hello", "new"),  # a colon at the start is not a payload
    ("Note: open Notes and add milk", "new"),
    ("type here: hello", "front"),
    ("type: open this document in Mail", "front"),             # after a typing verb it is: no app named
    ("in TextEdit type: open this document in Mail", "app"),
])
def test_a_colon_marks_what_to_type_only_after_a_typing_verb_or_this_x(request_, kind):
    assert meant(request_, RUNNING, INSTALLED).kind == kind


@pytest.mark.parametrize("request_, app", [
    ("open Text Edit", "TextEdit"), ("open textedit", "TextEdit"), ("open TEXTEDIT", "TextEdit"),
    ("open Chrome", "Google Chrome"), ("open VS Code", "Visual Studio Code"), ("open safari", "Safari"),
    ("open Word", "Microsoft Word"), ("in notes, add milk", "Notes"), ("in Notes, add milk", "Notes"),
    ("summarize my Slack messages", ""), ("check my messages", ""), ("play some music", ""),
    ("show me my photos", ""), ("set a timer on the clock", ""), ("preview the file", ""),
    ("check the weather", ""), ("go home", ""), ("read my books", ""),
    ("open Wingman.app", ""), ("email bob@mail.com", ""), ("send it to jane@notes.io", ""),
    ("in Finder, open the Pages folder", "Finder"), ("open terminal", "Terminal"),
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

    for request_ in ("open Text Edit", "In Calculator, add 2", "summarize my Slack messages", "open Brave"):
        assert _named_app(request_, INSTALLED) == app_in(request_, INSTALLED)
    assert instant._installed("text edit", lambda: INSTALLED) == "TextEdit"


def test_file_names_and_email_addresses_are_not_apps_or_sites():
    assert meant("email bob@gmail.com the photos", RUNNING, INSTALLED).app == "Mail"  # the kind, not the address
    assert apps_in("open notes.txt in TextEdit", RUNNING, INSTALLED) == ["TextEdit"]
    assert apps_in("open the Pages backup.txt file", RUNNING, INSTALLED) == []  # words of a file name


def test_a_site_named_as_a_tab_is_a_name_not_an_address():
    for request_ in ("switch to my YouTube tab", "go to the Gmail tab"):
        m = meant(request_, RUNNING, INSTALLED)
        assert m.kind == "front" and m.names, request_


def test_addresses_are_taken_whole():
    assert meant("go to localhost:8000", RUNNING).url == "http://localhost:8000"
    assert meant("open 192.168.1.1", RUNNING).url == "http://192.168.1.1"
    assert meant("visit apple.com.au", RUNNING).url == "https://apple.com.au"
    assert meant("play lo-fi on YouTube", RUNNING).url == "https://www.youtube.com"


def test_two_word_app_names_count_in_any_case_and_open_verbs_only_start_a_request():
    assert app_in("quit system settings", RUNNING, INSTALLED) == "System Settings"
    assert app_in("quit microsoft word", RUNNING, INSTALLED) == "Microsoft Word"
    assert meant("press Start Over on the page", RUNNING, INSTALLED).kind == "front"  # "Start" is a button here
