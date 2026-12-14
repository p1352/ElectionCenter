from django.test import SimpleTestCase

from polls.services.data_utils import candidate_key, display_name, parse_float
from polls.services.ml import blend_with_direct_duel, direct_duel_probability


class DataUtilsTests(SimpleTestCase):
    def test_parse_float_supports_french_and_us_decimals(self):
        self.assertEqual(parse_float("42,9"), 42.9)
        self.assertEqual(parse_float("42.9"), 42.9)
        self.assertEqual(parse_float("42 %"), 42.0)
        self.assertIsNone(parse_float(""))

    def test_candidate_normalization_unifies_accents_case_and_hyphens(self):
        self.assertEqual(candidate_key("RAPHAEL GLUCKSMANN"), candidate_key("Raphaël Glucksmann"))
        self.assertEqual(candidate_key("JEAN-LUC MELENCHON"), candidate_key("Jean-Luc Mélenchon"))

    def test_display_name_uses_canonical_french_names(self):
        self.assertEqual(display_name("EDOUARD PHILIPPE"), "Édouard Philippe")
        self.assertEqual(display_name("MARINE LE PEN"), "Marine Le Pen")


class DirectDuelCalibrationTests(SimpleTestCase):
    def test_direct_duel_probability_orientation_and_blend(self):
        references = {
            frozenset((1, 2)): {
                "candidate_a_id": 1,
                "candidate_b_id": 2,
                "probability_a": 0.6,
                "polls_count": 8,
                "last_poll_date": "2026-12-11",
                "weight": 1.0,
            }
        }
        self.assertEqual(direct_duel_probability(references, 1, 2)[:2], (0.6, 1.0))
        self.assertEqual(direct_duel_probability(references, 2, 1)[:2], (0.4, 1.0))
        self.assertEqual(blend_with_direct_duel(references, 1, 2, 0.8)[:2], (0.6, 0.6))
        self.assertEqual(blend_with_direct_duel(references, 1, 3, 0.8)[:2], (0.8, None))
