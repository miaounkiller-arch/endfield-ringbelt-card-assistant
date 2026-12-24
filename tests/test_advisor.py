import unittest

from advisor import advise
from rules import parse_cards


class AdvisorTests(unittest.TestCase):
    def test_teammate_leading_prefers_pass(self):
        hand = parse_cards("5 5 K K 2")
        result = advise(
            hand,
            landlord="right",
            target_cards=["4", "4"],
            target_seat="left",
            counts={"self": 5, "left": 8, "right": 12},
        )
        self.assertEqual(result["recommended"]["action"], "pass")
        self.assertTrue(any(item.get("kind") == "pair" for item in result["alternatives"]))

    def test_urgent_opponent_uses_cheap_valid_pressure(self):
        hand = parse_cards("5 A A A 2")
        result = advise(
            hand,
            landlord="right",
            target_cards=["K"],
            target_seat="right",
            counts={"self": 5, "left": 12, "right": 1},
        )
        self.assertEqual(result["recommended"]["action"], "play")
        self.assertEqual(result["recommended"]["cards"], ["2"])

    def test_uncertain_state_forces_review_with_conditional_move(self):
        hand = parse_cards("3 4 5")
        result = advise(hand, "unknown", None, "unknown", {}, "play", True, True, ["目标不明"])
        self.assertEqual(result["recommended"]["action"], "review")
        self.assertIsNotNone(result["conditional_recommendation"])
        self.assertIn("目标不明", result["risks"])


if __name__ == "__main__":
    unittest.main()
