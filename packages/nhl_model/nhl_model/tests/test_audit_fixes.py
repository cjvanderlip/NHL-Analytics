"""Regression tests for the Dec 2026 production-readiness audit: stale data, postponed games, odds history,
schedule fallback, name collisions, goalie-watch timing, concurrent runs, season labels and the kill switch."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "src" / "data" / "apinhle"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from src import health as H  # noqa: E402
from src import nhl_api  # noqa: E402
from src import picks as P  # noqa: E402
from src import starters as ST  # noqa: E402
from src.data import combine_history  # noqa: E402
from src.market import drop_rescheduled, load_market, wide, _pregame  # noqa: E402

import check_data  # noqa: E402
import restore_pregame_odds as R  # noqa: E402


# ---------------- run health: stale data, missing card, ESPN fallback, kill switch ----------------

def _sched(last_done="2026-12-27T01:00:00Z"):
    return pd.DataFrame({"game_date": ["2026-12-20T00:00:00Z", last_done, "2026-12-30T00:00:00Z"],
                         "home_score": [3, 2, np.nan], "away_score": [1, 4, np.nan]})


def test_stale_box_data_blocks_picks():
    iss = H.check_box_freshness(pd.Timestamp("2026-12-05T03:00Z"), _sched(), pd.Timestamp("2026-12-29"))
    assert [i["code"] for i in iss] == ["box_stale"] and iss[0]["level"] == "block"
    assert H.check_box_freshness(pd.Timestamp("2026-12-27T01:00Z"), _sched(), pd.Timestamp("2026-12-29")) == []
    # a past target date only needs the box data that existed before it
    assert H.check_box_freshness(pd.Timestamp("2026-12-05T03:00Z"), _sched(), pd.Timestamp("2026-12-06")) == []
    assert H.check_box_freshness(None, _sched(), pd.Timestamp("2026-12-29"))[0]["code"] == "box_missing"


def test_box_data_as_of_reads_newest_file(tmp_path):
    pd.DataFrame({"time_start": ["2025-04-01T23:00:00Z"]}).to_csv(tmp_path / "2025_box.csv", index=False)
    pd.DataFrame({"time_start": ["2026-12-04T23:00:00Z", "2026-12-05T03:00:00Z"]}).to_csv(
        tmp_path / "2026_box.csv", index=False)
    assert H.box_data_as_of(tmp_path) == pd.Timestamp("2026-12-05T03:00:00Z")


def test_card_missing_blocks_and_old_card_warns(tmp_path):
    assert H.check_card(tmp_path / "nope.json")[0]["level"] == "block"
    card = tmp_path / "model_card.json"
    card.write_text(json.dumps({"blend_weight_model": 0.1, "generated_utc": "2026-11-29T00:08:12Z"}))
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    iss = H.check_card(card, now=now)
    assert [(i["level"], i["code"]) for i in iss] == [("warn", "card_stale")]
    assert H.check_card(card, now=datetime(2026, 12, 1, tzinfo=timezone.utc)) == []


def test_espn_schedule_fallback_blocks():
    assert H.check_schedule_source(pd.DataFrame({"schedule_source": ["nhle", "nhle"]})) == []
    assert H.check_schedule_source(pd.DataFrame({"schedule_source": ["espn"]}))[0]["code"] == "schedule_fallback"


def test_kill_switch_env_and_file(tmp_path, monkeypatch):
    monkeypatch.delenv(H.KILL_ENV, raising=False)
    assert H.check_kill_switch(tmp_path) == []
    (tmp_path / H.KILL_FILE).write_text("")
    assert H.check_kill_switch(tmp_path)[0]["code"] == "kill_switch"
    (tmp_path / H.KILL_FILE).unlink()
    monkeypatch.setenv(H.KILL_ENV, "1")
    assert H.check_kill_switch(tmp_path)[0]["code"] == "kill_switch"


def _priced_slate(**extra):
    row = {"game_pk": 1, "home_team": "AAA", "away_team": "BBB", "pred_home_win_prob": 0.75,
           "market_home": 0.70, "dk_home": 150, "dk_away": -170,  # mispriced on purpose: home side has EV
           "goalie_source_home": "Confirmed", "goalie_source_away": "Confirmed"}
    row.update(extra)
    return pd.DataFrame([row])


def test_blocked_run_produces_no_picks():
    assert P.candidates(_priced_slate(), 0.1, 0.0)["qualifies"].any()
    c = P.candidates(_priced_slate(picks_blocked=True), 0.1, 0.0)
    assert not c["qualifies"].any()
    assert c["status"].str.startswith("picks paused").all()


# ---------------- postponed games, stale and junk odds ----------------

def test_postponed_game_odds_are_dropped(tmp_path):
    # LAK-CGY 2024020653: priced for 2025-01-08, played 2025-04-18
    o = pd.DataFrame({"game_pk": [2024020653, 2024020654], "startTimeUTC": ["2025-01-09T04:00:00Z"] * 2})
    starts = pd.Series(pd.to_datetime(["2025-04-19T02:00:00Z", "2025-01-09T04:00:00Z"], utc=True),
                       index=[2024020653, 2024020654])
    assert drop_rescheduled(o, starts)["game_pk"].tolist() == [2024020654]
    # not in box yet (future game): kept
    assert len(drop_rescheduled(o, starts.iloc[:0])) == 2


def test_prices_older_than_a_day_are_not_closing_lines():
    o = pd.DataFrame({"lastUpdatedUTC": ["2026-08-22T12:00:00Z", "2026-10-01T20:00:00Z", "2026-10-02T00:00:00Z"],
                      "startTimeUTC": ["2026-10-01T23:00:00Z"] * 3})
    assert _pregame(o)["lastUpdatedUTC"].tolist() == ["2026-10-01T20:00:00Z"]
    assert len(_pregame(o, max_lead_hours=None)) == 2  # live fetches: tomorrow's games are 24+ h out


def test_period_totals_lines_are_ignored():
    rows = [{"game_pk": 1, "odds_description": "MONEY_LINE_2_WAY", "home_odds_value": -120, "away_odds_value": 100,
             "line": np.nan},
            {"game_pk": 1, "odds_description": "OVER_UNDER", "home_odds_value": -110, "away_odds_value": -110,
             "line": 0.5}]
    w = wide(pd.DataFrame(rows))
    assert w["ou_line"].isna().all()
    rows[1]["line"] = 6.5
    assert wide(pd.DataFrame(rows))["ou_line"].iloc[0] == 6.5


def test_load_market_uses_box_start_to_drop_rescheduled_rows(tmp_path):
    pd.DataFrame({"gameid": [2024020653], "time_start": ["2025-04-19T02:00:00Z"]}).to_csv(
        tmp_path / "2024_box.csv", index=False)
    pd.DataFrame({"gameId": [2024020653, 2024020653], "odds_description": ["MONEY_LINE_2_WAY"] * 2,
                  "home_odds_value": [-150, -150], "away_odds_value": [130, 130],
                  "startTimeUTC": ["2025-01-09T04:00:00Z"] * 2,
                  "lastUpdatedUTC": ["2025-01-08T20:00:00Z"] * 2}).to_csv(tmp_path / "2024_odds.csv", index=False)
    assert load_market(tmp_path, "US").empty


def test_postponed_games_are_left_out_of_the_schedule(monkeypatch):
    week = {"gameWeek": [{"date": "2025-01-08", "games": [
        {"id": 2024020653, "gameType": 2, "gameState": "FUT", "gameScheduleState": "PPD",
         "startTimeUTC": "2025-01-09T04:00:00Z", "awayTeam": {"abbrev": "LAK"}, "homeTeam": {"abbrev": "CGY"}},
        {"id": 2024020654, "gameType": 2, "gameState": "FUT", "gameScheduleState": "OK",
         "startTimeUTC": "2025-01-09T03:00:00Z", "awayTeam": {"abbrev": "SEA"}, "homeTeam": {"abbrev": "VAN"}}]}]}

    class Resp:
        status_code = 200

        def json(self):
            return week

        def raise_for_status(self):
            pass

    class S:
        headers = {}

        def get(self, url, **kw):
            return Resp()

    monkeypatch.setattr(nhl_api, "get_session", lambda *a, **k: S())
    out = nhl_api.fetch_schedule_nhle("2025-01-08", "2025-01-08")
    assert [g["gamePk"] for d in out["dates"] for g in d["games"]] == [2024020654]


# ---------------- season labels ----------------

def test_bubble_playoff_games_keep_their_season():
    box = pd.DataFrame({"game_pk": [2019030111], "season": [2019], "game_date": pd.to_datetime(["2020-08-12T00:00Z"]),
                        "home_team": ["BOS"], "away_team": ["CAR"], "home_score": [4], "away_score": [3]})
    api = pd.DataFrame({"game_pk": [2026020500, 401000123], "game_date": ["2026-12-01T00:00Z", "2026-12-01T00:00Z"],
                        "home_team": ["BOS", "NYR"], "away_team": ["TOR", "NJD"],
                        "home_score": [1, 2], "away_score": [2, 1]})
    s = combine_history(box, api).set_index("game_pk")["season"]
    assert s.loc[2019030111] == 2019  # the calendar rule says 2020
    assert s.loc[2026020500] == 2026 and s.loc[401000123] == 2026  # non-NHL (ESPN) id: calendar rule


# ---------------- goalie name collisions ----------------

def test_ambiguous_goalie_names_are_not_matched_by_name():
    players = pd.DataFrame({"position": ["G"] * 3, "gameid": [2025020001, 2026020001, 2026020002],
                            "playerId": [8476899, 8483575, 8478009],
                            "name.default": ["M. Murray", "M. Murray", "I. Shesterkin"]})
    d = ST.goalie_directory(players)
    assert ("m", "murray") not in d
    assert d[("i", "shesterkin")] == 8478009
    # a namesake who stopped playing long ago doesn't block the key
    old = players.assign(gameid=[2015020001, 2026020001, 2026020002])
    assert ST.goalie_directory(old)[("m", "murray")] == 8483575


# ---------------- goalie watch timing ----------------

def test_goalie_watch_checks_more_often_near_puck_drop():
    from goalie_watch import next_check_time
    now = pd.Timestamp("2026-12-29T22:00:00Z")
    starts = pd.Series(pd.to_datetime(["2026-12-30T00:00:00Z", "2026-12-30T03:00:00Z"], utc=True))
    assert next_check_time(now, starts, 30) == now + pd.Timedelta(minutes=30)
    near = pd.Timestamp("2026-12-29T23:20:00Z")  # 40 min before the first game
    assert next_check_time(near, starts, 30) == near + pd.Timedelta(minutes=10)
    late = pd.Timestamp("2026-12-29T23:45:00Z")  # one check ~10 min before puck drop
    assert next_check_time(late, starts, 30) == pd.Timestamp("2026-12-29T23:50:00Z")
    last = pd.Timestamp("2026-12-30T02:50:00Z")
    assert next_check_time(last, starts, 30) == pd.Timestamp("2026-12-30T02:58:00Z")


# ---------------- concurrent runs ----------------

def test_run_lock_is_exclusive_and_atomic_write_replaces(tmp_path):
    import predict_tomorrow as PT
    with PT.RunLock(tmp_path, wait=0.5):
        with pytest.raises(RuntimeError):
            with PT.RunLock(tmp_path, wait=0.5):
                pass
    with PT.RunLock(tmp_path, wait=0.5):  # released
        pass
    p = tmp_path / "x.csv"
    PT.write_atomic(pd.DataFrame({"a": [1]}), p)
    PT.write_atomic(pd.DataFrame({"a": [2]}), p)
    assert pd.read_csv(p)["a"].tolist() == [2]
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


# ---------------- odds history restore ----------------

def _odds(rows):
    cols = ["gameid", "odds_description", "bettingPartner", "home_odds_value", "away_odds_value", "startTimeUTC",
            "lastUpdatedUTC", "line", "source"]
    return pd.DataFrame(rows, columns=cols)


def test_restore_puts_back_the_overwritten_pregame_line():
    start = "2026-10-01T23:00:00Z"
    pre = [2026020009, "MONEY_LINE_2_WAY", "DraftKings", -180, 150, start, "2026-10-01T22:30:00Z", np.nan, "nhl"]
    early = [2026020009, "MONEY_LINE_2_WAY", "DraftKings", -170, 145, start, "2026-10-01T16:00:00Z", np.nan, "nhl"]
    live = [2026020009, "MONEY_LINE_2_WAY", "DraftKings", -154, 130, start, "2026-10-02T02:06:00Z", np.nan, "nhl"]
    clean = [2026020010, "MONEY_LINE_2_WAY", "DraftKings", 110, -130, start, "2026-10-01T22:00:00Z", np.nan, "nhl"]
    three = [2026020009, "MONEY_LINE_3_WAY", "DraftKings", 300, 300, start, "2026-10-01T22:30:00Z", np.nan, "nhl"]
    current = _odds([live, clean])
    versions = [_odds([live, clean]), _odds([pre, clean, three]), _odds([early])]  # newest first
    out, st = R.restore(current, versions)
    got = out.set_index(["gameid", "odds_description"])
    assert got.loc[(2026020009, "MONEY_LINE_2_WAY"), "home_odds_value"] == -180
    assert got.loc[(2026020010, "MONEY_LINE_2_WAY"), "home_odds_value"] == 110  # clean rows untouched
    assert (2026020009, "MONEY_LINE_3_WAY") not in got.index  # 3-way never restored
    assert st["restored"] == 1
    again, st2 = R.restore(out, versions)
    assert st2["restored"] == 0 and again.equals(out)


def test_restore_needs_a_line_for_totals():
    start = "2026-10-01T23:00:00Z"
    live = [1, "OVER_UNDER", "DraftKings", 300, -400, start, "2026-10-02T01:00:00Z", 5.5, "nhl"]
    old_no_line = [1, "OVER_UNDER", "DraftKings", -110, -110, start, "2026-10-01T22:00:00Z", np.nan, "nhl"]
    out, st = R.restore(_odds([live]), [_odds([old_no_line])])
    assert st["restored"] == 0 and out["home_odds_value"].tolist() == [300]


# ---------------- data contracts ----------------

def _box_files(d, season=2026, starts=("2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z")):
    ids = [season * 1_000_000 + 20001 + i for i in range(len(starts))]
    pd.DataFrame({"gameid": ids, "time_start": list(starts), "tricode_for": ["AAA", "CCC"][:len(ids)],
                  "tricode_against": ["BBB", "DDD"][:len(ids)], "metric_score_for": [3, 2][:len(ids)],
                  "metric_score_against": [1, 4][:len(ids)]}).to_csv(d / f"{season}_box.csv", index=False)
    pd.DataFrame({"gameid": ids}).to_csv(d / f"{season}_box_player.csv", index=False)
    return ids


def test_data_contracts_pass_on_clean_data_and_catch_failures(tmp_path):
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    ids = _box_files(tmp_path)
    ml = lambda gid, upd: [gid, "MONEY_LINE_2_WAY", "DraftKings", -120, 100, "2026-12-01T00:00:00Z", upd, np.nan, "nhl"]
    _odds([ml(ids[0], "2026-11-30T23:00:00Z")]).to_csv(tmp_path / "2026_odds_US.csv", index=False)
    assert [r for r in check_data.check(tmp_path, 2026, now) if r[0] == "fail"] == []

    # in-game prices
    _odds([ml(ids[0], "2026-12-01T02:00:00Z")]).to_csv(tmp_path / "2026_odds_US.csv", index=False)
    assert "odds_in_game" in {r[1] for r in check_data.check(tmp_path, 2026, now)}
    # stalled box pull: a month later, nothing new
    _odds([ml(ids[0], "2026-11-30T23:00:00Z")]).to_csv(tmp_path / "2026_odds_US.csv", index=False)
    late = datetime(2026, 12, 29, tzinfo=timezone.utc)
    assert "box_age" in {r[1] for r in check_data.check(tmp_path, 2026, late)}
    # a team twice on one day
    _box_files(tmp_path, starts=("2026-12-01T00:00:00Z", "2026-12-01T03:00:00Z"))
    b = pd.read_csv(tmp_path / "2026_box.csv")
    b.loc[1, "tricode_for"] = "AAA"
    b.to_csv(tmp_path / "2026_box.csv", index=False)
    assert "box_one_game_day" in {r[1] for r in check_data.check(tmp_path, 2026, now)}


# ---------------- backtest goalie look-ahead ----------------

def test_projected_starters_never_use_the_games_own_starter():
    from src.features import build_features
    from src.game_stats import add_shot_goalie_features
    from .test_model_integrity import synthetic_schedule
    df = build_features(synthetic_schedule(n_days=30))
    teams = sorted(set(df["home_team"]) | set(df["away_team"]))
    starter = {t: 9000 + i for i, t in enumerate(teams)}
    rows = []
    for g in df.itertuples():
        for side, team in (("home", g.home_team), ("away", g.away_team)):
            # the last game of the fixture is started by each team's backup
            pid = starter[team] + (500 if g.game_pk == df["game_pk"].max() else 0)
            rows.append({"gameid": g.game_pk, "playerId": pid, "position": "G", "teamloc": side, "starter": True,
                         "sog": 0, "saves": 25, "shotsAgainst": 27, "name.default": "X Y"})
    pl = pd.DataFrame(rows)
    last = df["game_pk"].max()
    act = add_shot_goalie_features(df, pl).set_index("game_pk")
    proj = add_shot_goalie_features(df, pl, project_all=True).set_index("game_pk")
    home = act.loc[last, "home_team"]
    assert act.loc[last, "goalie_id_home"] == starter[home] + 500  # backtest default: who actually started
    assert proj.loc[last, "goalie_id_home"] == starter[home]       # projected: the usual starter
    assert proj["goalie_known_home"].eq(0).all()
