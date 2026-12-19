import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from wingman import lib, loop
from wingman.voice.ptt import PushToTalk


class LiveTests(unittest.TestCase):
    def test_release_only_held_keys_on_original_targets(self):
        with patch.object(lib, "_post_key") as post, patch.object(lib, "wait_for_khang"), \
                patch.object(lib, "_held_keys", set()), patch.object(lib, "chrome_pid") as chrome:
            lib.key_down("right", 123)
            lib.key_down("a", 456)
            lib.key_up("a")
            post.reset_mock()
            lib.release_all()
            lib.release_all()
            post.assert_called_once_with("right", False, 123)
            chrome.assert_not_called()

    def test_stop_during_hold_does_not_release_again_on_new_target(self):
        def stop(*args, **kwargs):
            lib.release_all()
            lib._app = 22

        with patch.multiple(lib, _app=11, _held_keys=set()), patch.object(lib, "_post_key") as post, \
                patch.object(lib, "wait_for_khang"), patch.object(lib, "_pause", side_effect=stop):
            lib.key("a")
            self.assertEqual(post.call_args_list, [call("a", True, 11), call("a", False, 11)])

    def test_hold_releases_original_owner_when_another_app_holds_same_key(self):
        def change_app(*args, **kwargs):
            lib._app = 22

        with patch.multiple(lib, _app=11, _held_keys={(22, "a")}), patch.object(lib, "_post_key") as post, \
                patch.object(lib, "wait_for_khang"), patch.object(lib, "_pause", side_effect=change_app):
            lib.key("a")
            self.assertEqual(post.call_args_list, [call("a", True, 11), call("a", False, 11)])
            self.assertEqual(lib._held_keys, {(22, "a")})

    def test_user_input_ends_long_hold_and_releases_other_keys(self):
        with patch.object(lib, "_held_keys", {(22, "w")}), patch.object(lib, "_post_key") as post, \
                patch.object(lib, "human_idle", side_effect=[5, 0]):
            with self.assertRaisesRegex(RuntimeError, "hold interrupted"):
                lib.key("a", 10, 11)
            self.assertCountEqual(post.call_args_list,
                                  [call("a", True, 11), call("a", False, 11), call("w", False, 22)])
            self.assertFalse(lib._held_keys)

    def test_key_rechecks_window_after_yield(self):
        with patch.object(lib, "window", side_effect=[{"id": 1}, {"id": 2}]) as window, \
                patch.object(lib, "human_idle", side_effect=[0, 5]), patch.object(lib, "_pause"), \
                patch.object(lib, "_held_keys", set()), patch.object(lib, "_post_key") as post:
            with self.assertRaisesRegex(RuntimeError, "Target changed"):
                lib.key_down("return", 11)
            self.assertEqual(window.call_args_list, [call(11), call(11)])
            post.assert_not_called()

    def test_typing_does_not_resume_in_another_field_after_user_input(self):
        with patch.object(lib, "Quartz") as quartz, patch.object(lib, "human_idle", side_effect=[5, 0]), \
                patch.object(lib, "_held_keys", set()):
            with self.assertRaisesRegex(RuntimeError, "Typing interrupted"):
                lib.type_text("ab", 11)
            self.assertEqual([c.args[2] for c in quartz.CGEventKeyboardSetUnicodeString.call_args_list], ["a", "a"])

    def mock_click(self, cursor_after):
        target = Mock()
        appkit = Mock()
        appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_.return_value = target
        self.enterContext(patch.dict("sys.modules", {"AppKit": appkit}))
        self.enterContext(patch.object(lib, "window", return_value={"pid": 11, "x": 10, "y": 20, "w": 100, "h": 100}))
        self.enterContext(patch.object(lib, "human_idle", return_value=5))
        quartz = self.enterContext(patch.object(lib, "Quartz"))
        quartz.CGEventGetLocation.side_effect = [(1, 2), cursor_after]
        quartz.CGEventCreateMouseEvent.side_effect = lambda source, kind, at, button: kind
        return quartz, target

    def test_stop_during_mouse_down_releases_button_and_restores_cursor(self):
        quartz, _ = self.mock_click((15, 26))
        with patch.object(lib, "_pause", side_effect=[None, InterruptedError]), self.assertRaises(InterruptedError):
            lib.click(5, 6, double=True)
        self.assertEqual(quartz.CGEventPost.call_args_list, [
            call(quartz.kCGSessionEventTap, quartz.kCGEventLeftMouseDown),
            call(quartz.kCGSessionEventTap, quartz.kCGEventLeftMouseUp)])
        self.assertEqual(quartz.CGWarpMouseCursorPosition.call_args_list, [call((15, 26)), call((1, 2))])

    def test_focus_loss_cancels_second_click_and_leaves_moved_cursor_alone(self):
        quartz, target = self.mock_click((40, 50))
        target.isActive.side_effect = [True, False]
        with patch.object(lib, "_pause"), self.assertRaisesRegex(RuntimeError, "changed during click"):
            lib.click(5, 6, double=True)
        self.assertEqual(quartz.CGEventPost.call_count, 2)
        quartz.CGWarpMouseCursorPosition.assert_called_once_with((15, 26))

    def test_front_window_ignores_panel_and_keeps_small_foreground_document(self):
        def info(pid, number, width):
            return {"kCGWindowOwnerPID": pid, "kCGWindowNumber": number, "kCGWindowLayer": 0,
                    "kCGWindowBounds": {"X": 0, "Y": 0, "Width": width, "Height": 500}}

        windows = [info(os.getpid(), 1, 680), info(77, 2, 300), info(77, 3, 1200)]
        with patch.object(lib, "_app", None), patch.object(lib.Quartz, "CGWindowListCopyWindowInfo", return_value=windows):
            self.assertEqual(lib.front_window()["id"], 2)
            self.assertEqual(lib.window()["id"], 2)

    def test_brief_tap_clears_listening_without_submitting_audio(self):
        cancel, submit = Mock(), Mock()
        ptt = PushToTalk(Mock(), submit, open_stream=Mock(), on_cancel=cancel)
        ptt.press()
        ptt.release()
        cancel.assert_called_once()
        submit.assert_not_called()

    def test_saved_preference_survives_new_session_and_can_be_forgotten(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(lib, "HOME", root))
        self.enterContext(patch.multiple(loop, LOGS=root / "logs", TASKS=root / "tasks", KHANG=root / "khang.md"))
        first = loop.Loop("test")
        args = {"scope": "global", "key": "pizza size"}
        first.tool("memory", dict(args, action="remember", value="choose large"))
        second = loop.Loop("test")
        second.request = "order pizza"
        self.assertIn("choose large", second._trim(second.msgs)[1]["content"])
        second.tool("memory", dict(args, action="forget"))
        self.assertNotIn("choose large", second._trim(second.msgs)[1]["content"])

    def test_display_profile_roundtrip_for_color_based_controllers(self):
        import numpy as np
        from PIL import ImageCms

        rgb = np.array([[[232, 145, 58], [63, 143, 90], [138, 90, 208]]], dtype=np.uint8)
        source = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        p3 = lib.convert_rgb(rgb, source, "Display P3")
        self.assertEqual(p3.tolist(), [[[220, 149, 76], [84, 141, 95], [131, 92, 201]]])
        profile = Path("/System/Library/ColorSync/Profiles/Display P3.icc").read_bytes()
        np.testing.assert_allclose(lib.convert_rgb(p3, profile, "sRGB"), rgb, atol=2)

    def test_missing_accessibility_withholds_image(self):
        with patch("ApplicationServices.AXIsProcessTrusted", return_value=False):
            with self.assertRaisesRegex(lib.MaskingUnavailable, "Enable Accessibility"):
                lib.secret_fields(123)

    def test_incomplete_password_scan_withholds_image(self):
        import ApplicationServices as ax

        with patch.object(ax, "AXIsProcessTrusted", return_value=True), \
                patch.object(ax, "AXUIElementCreateApplication", return_value=object()), \
                patch.object(ax, "AXUIElementSetMessagingTimeout"), patch.object(ax, "AXUIElementSetAttributeValue"), \
                patch.object(ax, "AXUIElementCopyAttributeValue") as read:
            read.return_value = (ax.kAXErrorCannotComplete, None)
            with self.assertRaises(lib.MaskingUnavailable):
                lib.secret_fields(123)
            with self.assertRaisesRegex(lib.MaskingUnavailable, "timed out"):
                lib.secret_fields(123, budget_s=0)
            read.side_effect = [(0, "AXSecureTextField"), (0, None), (0, None)]
            with self.assertRaisesRegex(lib.MaskingUnavailable, "Cannot locate"):
                lib.secret_fields(123)

    def test_demonstration_skips_unchecked_frames(self):
        from wingman import watch

        with tempfile.TemporaryDirectory() as tmp:
            recording = watch.Watch(Path(tmp), every=0)

            def failure():
                recording._done.set()
                raise lib.MaskingUnavailable("Password field check timed out")

            with patch.object(watch, "_screen", side_effect=failure):
                recording._frames()
            report = recording.stop()
            self.assertEqual(report["frames"], [])
            self.assertIn("timed out", report["frames_error"])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_secret_fields_are_clipped_to_the_observed_window(self):
        import numpy as np

        image = np.full((20, 20, 3), 255, dtype=np.uint8)
        lib.mask_fields(image, 10, 10, 10, [(0, 0, 5, 5), (8, 11, 4, 2)])
        self.assertTrue((image[2:6, :4] == 0).all())
        self.assertEqual(np.count_nonzero(image == 0), 4 * 4 * 3)
