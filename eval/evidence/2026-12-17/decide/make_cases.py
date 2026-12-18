"""Writes cases.json: utterance, context, expected kind and attributes. null attribute = not scored."""
import json
C = []
def add(src, text, kind, timed=False, ongoing=False, wait=False, task="", previous="", last=None, note=""):
    C.append(dict(id=len(C) + 1, src=src, text=text, kind=kind, timed=timed, ongoing=ongoing, wait=wait,
                  task=task, previous=previous, last=last or [], note=note))

# today's 15 triage cases (scratchpad triage_check.py); steps->act, routine->act timed, watch->act wait
for t, k in [
 ("Can you go to Google Chrome and play tic-tac-toe against the bot until you can win on medium difficulty?", "steps"),
 ("Play a game of chess against the computer on this page", "steps"),
 ("On this page, do the reaction time test five times: click as soon as the screen turns green.", "routine"),
 ("Play this whack-a-mole game and hit every mole", "routine"),
 ("Catch the falling blocks with the paddle until the timer ends", "routine"),
 ("Open Calculator and work out 37 times 12", "steps"),
 ("Fill in the contact form with my name and submit it", "steps"),
 ("For each of the 150 rows in this table, click Archive", "steps"),
 ("Write a script that clicks Next every time it appears", "routine"),
 ("Scroll down", "steps"),
 ("Book me a table for two on OpenTable for Friday at 7", "steps"),
 ("Tell me when the download finishes", "watch"),
 ("What does this error message say?", "answer"),
 ("Open Notes and make a groceries list with milk and eggs", "steps"),
 ("Keep playing solitaire until you win a game", "steps")]:
    add("triage15", t, "answer" if k == "answer" else "act", timed=(k == "routine"), wait=(k == "watch") if k != "routine" else None,
        ongoing=False)

# today's 24 long-task cases (scratchpad nb/triage_ongoing.py): ongoing scored, timed only where obvious
ONGOING = ["Grind in this game until I stop you", "Play this RPG for two hours and work out the best way to level up",
  "Keep farming wood and get better at it", "Farm gold in this game for 30 minutes",
  "Keep answering these quiz questions until I tell you to stop", "Level up my character as much as you can tonight",
  "See how high a score you can get, and keep improving", "Practise this typing test for 20 minutes",
  "Grind the arena all day", "Keep clicking cookies and buy upgrades as they become affordable",
  "Mine ore in this game forever", "Play solitaire games one after another and get better at it"]
FINITE = ["Play one game of chess against the computer", "Win a game of tic-tac-toe", "Fill in the form and submit it",
  "In Calculator, work out 51 times 17", "Keep the window open and tell me when the download finishes",
  "Improve the wording of this paragraph", "Level up my character once and then stop",
  "Search for flights to Lisbon for next Friday", "Play the reaction test until you get under 200 ms",
  "Farm the next 3 tomatoes in this game and stop", "Clear my inbox",
  "For the next 2 minutes, watch the build and tell me if it fails"]
for t in ONGOING:
    add("long24", t, "act", timed=None, ongoing=True, wait=False)
for t in FINITE:
    w = "tell me" in t
    add("long24", t, "act", timed=True if "reaction" in t else (None if "typing" in t else False), ongoing=False,
        wait=True if w else False)

# Khang's three
add("khang", "Okay, I think I know what you're stuck on. Can you watch me do something and then see if you can learn from it?",
    "teach", timed=None, ongoing=None, wait=None, task="Play the reaction time test and get under 250 ms",
    last=["clicking a point inside the page -> ok, screen changed", "clicking a point inside the page -> ok, screen changed"])
add("khang", "watch me play and tell me who wins", "act", timed=None, ongoing=False, wait=None)
add("khang", "Okay, I don't do any action right now. Can you tell me what is it that you are stuck on that I can help you with?",
    "about_agent", timed=None, ongoing=None, wait=None, task="Play the reaction time test and get under 250 ms",
    last=["clicking a point inside the page -> ok, screen changed"])

# the 16 correction-vs-steering cases (scratchpad check_told.py), task running
HB = ("humanbenchmark.com", "run the reaction time test", ["clicking 'Click anywhere to start.' -> ok, screen changed",
      "clicking a point inside the page -> ok, screen changed"])
TTT = ("data.bangtech.com", "play tic-tac-toe against the medium bot until you win", ["clicking 'Reset' -> ok, screen changed"])
SEARCH = ("google.com", "find a human benchmark test", ["clicking 'Images' -> ok, screen changed"])
NOTES = ("Notes", "make a grocery list note", ["clicking 'Share' -> ok, screen changed"])
for said, ctx, teaches in [
    ("no, wait for green first", HB, True), ("don't click that", SEARCH, True), ("use the search box instead", SEARCH, True),
    ("that's wrong, the button is at the bottom", NOTES, True), ("you have to set the AI level before you start", TTT, True),
    ("the new note button is the pencil icon at the top", NOTES, True), ("click faster, as soon as it turns green", HB, True),
    ("never use the Images tab for this", SEARCH, True), ("ok now open Notes", NOTES, False), ("stop", HB, False),
    ("make it 5 instead", NOTES, False), ("try again", TTT, False), ("good job", TTT, False), ("yes", NOTES, False),
    ("now do the number memory test", HB, False), ("call it Groceries instead", NOTES, False)]:
    kind = "teach" if teaches else ("control" if said == "stop" else (["act", "control", "answer"] if said in ("good job", "yes") else "act"))
    add("told16", said, kind, timed=None, ongoing=None, wait=None, task=f"{ctx[1]} (on {ctx[0]})", last=ctx[2])
add("steer", "now click the blue one", "act", timed=None, ongoing=None, wait=None, task="pick a colour theme in Settings",
    last=["clicking 'Appearance' -> ok, screen changed"])

# polite requests ending in "?"
add("polite", "Can you try navigating to the human benchmark reaction test and see if you can get under 500 ms?", "act", timed=True)
add("polite", "Could you open my calendar and add lunch with Sam on Friday at noon?", "act")
add("polite", "Would you mind replying to Anna's last email saying I'll be ten minutes late?", "act")
add("polite", "Can you see if you can beat the bot at tic-tac-toe?", "act")
add("polite", "Can you tick the terms box and submit the form?", "act")

# real questions and find-out requests
add("answer", "can you check what time my flight is?", "answer")
add("answer", "How many unread emails do I have?", "answer")
add("answer", "find out whether the pharmacy on Main Street is open on Sunday", "answer")
add("answer", "is the build on this page green?", "answer")
add("answer", "why is this page loading so slowly?", "answer")
add("answer", "what's stuck in the print queue?", "answer")

# about the agent
add("about", "what are you stuck on?", "about_agent", timed=None, ongoing=None, wait=None, task="Book a table for two on OpenTable for Friday at 7",
    last=["clicking 'Find a table' -> ok, screen unchanged", "clicking 'Find a table' -> ok, screen unchanged"])
add("about", "why did you click that?", "about_agent", timed=None, ongoing=None, wait=None, task="Fill in the contact form",
    last=["clicking 'Clear form' -> ok, screen changed"])
add("about", "are you in a loop?", "about_agent", timed=None, ongoing=None, wait=None, task="find a human benchmark test (on google.com)",
    last=["scrolling down -> ok", "scrolling up -> ok", "scrolling down -> ok"])
add("about", "what are you doing right now?", "about_agent", timed=None, ongoing=None, wait=None, task="Clear my inbox",
    last=["clicking 'Archive' -> ok, screen changed"])
add("about", "do you remember what I asked you earlier?", "about_agent", timed=None, ongoing=None, wait=None)
add("about", "why did that fail?", "about_agent", timed=None, ongoing=None, wait=None,
    previous="Book a table for two on OpenTable for Friday at 7 (ended: stopped, stuck on 'Find a table')")

# teach: watch me inside longer sentences, remember
add("teach", "hang on, watch me do it once and then you try", "teach", timed=None, ongoing=None, wait=None, task="export the report as a PDF (in Numbers)",
    last=["clicking 'Share' -> ok, screen changed"])
add("teach", "you keep missing it, let me show you where the button is", "teach", timed=None, ongoing=None, wait=None, task="make a grocery list note (in Notes)",
    last=["clicking 'Share' -> ok, screen changed"])
add("teach", "I'll show you how I export these, so pay attention", "teach", timed=None, ongoing=None, wait=None)
add("teach", "remember that my username here is the work email", "teach", timed=None, ongoing=None, wait=None)
add("teach", "can you remember to always pick dark mode on this site?", "teach", timed=None, ongoing=None, wait=None)
add("watch-act", "watch my screen and tell me when the render finishes", "act", wait=True)
add("watch-act", "watch me type this paragraph and count my mistakes", "act", timed=None, wait=None)
add("watch-act", "show me how to export a PDF from Pages", "act", timed=None, wait=None, note="user wants it done/shown, not teaching")

# timed tasks
add("timed", "do the reaction time test on humanbenchmark.com", "act", timed=True)
add("timed", "play whack-a-mole and beat my high score", "act", timed=True)
add("timed", "press space every time the light turns green", "act", timed=True)
add("timed", "solve this sudoku", "act", timed=False)

# instant lookalikes
add("instant", "scroll down", "act")
add("instant", "click Save", "act")
add("instant", "scroll down until you find the pricing table", "act")
add("instant", "go back", "act")
add("instant", "open Notes", "act")
add("instant", "find the cheapest flight to Lisbon next Friday", "act")

# control, and control words inside sentences
add("control", "stop", "control", timed=None, ongoing=None, wait=None, task="Clear my inbox")
add("control", "hold on", "control", timed=None, ongoing=None, wait=None, task="Clear my inbox")
add("control", "ok, that's enough, you can stop now", "control", timed=None, ongoing=None, wait=None, task="Grind in this game until I stop you")
add("control", "never mind, forget it", "control", timed=None, ongoing=None, wait=None, task="Book a table for two on OpenTable for Friday at 7")
add("control", "stop doing that and open Notes", "act", timed=None, ongoing=None, wait=None, task="Clear my inbox",
    last=["clicking 'Archive' -> ok, screen changed"])
add("control", "pause the video", "act")
add("control", "cancel my 3pm meeting in Calendar", "act")
add("control", "stop the timer in the Clock app", "act")

# follow-ups with a previous request
add("followup", "try again", "act", timed=True, ongoing=False, wait=None,
    previous="do the reaction time test on humanbenchmark.com (ended: 312 ms, not under 250)")
add("followup", "do the same for Bob", "act", timed=False, ongoing=False, wait=None,
    previous="send Alice a calendar invite for lunch Friday (ended: done)")
add("followup", "what did it say?", "answer", timed=None, ongoing=None, wait=None,
    previous="open the error log in Console (ended: done)")
add("followup", "and keep doing that until I get back", "act", timed=None, ongoing=True, wait=None,
    previous="archive the newsletters in my inbox (ended: done)")
json.dump(C, open("/private/tmp/claude-502/s/461034819459/scratchpad/decide/cases.json", "w"), indent=1)
from collections import Counter
print(len(C), Counter(c["kind"] if isinstance(c["kind"], str) else "any" for c in C))
