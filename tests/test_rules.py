import unittest

from rules import classify, beats, generate_moves, parse_cards, remaining_after


class RuleTests(unittest.TestCase):
    def assertType(self, cards, kind, chain=0):
        move = classify(cards)
        self.assertIsNotNone(move, cards)
        self.assertEqual(move.kind, kind, cards)
        self.assertEqual(move.chain, chain, cards)

    def test_basic_types(self):
        self.assertType(["3"], "single")
        self.assertType(["3", "3"], "pair")
        self.assertType(["3"] * 3, "triple")
        self.assertType(["3"] * 3 + ["4"], "triple_single")
        self.assertType(["3"] * 3 + ["4"] * 2, "triple_pair")
        self.assertType(["3"] * 4, "bomb")
        self.assertType(["SJ", "BJ"], "rocket")

    def test_sequences_and_airplanes(self):
        self.assertType(list("34567"), "straight", 5)
        self.assertType(["3"] * 2 + ["4"] * 2 + ["5"] * 2, "pair_straight", 3)
        self.assertType(["3"] * 3 + ["4"] * 3, "airplane", 2)
        self.assertType(["3"] * 3 + ["4"] * 3 + ["5", "6"], "airplane_single", 2)
        self.assertType(["3"] * 3 + ["4"] * 3 + ["5"] * 2 + ["6"] * 2, "airplane_pair", 2)
        self.assertIsNone(classify(list("JQKA2")))

    def test_four_attachments(self):
        self.assertType(["3"] * 4 + ["5", "6"], "four_two_single")
        self.assertType(["3"] * 4 + ["5"] * 2 + ["6"] * 2, "four_two_pair")

    def test_comparison(self):
        self.assertTrue(beats(classify(["4"]), classify(["3"])))
        self.assertFalse(beats(classify(["3", "3"]), classify(["3"])))
        self.assertTrue(beats(classify(["3"] * 4), classify(["2"])))
        self.assertTrue(beats(classify(["SJ", "BJ"]), classify(["2"] * 4)))
        self.assertFalse(beats(classify(list("45678")), classify(list("345678"))))

    def test_generation_follow(self):
        hand = parse_cards("3 4 4 4 5 6 7 8 2 2 2 2 SJ BJ")
        target = classify(["9"])
        moves = generate_moves(hand, target)
        self.assertTrue(any(move.kind == "bomb" for move in moves))
        self.assertTrue(any(move.kind == "rocket" for move in moves))
        self.assertTrue(any(move.kind == "single" and move.main > 9 for move in moves))
        self.assertFalse(any(move.kind == "pair" for move in moves))

    def test_generation_lead_and_remainder(self):
        hand = parse_cards("3 4 5 6 7 8 9 9 9 J Q K A 2 2 SJ")
        moves = generate_moves(hand)
        self.assertTrue(any(move.kind == "straight" for move in moves))
        move = classify(["9"] * 3)
        self.assertEqual(remaining_after(hand, move).count("9"), 0)

    def test_parser(self):
        self.assertEqual(parse_cards("小王 2♠ 2♥ A 10"), ["10", "A", "2", "2", "SJ"])
        self.assertEqual(parse_cards("333444"), ["3", "3", "3", "4", "4", "4"])


if __name__ == "__main__":
    unittest.main()
