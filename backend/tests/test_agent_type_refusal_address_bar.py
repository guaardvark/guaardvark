"""A type refused because no field is focused names ctrl+l when it is aimed
at the browser's address bar (issue #697).

Run of 2026-12-29 in the container: step 1 clicked the Firefox icon, Firefox
opened with the focus in its address bar, and the next three steps
"type address bar" were refused because the last click was on the icon. The
model's point for the bar was on the toolbar buttons, so a click would have
missed; ctrl+l focuses the bar wherever it is."""

import unittest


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
        for target in ("the URL bar", "Firefox address field", "location bar", "omnibox", "url box"):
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

    def test_type_goes_through_after_ctrl_l(self):
        self._firefox_opened()
        self.assertIn("ctrl+l", self._type("address bar"))
        self._add("hotkey", keys=["ctrl", "l"])
        self.assertEqual(self._type("address bar"), "")

    def test_type_after_clicking_the_bar_is_still_sent(self):
        self._add("click", "address bar", coords=(500, 64))
        self.assertEqual(self._type("address bar"), "")


if __name__ == "__main__":
    unittest.main()
