import io
import sys
import unittest
from contextlib import redirect_stdout
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from dev.agent.scoreboard.cli import main


class TestSensitiveOutput(unittest.TestCase):
    def test_slate_recap_is_not_printed(self):
        slate = SimpleNamespace(
            date="2026-10-13",
            total_games=1,
            total_goals=5,
            avg_goals_per_game=5.0,
            home_wins=1,
            away_wins=0,
            ot_so_games=0,
            slate_three_stars=[],
            slate_notables=[],
            games=[],
        )
        agent = SimpleNamespace(
            output_dir="reports",
            analyze_slate=Mock(return_value=slate),
            narrator=SimpleNamespace(
                generate_slate_markdown=Mock(return_value="sensitive recap content"),
            ),
        )
        agent_module = ModuleType("dev.agent.scoreboard.agent")
        agent_module.ScoreboardAgent = Mock(return_value=agent)
        output = io.StringIO()

        with (
            patch.dict(sys.modules, {"dev.agent.scoreboard.agent": agent_module}),
            patch.object(sys, "argv", ["cli.py", "--date", "2026-10-13", "--no-save", "--print-recap"]),
            redirect_stdout(output),
        ):
            main()

        self.assertNotIn("sensitive recap content", output.getvalue())
        agent.narrator.generate_slate_markdown.assert_not_called()
        self.assertIn("Recap content is not printed to stdout.", output.getvalue())
