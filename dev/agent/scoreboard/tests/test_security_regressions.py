import importlib.util
import itertools
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from dev.agent.scoreboard import narrator
from dev.zamboni.guardrails import evaluate_hockey_guardrail


ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("game_recaps_view", ROOT / "app/views/game_recaps.py")
game_recaps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(game_recaps)


class SessionState(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


class SecurityRegressions(unittest.TestCase):
    def test_url_parameters_never_start_generation(self):
        date = "2026-10-13"
        season = "2026 - 2027"
        for is_local, parameter, recorded in itertools.product((True, False), ("trigger", "run"), (True, False)):
            with self.subTest(is_local=is_local, parameter=parameter, recorded=recorded), tempfile.TemporaryDirectory() as tmp:
                st = MagicMock()
                st.session_state = SessionState(recap_target_date=date)
                st.query_params = {parameter: "true"}
                st.columns.side_effect = lambda spec, **kwargs: [
                    MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
                ]
                st.selectbox.side_effect = itertools.cycle((season, date))
                st.checkbox.return_value = False
                store = MagicMock()
                store.local_dir = Path(tmp)
                store.get_available_historical_dates.return_value = []
                store.is_slate_recorded.return_value = recorded
                slate = {"slate_headline": "Saved slate"}
                games = [{"narrative_recap": "Saved recap"}]
                store.get_slate_record.return_value = slate
                store.get_games_for_date.return_value = games
                with (
                    patch.object(game_recaps, "st", st),
                    patch.object(game_recaps, "render_editorial_guide_expander"),
                    patch.object(game_recaps, "render_model_scorecard", return_value={}),
                    patch.object(game_recaps, "reconcile_slate_and_games_records", return_value=(slate, games)),
                    patch.object(game_recaps, "get_store", return_value=store),
                    patch.object(game_recaps, "is_local_streamlit", return_value=is_local),
                    patch.object(game_recaps, "get_available_game_dates_with_counts",
                                 return_value=([date], {date: 1}, {season: [date]}, {date: season})),
                    patch.object(game_recaps, "ScoreboardAgent") as agent,
                ):
                    for _ in range(2):
                        game_recaps.render_game_recaps_view()
                agent.assert_not_called()
                store.record_slate.assert_not_called()
                store.record_games.assert_not_called()
                self.assertEqual(st.success.call_count if recorded else st.warning.call_count, 2)

    def test_zerogpu_game_and_slate_reports_do_not_record_model_identifier(self):
        secret_model = "private/model-name"
        engine = narrator.NarratorEngine.__new__(narrator.NarratorEngine)
        engine.model_mode = "auto"
        engine.zerogpu_model_id = secret_model
        engine._can_use_zerogpu = MagicMock(return_value=True)
        engine._generate_game_narrative_with_zerogpu = MagicMock(return_value="recap")
        engine._generate_slate_narrative_with_zerogpu = MagicMock(return_value="summary")
        game = SimpleNamespace(
            headline="Final", period_type="REG", game_date="2026-10-13", venue="Arena",
            away_team=SimpleNamespace(team_abbrev="AAA", score=1),
            home_team=SimpleNamespace(team_abbrev="BBB", score=2),
            three_stars=[], winning_goalie_profile=None, losing_goalie_profile=None,
        )
        slate = SimpleNamespace(
            date=game.game_date, total_games=1, total_goals=3, avg_goals_per_game=3.0,
            ot_so_games=0, home_wins=1, away_wins=0, slate_three_stars=[], games=[game],
        )
        with (
            patch.object(narrator, "is_local_streamlit", return_value=False),
            patch.object(narrator, "extract_headline_and_narrative", return_value=("Final", "recap")),
            patch.object(narrator, "verify_game_narrative_facts", return_value=(True, [])),
            patch.object(narrator, "verify_slate_narrative_facts", return_value=(True, [])),
            patch.object(narrator, "build_zamboni_slate_headline", return_value="1 game"),
        ):
            game.recap_narrative, game.generator_model = engine.build_game_narrative(game)
            slate.executive_summary, slate.generator_model = engine.build_slate_narrative(slate)
        engine._generate_game_narrative_with_zerogpu.assert_called_once_with(game, secret_model)
        engine._generate_slate_narrative_with_zerogpu.assert_called_once_with(slate, secret_model)
        for report in (engine.generate_single_game_markdown(game), engine.generate_slate_markdown(slate)):
            self.assertNotIn(secret_model, report)
            self.assertIn("ZeroGPU", report)

    def test_zerogpu_batch_and_retry_do_not_record_model_identifier(self):
        secret_model = "private/model-name"
        engine = narrator.NarratorEngine.__new__(narrator.NarratorEngine)
        engine.zerogpu_model_id = secret_model
        engine._can_use_zerogpu = MagicMock(return_value=True)
        engine.build_game_llm_system_prompt = MagicMock(return_value="system")
        engine.build_game_llm_user_prompt = MagicMock(return_value="user")
        engine._verify_game_narrative_facts = MagicMock(return_value=True)
        engine.generate_single_game_markdown = MagicMock(return_value="report")
        games = [SimpleNamespace(headline="Final", period_type="REG") for _ in range(2)]
        with (
            patch.object(narrator, "_pre_download_zerogpu_model", return_value="weights"),
            patch.object(narrator, "_call_zerogpu_with_auth",
                         side_effect=[["one", "two"], ["retry"]]) as infer,
            patch.object(narrator, "clean_llm_narrative", side_effect=lambda text: text),
            patch.object(narrator, "extract_headline_and_narrative", return_value=("Final", "recap")),
            patch.object(narrator, "verify_game_narrative_facts",
                         side_effect=[(True, []), (False, ["retry"])]),
        ):
            self.assertTrue(engine.populate_games_narratives_zerogpu_batch(games))
        self.assertEqual(infer.call_count, 2)
        for game in games:
            self.assertEqual(game.generator_model, narrator.ZEROGPU_MODEL_STAMP)
            self.assertNotIn(secret_model, game.generator_model)

    def test_repeated_how_prefix_is_handled_and_methodology_still_matches(self):
        self.assertFalse(evaluate_hockey_guardrail("how is " * 10000).allowed)
        self.assertTrue(evaluate_hockey_guardrail("how is this calculated").allowed)


if __name__ == "__main__":
    unittest.main()
