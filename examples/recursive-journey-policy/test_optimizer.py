import unittest
from optimizer import demo, evaluate, optimize, fixture, STAGES


class JourneyOptimizationTests(unittest.TestCase):
    def test_repeatable_improvement(self):
        report = demo()
        self.assertEqual(report, demo())
        self.assertTrue(report["recommended"])
        self.assertTrue(report["approval_required"])
        self.assertGreater(report["holdout"]["candidate"]["objective"],
                           report["holdout"]["baseline"]["objective"])

    def test_consent_and_frequency(self):
        rows = [{"stage": "welcome", "consent": False},
                {"stage": "welcome", "consent": True, "eligible": ["email"],
                 "remaining_contacts": 0}]
        result = evaluate(dict.fromkeys(STAGES, "email"), rows)
        self.assertEqual(result["contacts"], 0)
        self.assertEqual(result["objective"], 0)

    def test_budget_and_baseline(self):
        baseline = dict.fromkeys(STAGES, "email")
        report = optimize(baseline, fixture(1), fixture(2), iterations=20, budget=2)
        self.assertEqual(len(report["history"]), 2)
        self.assertEqual(baseline, dict.fromkeys(STAGES, "email"))

    def test_invalid_policy(self):
        with self.assertRaises(ValueError):
            evaluate(dict.fromkeys(STAGES, "invalid"), fixture(1))


if __name__ == "__main__":
    unittest.main()
