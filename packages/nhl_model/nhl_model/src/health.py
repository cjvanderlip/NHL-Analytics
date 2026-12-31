"""Run-health checks for public predictions: is the data behind a slate fresh and complete enough to show
picks? Each check returns an issue; any "block" issue pauses picks (the page still shows probabilities,
flagged). See the production-readiness audit (Dec 2026) for the failures these guard against:

  * stale box / player data: the local pull failed or the data PR sat unmerged, so goalie and shot
    features were weeks old while the run reported success
  * the schedule came from the ESPN fallback (ESPN event ids: no box stats, no NHL-feed odds join)
  * model_card.json missing (blend weight silently defaulted) or stale
  * the kill switch: env NHL_PICKS_DISABLED=1 or a file outputs/PICKS_DISABLED

Pure functions of their inputs so they can be unit-tested without the network.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BOX_STALE_HOURS = 36.0   # newest box game may lag the newest completed game by at most this
CARD_STALE_DAYS = 14.0   # the backtest card should be regenerated at least this often
KILL_ENV = "NHL_PICKS_DISABLED"
KILL_FILE = "PICKS_DISABLED"


def issue(level: str, code: str, message: str) -> dict:
    return {"level": level, "code": code, "message": message}


def box_data_as_of(box_dir) -> pd.Timestamp | None:
    """Start time of the newest game in latest/box/<season>_box.csv."""
    newest = None
    for f in sorted(Path(box_dir).glob("*_box.csv"), reverse=True)[:2]:
        try:
            t = pd.to_datetime(pd.read_csv(f, usecols=["time_start"])["time_start"], utc=True, errors="coerce").max()
        except (ValueError, OSError):
            continue
        if pd.notna(t) and (newest is None or t > newest):
            newest = t
    return newest


def check_box_freshness(box_as_of, schedule: pd.DataFrame, target_day: pd.Timestamp,
                        max_lag_hours: float = BOX_STALE_HOURS) -> list:
    """Box data must cover every game that finished before the target day, give or take max_lag_hours."""
    if box_as_of is None:
        return [issue("block", "box_missing", "No box-score data found in latest/box.")]
    s = schedule.copy()
    s["game_date"] = pd.to_datetime(s["game_date"], utc=True)
    done = s["home_score"].notna() & s["away_score"].notna()
    cutoff = pd.Timestamp(target_day).tz_localize("America/New_York") if pd.Timestamp(target_day).tzinfo is None \
        else pd.Timestamp(target_day)
    last_done = s.loc[done & (s["game_date"] < cutoff), "game_date"].max()
    if pd.isna(last_done):
        return []
    lag = (last_done - box_as_of).total_seconds() / 3600
    if lag > max_lag_hours:
        return [issue("block", "box_stale",
                      f"Box-score and player data end {box_as_of:%Y-%m-%d}, but games finished through "
                      f"{last_done:%Y-%m-%d}: goalie and shot features are {lag / 24:.0f} days stale. "
                      "Merge the data PR / pull main, then re-run.")]
    return []


def check_schedule_source(schedule: pd.DataFrame) -> list:
    if "schedule_source" in schedule and (schedule["schedule_source"] == "espn").any():
        return [issue("block", "schedule_fallback",
                      "NHL schedule API failed; the ESPN fallback was used (ESPN game ids: no box stats or "
                      "NHL-feed odds for these games).")]
    return []


def check_card(card_path, now: datetime | None = None, max_age_days: float = CARD_STALE_DAYS) -> list:
    now = now or datetime.now(timezone.utc)
    try:
        card = json.loads(Path(card_path).read_text())
        w = float(card["blend_weight_model"])
    except Exception:
        return [issue("block", "card_missing", f"{Path(card_path).name} missing or unreadable: no fitted blend weight.")]
    out = []
    if not 0 <= w <= 1:
        out.append(issue("block", "card_invalid", f"blend_weight_model={w} is outside [0, 1]."))
    gen = pd.to_datetime(card.get("generated_utc"), utc=True, errors="coerce")
    if pd.isna(gen) or (pd.Timestamp(now) - gen).total_seconds() > max_age_days * 86400:
        when = f"generated {gen:%Y-%m-%d}" if pd.notna(gen) else "has no date"
        out.append(issue("warn", "card_stale", f"Model card {when}; its metrics may not match current data. "
                         "Re-run scripts/backtest.py."))
    return out


def check_kill_switch(out_dir) -> list:
    if os.environ.get(KILL_ENV, "").strip() not in ("", "0", "false", "False"):
        return [issue("block", "kill_switch", f"Picks disabled by {KILL_ENV}.")]
    if out_dir and (Path(out_dir) / KILL_FILE).exists():
        return [issue("block", "kill_switch", f"Picks disabled by {Path(out_dir) / KILL_FILE}.")]
    return []


def summarize(issues: list) -> dict:
    """Columns stored on every prediction row."""
    return {"data_warnings": " | ".join(i["message"] for i in issues) or None,
            "picks_blocked": any(i["level"] == "block" for i in issues)}
