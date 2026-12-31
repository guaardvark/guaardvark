"""A type refused because no field is focused names ctrl+l when it is aimed
at the browser's address bar (issue #697).

Run of 2026-12-29 in the container: step 1 clicked the Firefox icon, Firefox
opened with the focus in its address bar, and the next three steps
"type address bar" were refused because the last click was on the icon. The
model's point for the bar was on the toolbar buttons, so a click would have
missed; ctrl+l focuses the bar wherever it is."""

import unittest

# Page fields whose names contain "address", "url" or "location".
FORM_FIELDS = ("email address field", "shipping address box", "website URL field",
               "location field", "email address field in the browser")


class TestTypeRefusalAddressBar(unittest.TestCase):
    def setUp(self):
        from backend.services.agent_control_service import AgentControlService
        self.svc = AgentControlService()
        self.svc._action_history = []
        self.svc._dom_snapshot = None

    def _add(self, kind, target="", coords=None, keys=None, result=None):
        from backend.services.agent_control_service import ActionStep, AgentAction
        a = AgentAction(action_type=kind, target_description=target, keys=keys or [])
        a.coordinates = coords
        self.svc._action_history.append(
            ActionStep(action=a, result=result or {"success": True, "click_issued": True}, failed=False))

    def _type(self, target, text="wikipedia.org"):
        from backend.services.agent_control_service import AgentAction
        return self.svc._refusal_for(AgentAction(action_type="type", target_description=target, text=text))

    def _firefox_opened(self):
        self._add("click", "Firefox icon", coords=(40, 300))

    def test_refused_type_into_the_address_bar_names_ctrl_l(self):
        self._firefox_opened()
        why = self._type("address bar")
        self.assertIn("not a text field", why)
        self.assertIn("ctrl+l", why)

    def test_other_wordings_of_the_bar_name_ctrl_l(self):
        for target in ("the URL bar", "Firefox address field", "location bar", "omnibox", "the browser's URL box"):
            with self.subTest(target=target):
                self.svc._action_history = []
                self._firefox_opened()
                self.assertIn("ctrl+l", self._type(target))

    def test_refused_type_with_nothing_clicked_names_ctrl_l_for_the_bar(self):
        why = self._type("address bar")
        self.assertIn("no text field has been clicked", why)
        self.assertIn("ctrl+l", why)

    def test_a_refusal_for_a_page_field_does_not_name_ctrl_l(self):
        self._add("click", "first video thumbnail", coords=(321, 322))
        why = self._type("comment box", text="nice")
        self.assertIn("not a text field", why)
        self.assertNotIn("ctrl+l", why)

    def test_a_form_field_with_address_or_url_in_its_name_is_not_the_bar(self):
        for target in FORM_FIELDS:
            with self.subTest(target=target):
                self.svc._action_history = []
                self._add("click", "Sign up button", coords=(321, 322))
                why = self._type(target, text="someone@example.com")
                self.assertTrue(why)
                self.assertNotIn("ctrl+l", why)

    def test_type_goes_through_after_ctrl_l(self):
        self._firefox_opened()
        self.assertIn("ctrl+l", self._type("address bar"))
        self._add("hotkey", keys=["ctrl", "l"])
        self.assertEqual(self._type("address bar"), "")

    def test_type_after_clicking_the_bar_is_still_sent(self):
        self._add("click", "address bar", coords=(500, 64))
        self.assertEqual(self._type("address bar"), "")


class TestRepeatedAddressBarTypeBecomesCtrlL(unittest.TestCase):
    """The 2026-12-30 container run: the refusal named ctrl+l, the model sent
    the same type twice more and the loop stop ended the task."""

    def setUp(self):
        from backend.services.agent_control_service import AgentControlService
        self.svc = AgentControlService()
        self.svc._action_history = []
        self.svc._dom_snapshot = None

    def _step(self, action, result, failed):
        from backend.services.agent_control_service import ActionStep
        self.svc._action_history.append(ActionStep(action=action, result=result, failed=failed))

    def _action(self, kind, target="", text="", keys=None, coords=None):
        from backend.services.agent_control_service import AgentAction
        a = AgentAction(action_type=kind, target_description=target, text=text, keys=keys or [])
        a.coordinates = coords
        return a

    def _refused(self, action):
        why = self.svc._refusal_for(action)
        self.assertTrue(why)
        self._step(action, {"success": False, "refused": True, "refusal": why}, True)

    def test_the_run_reaches_the_address_bar(self):
        self._step(self._action("click", "Firefox icon", coords=(40, 300)),
                   {"success": True, "click_issued": True}, False)
        first = self._action("type", "address bar text field", text="wikipedia.org")
        self.assertFalse(self.svc._address_bar_repeat_to_focus(first))
        self._refused(first)

        again = self._action("type", "address bar text field", text="wikipedia.org", coords=(100, 75))
        self.assertTrue(self.svc._address_bar_repeat_to_focus(again))
        self.assertEqual((again.action_type, again.keys, again.text, again.coordinates),
                         ("hotkey", ["ctrl", "l"], "", None))
        self.assertEqual(self.svc._refusal_for(again), "")
        self._step(again, {"success": True}, False)

        third = self._action("type", "address bar text field", text="wikipedia.org")
        self.assertFalse(self.svc._address_bar_repeat_to_focus(third))
        self.assertEqual(self.svc._refusal_for(third), "")

    def test_a_repeated_type_into_a_page_field_is_not_rewritten(self):
        self._step(self._action("click", "first video thumbnail", coords=(321, 322)),
                   {"success": True, "click_issued": True}, False)
        self._refused(self._action("type", "comment box", text="nice"))
        again = self._action("type", "comment box", text="nice")
        self.assertFalse(self.svc._address_bar_repeat_to_focus(again))
        self.assertEqual(again.action_type, "type")

    def test_a_repeated_type_into_a_form_field_never_goes_to_the_bar(self):
        for target in FORM_FIELDS:
            with self.subTest(target=target):
                self.svc._action_history = []
                self._step(self._action("click", "Sign up button", coords=(321, 322)),
                           {"success": True, "click_issued": True}, False)
                self._refused(self._action("type", target, text="someone@example.com"))
                again = self._action("type", target, text="someone@example.com")
                self.assertFalse(self.svc._address_bar_repeat_to_focus(again))
                self.assertEqual((again.action_type, again.text), ("type", "someone@example.com"))

    def test_training_and_mouse_only_runs_are_left_alone(self):
        self._refused(self._action("type", "address bar", text="x"))
        self.assertFalse(self.svc._address_bar_repeat_to_focus(
            self._action("type", "address bar", text="x"), training_mode=True))
        self.svc._mouse_only = True
        self.assertFalse(self.svc._address_bar_repeat_to_focus(self._action("type", "address bar", text="x")))


if __name__ == "__main__":
    unittest.main()
