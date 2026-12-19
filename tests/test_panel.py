"""Exercise the actual bundled page in WebKit without showing a window or requesting permissions."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from AppKit import NSApplication, NSPanel, NSScreen
from Foundation import NSURL, NSDate, NSMakeRect, NSRunLoop
from WebKit import WKWebView, WKWebViewConfiguration

from wingman import lib
from wingman.learning import practice, retained
from wingman.memory import Memory
from wingman.window import PAGE, Bridge


class OffscreenCaptionPanel(NSPanel):
    def orderFrontRegardless(self):
        pass  # Exercise the AppKit configuration without displaying a window.


class PanelTests(unittest.TestCase):
    def wait(self, predicate):
        deadline = time.monotonic() + 10
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("WebKit timed out")
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))

    def js(self, source):
        result = []

        def receive(value, error):
            result.append((value, error))

        self.view.evaluateJavaScript_completionHandler_(source, receive)
        self.wait(lambda: result)
        value, error = result[0]
        self.assertIsNone(error)
        return value

    def setUp(self):
        NSApplication.sharedApplication()
        self.view = WKWebView.alloc().initWithFrame_configuration_(((0, 0), (760, 560)), WKWebViewConfiguration.new())
        self.view.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(PAGE)),
                                                      NSURL.fileURLWithPath_(str(PAGE.parent)))
        self.wait(lambda: not self.view.isLoading())
        self.js("window.wingman.limit(400)")

    def test_voice_progress_and_draft(self):
        result = self.js("""
            ask.value = 'my draft'; grow();
            event({kind:'voice', value:'listening'});
            event({kind:'heard', text:'draft a note'});
            event({kind:'state', value:'working'});
            [app.classList.contains('listening'), $('speech').textContent, ask.value]
        """)
        self.assertEqual(list(result), [True, "draft a note", "my draft"])
        result = self.js("""
            event({kind:'voice', value:'transcribing'});
            event({kind:'heard', text:'draft a note', final:true, transcription_ms:205});
            event({kind:'voice', value:'idle'});
            event({kind:'request', text:'draft a note'});
            event({kind:'preview', text:'initial'});
            event({kind:'say', text:'final'});
            event({kind:'usage', calls:2, unpriced:1, input_tokens:500, output_tokens:70, cost_usd:.015});
            event({kind:'latency', first_action_ms:450});
            view('progress');
            [ask.value, talk.querySelectorAll('.say').length, $('metrics').querySelector('strong').textContent, $('metrics').textContent]
        """)
        self.assertEqual(list(result)[:3], ["my draft", 1, "$0.0150+"])
        self.assertIn("205 ms", result[3])
        self.assertIn("450 ms", result[3])

    def test_settings_quit_is_distinct_from_hiding(self):
        result = self.js("""
            const commands = [];
            post = op => commands.push(op);
            view("settings");
            $("quit-wingman").click();
            commands
        """)
        self.assertEqual(list(result), ["permissions", "quit"])
        bridge = Bridge.alloc().initWithLoop_(Mock())
        message = Mock()
        message.body.return_value = {"op": "quit"}
        with patch("wingman.window.NSApplication") as app, patch.object(lib, "close_opened") as cleanup:
            bridge.ptt = Mock(holding=False)
            bridge.userContentController_didReceiveScriptMessage_(None, message)
            bridge.loop.stop.assert_called_once()
            cleanup.assert_called_once()
            app.sharedApplication.return_value.terminate_.assert_called_once_with(None)

    def test_choose_and_preview_a_voice(self):
        result = self.js("""
            const events = [];
            post = (op, value) => events.push([op, value?.key, value?.value]);
            event({kind:"settings", voice:"af_heart", voices:{af_heart:"Heart", bf_emma:"Emma"}});
            const select = $("reply-voice"), first = select.value;
            select.value = "bf_emma";
            select.onchange();
            $("preview-voice").click();
            JSON.stringify([first, events])
        """)
        self.assertEqual(result, '["af_heart",[["set","voice","bf_emma"],["preview_voice",null,null]]]')

    def test_screen_request_is_one_shot_and_respects_picture_setting(self):
        result = self.js("""
            event({kind:'settings', cloud_pictures:true});
            view('talk');
            $('screen').click();
            ask.value = 'read this'; grow(); $('send').click();
            ask.value = 'next'; grow(); $('send').click();
            $('screen').click();
            event({kind:'settings', cloud_pictures:false});
            [...Array.from(talk.querySelectorAll('.me'), n => n.textContent),
             $('screen').disabled, includeScreen()]
        """)
        self.assertEqual(list(result), ["Screen · read this", "next", True, False])

    def test_stop_clears_streaming_reply(self):
        result = self.js("""
            event({kind:'request', text:'first'});
            event({kind:'preview', text:'incomplete'});
            event({kind:'stopped'});
            event({kind:'request', text:'second'});
            event({kind:'say', text:'done'});
            talk.textContent
        """)
        self.assertNotIn("incomplete", result)
        self.assertIn("done", result)

    def test_dock_keeps_replies_compact_and_controls_captions(self):
        result = self.js("""
            event({kind:'request', text:'work'});
            event({kind:'state', value:'working'});
            event({kind:'thinking', text:'reading'});
            const compact = !isOpen() && lastCaption === 'reading' && app.offsetWidth === 236;
            event({kind:'say', text:'done'});
            const responseText = lastCaption;
            event({kind:'settings', captions:false});
            const hidden = !lastCaption && !isOpen();
            $('dot').click();
            [compact, responseText, hidden, isOpen(), talk.textContent.includes('done')]
        """)
        self.assertEqual(list(result), [True, "done", True, True, True])

    def test_caption_ignores_mouse_and_fits_beside_dock(self):
        screen = NSScreen.mainScreen()
        bounds = screen.visibleFrame()
        frame = ((bounds.origin.x + bounds.size.width - 260, bounds.origin.y + 150), (236, 56))
        bridge = Bridge.alloc().initWithLoop_(Mock())
        bridge.panel = Mock(screen=lambda: screen, frame=lambda: NSMakeRect(
            *frame[0], *frame[1]), isVisible=lambda: True, level=lambda: 3, collectionBehavior=lambda: 0)
        with patch("wingman.window.NSPanel", OffscreenCaptionPanel):
            bridge.caption_text = "This reply wraps over more than one line. " * 5
            bridge.update_caption()
            bubble = bridge.caption_panel
            self.assertTrue(bubble.ignoresMouseEvents())
            self.assertFalse(bubble.isKeyWindow())
            self.assertLessEqual(bubble.frame().size.height, 84)
            self.assertLess(bubble.frame().origin.x + bubble.frame().size.width, frame[0][0])
            bridge.caption_text = "Done"
            bridge.update_caption()
            self.assertLess(bubble.frame().size.height, 56)

    def test_access_setup_does_not_block_text_or_leak_into_chat(self):
        result = self.js("""
            event({kind:"settings",cloud_pictures:true});
            event({kind:"permissions", missing:["Screen Recording", "Accessibility"]});
            event({kind:"reveal",height:760});
            const ready = $('screen').disabled && !ask.disabled && !$('talk').textContent.includes("Accessibility");
            $('setup').click();
            const count = $('permissions').querySelectorAll('.set').length;
            event({kind:"permissions", missing:[]});
            [ready, count, $('screen').disabled, $('setup').textContent]
        """)
        self.assertEqual(list(result), [True, 2, False, ""])

    def test_reopening_reveals_conversation_without_toggling_or_losing_draft(self):
        result = self.js("""
            ask.value = "draft"; grow();
            const reveal = () => event({kind:"reveal",height:760});
            reveal(); reveal();
            const shown = isOpen() && app.offsetWidth === 480;
            view('settings'); reveal();
            [shown, app.dataset.view, ask.value, document.activeElement === ask]
        """)
        self.assertEqual(list(result), [True, "talk", "draft", True])

    def test_dock_button_routes_stop_and_hide(self):
        result = self.js("""
            const actions = [];
            post = op => { if (op !== 'caption') actions.push(op); };
            $('stop').click();
            event({kind:'voice', value:'listening'});
            $('stop').click();
            event({kind:'voice', value:'idle'});
            event({kind:'state', value:'working'});
            $('stop').click();
            actions
        """)
        self.assertEqual(list(result), ["hide", "stop", "stop"])

    def test_startup_notice_and_persistent_correction(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(lib, HOME=root, SETTINGS=root / "settings.json"))
        path = root / "memory.db"
        loop = Mock(folder=None, memory=Memory(path))
        loop.memory.remember("size", "large", when="pizza")
        bridge = Bridge.alloc().initWithLoop_(loop)
        bridge.view, bridge.settings, bridge.panel = self.view, {}, Mock(screen=lambda: None)
        bridge.push(dict(kind="say", text="startup notice"))
        bridge.webView_didFinishNavigation_(self.view, None)
        self.assertIn("startup notice", self.js("talk.textContent"))
        message = Mock()
        message.body.return_value = dict(op="correct", scope="global", key="size", value="small", when="pizza")
        bridge.userContentController_didReceiveScriptMessage_(None, message)
        self.assertIn("correction", self.js("$('entries').textContent"))
        self.assertEqual(Memory(path).context(None, "pizza")[0]["value"], "small")
        message.body.return_value = dict(op="forget", scope="global", key="size")
        bridge.userContentController_didReceiveScriptMessage_(None, message)
        self.assertFalse(Memory(path).entries())

    def test_outcome_history_expands_and_collapses(self):
        result = self.js("""
            let action;
            post = (op, data) => action = [op, data?.scope, data?.key];
            view('memory');
            event({kind:'memories', entries:[{scope:'task:quest', key:'route', value:'stairs',
                kind:'outcome', successes:1, failures:0}]});
            $('entries').querySelector('button').click();
            event({kind:'history', scope:'task:quest', key:'route', rows:[
                {success:false, current:false, observed:1000, origin:'run-1', lesson:'<b>bridge</b>'}]});
            const text = $('entries').textContent;
            $('entries').querySelector('button').click();
            JSON.stringify([action,text.includes("Failed"),text.includes("<b>bridge</b>"),
                $('entries').textContent.includes("bridge")])
        """)
        self.assertEqual(result, '[["history","task:quest","route"],true,true,false]')

    def test_memory_control_messages(self):
        result = self.js("""
            const posted = [];
            post = (op, data) => posted.push([op, data?.value || data?.key]);
            view('memory');
            event({kind:'memories', entries:[{scope:'global', key:'size', value:'<b>large</b>',
                kind:'preference', when:'pizza', source:'correction'}]});
            $('entries').querySelector('button').click();
            $('entries').querySelector('textarea').value = 'small';
            $('entries').querySelector('button').click();
            drawMemories();
            const forget = $('entries').querySelector('button:last-child');
            forget.click(); forget.click();
            JSON.stringify(posted)
        """)
        self.assertEqual(result, '[["memories",null],["correct","small"],["forget","size"]]')

    def test_retained_skill_visible_without_controller_runs(self):
        text = self.js("""
            event({kind:'runs', task:'orders', rows:[], skills:[
                {skill:'dispatch', scores:[8,2,10,3,7], reason:'Passed five cases'}]});
            view('progress');
            $('progress').textContent
        """)
        self.assertIn('dispatch', text)
        self.assertIn('Median 7', text)
        self.assertNotIn('No runs yet', text)

    def test_apply_from_webkit_without_model_call(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(lib, "HOME", root))
        task = root / "tasks" / "double"
        task.mkdir(parents=True)
        (task / "grade.py").write_text(
            "def case(seed): return seed\ndef grade(seed, result): return 1 if result == seed * 2 else None")
        draft = task / "draft.py"
        draft.write_text("import json,sys; print(json.load(sys.stdin)*2)")
        practice(task, action="compare", skill="double", file=draft.name, grader="grade.py")
        draft.unlink()
        bridge = Bridge.alloc().initWithLoop_(Mock())
        bridge.ready, bridge.view = True, self.view
        bridge.panel = NSPanel.alloc().init()
        controller = self.view.configuration().userContentController()
        controller.addScriptMessageHandler_name_(bridge, "wingman")
        self.addCleanup(controller.removeScriptMessageHandlerForName_, "wingman")
        bridge.push(dict(kind="runs", task="double", rows=[], skills=retained(task)))
        self.js("view('progress'); $('skills').querySelector('details').open = true")
        self.js("$('skills').querySelector('textarea').value = '21'; $('skills').querySelector('button').click()")
        self.wait(lambda: self.js("localJob === null"))
        self.assertIn("42 · ", self.js("$('skills').querySelector('output').textContent"))
        bridge.loop.send.assert_not_called()
