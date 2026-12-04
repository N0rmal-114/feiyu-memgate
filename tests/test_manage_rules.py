"""The shared rules of the management routes (model.py), used by the gateway and by the clients."""
import unittest

from feiyu_memgate import model


class RulesTests(unittest.TestCase):
    def test_the_query_is_trimmed_and_one_to_200_characters(self):
        self.assertEqual(model.clean_manage_query("  tea  "), "tea")
        self.assertEqual(model.clean_manage_query("q" * 200), "q" * 200)
        self.assertEqual(model.clean_manage_query(" " + "q" * 200 + " "), "q" * 200)
        for bad in ("", "   ", "q" * 201, None, 5, ["a"], True):
            self.assertIsNone(model.clean_manage_query(bad), bad)

    def test_offset_and_limit_are_integers_in_range_and_a_bool_is_not_one(self):
        self.assertTrue(all(model.valid_manage_offset(v) for v in (0, 1, 1000000)))
        self.assertFalse(any(model.valid_manage_offset(v) for v in (-1, 1000001, True, False, 1.0, "1", None)))
        self.assertTrue(all(model.valid_manage_limit(v) for v in (1, 20, 50)))
        self.assertFalse(any(model.valid_manage_limit(v) for v in (0, 51, True, 2.0, "5", None)))

    def test_source_and_id_are_non_empty_strings_within_the_limits_of_used(self):
        self.assertTrue(model.valid_manage_source("s" * 128))
        self.assertFalse(any(model.valid_manage_source(v) for v in ("", "s" * 129, 5, None)))
        self.assertTrue(model.valid_manage_id("i" * 512))
        self.assertFalse(any(model.valid_manage_id(v) for v in ("", "i" * 513, 5, None)))

    def test_the_limits_are_the_ones_of_used(self):
        from feiyu_memgate.gateway import validate
        self.assertEqual((model.MANAGE_SOURCE_CHARS, model.MANAGE_ID_CHARS),
                         (validate.MAX_USED_SOURCE_CHARS, validate.MAX_USED_ID_CHARS))


if __name__ == "__main__":
    unittest.main()
