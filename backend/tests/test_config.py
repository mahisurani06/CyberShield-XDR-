import importlib
import os
import unittest
from unittest.mock import patch

import app.core.config as config


class ConfigTests(unittest.TestCase):
    def read_value(self, value):
        environment = {} if value is None else {
            "CORRELATION_WINDOW_MINUTES": value
        }
        with patch.dict(os.environ, environment, clear=value is None):
            return importlib.reload(config).CORRELATION_WINDOW_MINUTES

    def tearDown(self):
        os.environ.pop("CORRELATION_WINDOW_MINUTES", None)
        importlib.reload(config)

    def test_missing_value_defaults_to_fifteen(self):
        self.assertEqual(15, self.read_value(None))

    def test_string_value_is_parsed_as_integer(self):
        self.assertEqual(15, self.read_value("15"))

    def test_positive_custom_value(self):
        self.assertEqual(30, self.read_value("30"))

    def test_zero_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            self.read_value("0")

    def test_negative_value_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            self.read_value("-5")

    def test_non_numeric_value_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            self.read_value("not-a-number")


if __name__ == "__main__":
    unittest.main()
