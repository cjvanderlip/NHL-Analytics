import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dev.agent.scoreboard.cli import _redact_sensitive_values


class TestSensitiveValueRedaction(unittest.TestCase):
    def test_redact_sensitive_values_from_recap(self):
        narrator = SimpleNamespace(token="hf-secret-value")

        with patch.dict(os.environ, {"SERVICE_API_KEY": "api-secret-value"}):
            recap = _redact_sensitive_values(
                "Generated recap includes hf-secret-value and api-secret-value.",
                narrator,
            )

        self.assertEqual(recap, "Generated recap includes [REDACTED] and [REDACTED].")
