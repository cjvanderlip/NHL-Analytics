from contextlib import redirect_stdout
import importlib.util
import io
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


def _load_cli():
    cli_path = Path(__file__).parents[1] / "cli.py"
    agent_module = ModuleType("dev.agent.scoreboard.agent")
    agent_module.ScoreboardAgent = object
    with patch.dict(sys.modules, {"dev.agent.scoreboard.agent": agent_module}):
        spec = importlib.util.spec_from_file_location("scoreboard_cli_test", cli_path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
    return cli


def test_redact_credentials_from_recap():
    cli = _load_cli()
    narrator = SimpleNamespace(token="hf-secret")
    with patch.dict(
        "os.environ",
        {"OPENAI_API_KEY": "openai-secret", "GROQ_API_KEY": "groq-secret"},
    ):
        output = cli._redact_credentials(
            "hf-secret openai-secret groq-secret public recap", narrator
        )

    assert output == "[REDACTED] [REDACTED] [REDACTED] public recap"


def test_redact_credentials_ignores_missing_or_empty_values():
    cli = _load_cli()
    narrator = SimpleNamespace(token=None)
    with patch.dict("os.environ", {"OPENAI_API_KEY": "", "GROQ_API_KEY": ""}, clear=False):
        assert cli._redact_credentials("public recap", narrator) == "public recap"


def test_print_recap_redacts_credentials():
    cli = _load_cli()
    game = SimpleNamespace(
        away_team=SimpleNamespace(team_abbrev="AWY", score=1),
        home_team=SimpleNamespace(team_abbrev="HOM", score=2),
        period_type="REG",
        three_stars=[],
        notables=[],
        headline="Game headline",
    )

    class FakeAgent:
        def __init__(self, **kwargs):
            self.narrator = SimpleNamespace(
                token="hf-secret",
                generate_single_game_markdown=lambda _game: "hf-secret game recap",
            )

        def analyze_game(self, game_id, save_report):
            return game

    output = io.StringIO()
    with (
        patch.object(cli, "ScoreboardAgent", FakeAgent),
        patch.object(sys, "argv", ["cli.py", "--game-id", "123", "--print-recap"]),
        redirect_stdout(output),
    ):
        cli.main()

    assert "[REDACTED] game recap" in output.getvalue()
    assert "hf-secret" not in output.getvalue()
