import unittest
from uuid import uuid4

from session_policy import decide


class SessionDecisionTests(unittest.TestCase):
    def setUp(self):
        self.session = str(uuid4())
        self.current = dict(session=self.session, agent="Codex", model="gpt",
                            previous_agent="Codex", previous_model="gpt", can_resume=True)

    def test_initial_never_resumes_even_if_session_exists(self):
        self.assertEqual(decide("initial", **self.current).mode, "new")

    def test_only_recent_same_configuration_can_resume(self):
        for reason in ("continue", "quota_reset"):
            with self.subTest(reason=reason):
                decision = decide(reason, **self.current, resume_count=1, max_resumes=2)
                self.assertEqual((decision.mode, decision.session), ("resume", self.session))

    def test_answer_rework_retry_and_reassign_rebuild(self):
        for reason in ("answer", "rework", "retry", "reassigned"):
            with self.subTest(reason=reason):
                decision = decide(reason, **self.current)
                self.assertEqual((decision.mode, decision.session), ("rebuild", ""))

    def test_bad_id_capability_switch_and_limit_rebuild(self):
        for update in ({"session": "bad"}, {"can_resume": False}, {"previous_agent": "WorkBuddy"},
                       {"previous_model": "old"}, {"resume_count": 2}, {"resume_count": -1}):
            with self.subTest(update=update):
                self.assertEqual(decide("quota_reset", **(self.current | update)).mode, "rebuild")
        with self.assertRaises(ValueError):
            decide("invalid", **self.current)
