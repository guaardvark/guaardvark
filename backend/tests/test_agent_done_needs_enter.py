"""A "done" after text was typed into the browser's address bar, with no Enter
after it, is refused once and names Enter (issue #716).

Run of 2026-12-30 in the container (#697 run 2): ctrl+l, then
"type wikipedia.org" into the bar, then "done" with the proof that Wikipedia
was open. The screen showed a new tab with the address typed in the bar and
Wikipedia as a suggestion; the page had never been loaded, and the run ended
as completed and verified. A second done in a row is sent as Enter."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("GUAARDVARK_MODE", "test")

from PIL import Image


class _Screen:
    """A screen whose picture changes after every key, so each step shows an effect."""

    def __init__(self):
        self.actions = []
        self._shade = 200

    def capture(self):
        return Image.new("RGB", (1280, 720), color=(self._shade,) * 3), (100, 100)

    def _changed(self):
        self._shade = (self._shade + 37) % 256

    def click(self, x, y, button="left", clicks=1):
        self.actions.append(("click", x, y))
        self._changed()
        return {"success": True}

    def move(self, x, y):
        return {"success": True}

    def type_text(self, text, interval=0.05, **kw):
        self.actions.append(("type", text))
        self._changed()
        return {"success": True}

    def hotkey(self, *keys):
        self.actions.append(("hotkey", [str(k).lower() for k in keys]))
        self._changed()
        return {"success": True}

    def scroll(self, x, y, amount=-3):
        return {"success": True}

    def screen_size(self):
        return (1280, 720)

    def cursor_position(self):
        return (100, 100)


CTRL_L = '{"action": "hotkey", "keys": ["ctrl", "l"], "reasoning": "focus the address bar"}'
TYPE = ('{"action": "type", "text": "wikipedia.org", "target_description": "address bar input field", '
        '"reasoning": "type the address"}')
DONE = ('{"action": "done", "status": "COMPLETE", "reasoning": "Wikipedia is open", '
        '"success_proof": "Wikipedia shown in the address bar dropdown"}')
ENTER = '{"action": "hotkey", "keys": ["Return"], "reasoning": "open the page"}'


class TestDoneNeedsEnter(unittest.TestCase):
    def setUp(self):
        from backend.services.agent_control_service import AgentControlService, BrainEye
        from backend.utils.vision_analyzer import VisionResult
        self.replies = []
        self.prompts = []

        def analyze(_self, image, prompt="", **kw):
            self.prompts.append(prompt)
            text = self.replies.pop(0) if self.replies else DONE
            return VisionResult(description=text, model_used="qwen3.5:9b")

        patches = [
            patch.object(AgentControlService, "resolve_brain_eye", staticmethod(
                lambda active="", screen_size=None: BrainEye(
                    "qwen3.5:9b", "qwen3.5:9b", True, "native", "test", sees=True))),
            patch.object(AgentControlService, "_preload_models", lambda self, analyzer: 0.0),
            patch("backend.services.agent_control_service._eye_accuracy_px", lambda *a: None),
            patch("backend.utils.vision_analyzer.VisionAnalyzer.analyze", analyze),
            patch("backend.utils.vision_analyzer.VisionAnalyzer.text_query",
                  lambda _self, *a, **kw: VisionResult(description="yes", model_used="qwen3.5:9b")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.svc = AgentControlService()

    def _run(self, *replies):
        self.replies = list(replies)
        self.screen = _Screen()
        return self.svc.execute_task("open Firefox with wikipedia", self.screen, max_steps=8)

    def test_done_before_enter_is_refused_and_the_next_enter_finishes(self):
        result = self._run(CTRL_L, TYPE, DONE, ENTER, DONE)
        self.assertTrue(result.success, result.reason)
        self.assertIn(("hotkey", ["return"]), self.screen.actions)
        refused = [st for st in result.steps if (st.result or {}).get("reason") == "done_before_enter"]
        self.assertEqual(len(refused), 1)
        self.assertIn("Enter", refused[0].result["error"])

    def test_a_second_done_is_sent_as_enter(self):
        # 2027-01-01 container run: refused once, the model said done again
        # and the page never loaded.
        result = self._run(CTRL_L, TYPE, DONE, DONE, DONE)
        self.assertTrue(result.success, result.reason)
        self.assertEqual(self.screen.actions[-1], ("hotkey", ["return"]))
        sent = [st for st in result.steps if st.action.action_type == "hotkey" and st.action.keys == ["Return"]]
        self.assertEqual(len(sent), 1)
        self.assertIn("Sent Enter instead", sent[0].action.reasoning)

    def test_a_done_after_ctrl_l_on_the_unsent_address_is_sent_as_enter(self):
        # 2027-01-01 17:33 container run: refused, then ctrl+l (which only
        # selects the typed address), then done, and it ended as verified.
        result = self._run(CTRL_L, TYPE, DONE, CTRL_L, DONE, DONE)
        self.assertTrue(result.success, result.reason)
        self.assertEqual(self.screen.actions[-1], ("hotkey", ["return"]))
        self.assertEqual([st.result.get("reason") for st in result.steps if st.action.action_type == "done"],
                         ["done_before_enter"])

    def test_a_done_with_nothing_typed_is_not_held(self):
        result = self._run(CTRL_L, DONE)
        self.assertTrue(result.success, result.reason)
        self.assertNotIn(("hotkey", ["return"]), self.screen.actions)


class TestAddressBarTextUnsent(unittest.TestCase):
    def setUp(self):
        from backend.services.agent_control_service import AgentControlService
        self.svc = AgentControlService()
        self.svc._action_history = []

    def _add(self, kind, target="", text="", keys=None, failed=False, result=None):
        from backend.services.agent_control_service import ActionStep, AgentAction
        a = AgentAction(action_type=kind, target_description=target, text=text, keys=keys or [])
        self.svc._action_history.append(
            ActionStep(action=a, result=result or {"success": not failed}, failed=failed))

    def test_type_named_as_the_bar(self):
        self._add("type", "address bar input field", "wikipedia.org")
        self.assertTrue(self.svc._address_bar_text_unsent())

    def test_type_after_a_bar_hotkey(self):
        for keys in (["ctrl", "l"], ["alt", "d"], ["F6"]):
            with self.subTest(keys=keys):
                self.svc._action_history = []
                self._add("hotkey", keys=keys)
                self._add("type", "", "wikipedia.org")
                self.assertTrue(self.svc._address_bar_text_unsent())

    def test_a_typed_line_break_is_the_enter(self):
        # A recipe's type can end in a line break, which type_text presses as
        # Return; the model's own text loses it in _parse_decision.
        self._add("type", "address bar", "wikipedia.org\n")
        self.assertFalse(self.svc._address_bar_text_unsent())

    def test_a_focus_hotkey_after_the_type_sends_nothing(self):
        self._add("type", "address bar", "wikipedia.org")
        self._add("hotkey", keys=["ctrl", "l"])
        self.assertTrue(self.svc._address_bar_text_unsent())

    def test_enter_after_the_type(self):
        self._add("type", "address bar", "wikipedia.org")
        self._add("hotkey", keys=["Return"])
        self.assertFalse(self.svc._address_bar_text_unsent())

    def test_waits_and_refused_dones_do_not_hide_the_type(self):
        self._add("type", "address bar", "wikipedia.org")
        self._add("wait")
        self._add("done", failed=True, result={"success": False, "reason": "done_before_enter"})
        self.assertTrue(self.svc._address_bar_text_unsent())

    def test_a_page_field_is_not_the_bar(self):
        for target in ("email address field", "website URL field", "search box"):
            with self.subTest(target=target):
                self.svc._action_history = []
                self._add("click", "Sign up button")
                self._add("type", target, "someone@example.com")
                self.assertFalse(self.svc._address_bar_text_unsent())

    def test_a_refused_or_failed_type_is_not_text_in_the_bar(self):
        self._add("type", "address bar", "wikipedia.org", failed=True)
        self.assertFalse(self.svc._address_bar_text_unsent())
        self.svc._action_history = []
        self._add("type", "address bar", "wikipedia.org", result={"success": False, "refused": True})
        self.assertFalse(self.svc._address_bar_text_unsent())


if __name__ == "__main__":
    unittest.main()
