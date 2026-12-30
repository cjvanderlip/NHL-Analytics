"""Data contracts for latest/box, run on every data PR and daily (.github/workflows/data_checks.yml).

Exit code 1 when a contract fails, so a broken update is visible before it reaches main. Each check maps to
a failure found in the Dec 2026 audit:

  box_unique        duplicate game ids in <season>_box.csv
  box_one_game_day  a team twice on one Eastern date (mis-mapped team / duplicated game)
  box_scores        missing scores or a tie in a completed game
  player_coverage   box games with no player rows (goalie / shot features silently missing)
  box_fresh         games that started 36+ h ago, have stored odds, and still no box score (stalled pull)
  box_age           in season (Oct 10 - Jun 10), the newest box game is 10+ days old
  odds_unique       more than one row per (game, market, partner)
  odds_in_game      share of moneylines stamped after puck drop (in-game prices overwrote pre-game ones)
  odds_total_line   pre-game full-game totals with a line outside 4.5-8 (period / alternate markets)  [warn]

Usage (repo root):  python src/data/apinhle/check_data.py [--box latest/box] [--season 2026]
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

MAX_IN_GAME_SHARE = 0.05
STALE_HOURS = 36
MAX_BOX_AGE_DAYS = 10  # in season, longer than any regular break (All-Star, holidays)
MAX_UNBOXED = 2  # postponed games keep their odds but have no box score on the original date


def season_now(now: datetime) -> int:
    return now.year if now.month >= 8 else now.year - 1


def check(box_dir: Path, season: int, now: datetime) -> list:
    """[(level, code, message)] for one season's files."""
    out = []
    bf = box_dir / f"{season}_box.csv"
    if not bf.exists():
        return [("fail", "box_missing", f"{bf.name} not found")]
    b = pd.read_csv(bf)
    dup = b["gameid"].duplicated()
    if dup.any():
        out.append(("fail", "box_unique", f"{int(dup.sum())} duplicate game ids, e.g. {b.loc[dup, 'gameid'].iloc[0]}"))
    b["_day"] = pd.to_datetime(b["time_start"], utc=True).dt.tz_convert("America/New_York").dt.date
    teams = pd.concat([b[["_day", "tricode_for"]].rename(columns={"tricode_for": "t"}),
                       b[["_day", "tricode_against"]].rename(columns={"tricode_against": "t"})])
    twice = teams.duplicated()
    if twice.any():
        r = teams[twice].iloc[0]
        out.append(("fail", "box_one_game_day", f"{int(twice.sum())} team-days with two games, e.g. {r.t} on {r._day}"))
    sc = b[["metric_score_for", "metric_score_against"]]
    bad = sc.isna().any(axis=1) | (sc["metric_score_for"] == sc["metric_score_against"])
    if bad.any():
        out.append(("fail", "box_scores", f"{int(bad.sum())} games with a missing or tied score, "
                                           f"e.g. {b.loc[bad, 'gameid'].iloc[0]}"))

    newest = pd.to_datetime(b["time_start"], utc=True).max()
    in_season = (now.month, now.day) >= (10, 10) or (now.month, now.day) <= (6, 10)
    if season == season_now(now) and in_season and pd.notna(newest):
        age = (pd.Timestamp(now) - newest).total_seconds() / 86400
        if age > MAX_BOX_AGE_DAYS:
            out.append(("fail", "box_age", f"newest box game is {age:.0f} days old ({newest:%Y-%m-%d}): the box "
                                           "pull or the data PR has stalled"))

    pf = box_dir / f"{season}_box_player.csv"
    if pf.exists():
        pg = set(pd.read_csv(pf, usecols=["gameid"])["gameid"])
        miss = sorted(set(b["gameid"]) - pg)
        if miss:
            out.append(("fail", "player_coverage", f"{len(miss)} box games without player rows, e.g. {miss[0]}"))
    else:
        out.append(("fail", "player_coverage", f"{pf.name} not found"))

    odds = [f for f in sorted(box_dir.glob(f"{season}_odds_*.csv")) if "prop" not in f.name]
    seen = set(b["gameid"])
    for f in odds:
        o = pd.read_csv(f, low_memory=False)
        o = o[pd.to_numeric(o["gameid"], errors="coerce") // 1_000_000 == season]  # files can hold other seasons
        key = ["gameid", "odds_description", "bettingPartner"]
        d = o.duplicated(key)
        if d.any():
            out.append(("fail", "odds_unique", f"{f.name}: {int(d.sum())} duplicate (game, market, partner) rows"))
        start = pd.to_datetime(o["startTimeUTC"], utc=True, errors="coerce")
        upd = pd.to_datetime(o["lastUpdatedUTC"], utc=True, errors="coerce")
        ml = (o["odds_description"] == "MONEY_LINE_2_WAY") & (o["gameid"] // 10000 % 100).isin([2, 3])
        if ml.any():
            share = float((upd[ml] > start[ml]).mean())
            if share > MAX_IN_GAME_SHARE:
                out.append(("fail", "odds_in_game", f"{f.name}: {share:.1%} of moneylines are in-game prices "
                                                    f"(limit {MAX_IN_GAME_SHARE:.0%}); run restore_pregame_odds.py"))
        if "line" in o:
            ou = (o["odds_description"] == "OVER_UNDER") & (upd <= start)
            line = pd.to_numeric(o["line"], errors="coerce")
            odd = ou & line.notna() & ~line.between(4.5, 8.0)
            if odd.any():
                out.append(("warn", "odds_total_line", f"{f.name}: {int(odd.sum())} pre-game totals with lines "
                                                       f"outside 4.5-8 (ignored by the model)"))
        if f.name.endswith("_US.csv"):
            reg = (o["gameid"] // 10000 % 100).isin([2, 3])
            gone = o.loc[reg & (start < pd.Timestamp(now) - pd.Timedelta(hours=STALE_HOURS)), "gameid"].unique()
            unboxed = sorted(set(gone) - seen)
            if len(unboxed) > MAX_UNBOXED:
                out.append(("fail", "box_fresh", f"{len(unboxed)} games started {STALE_HOURS}+ h ago with no box "
                                                 f"score (e.g. {unboxed[-1]}); newest box game "
                                                 f"{b['time_start'].max()}"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", default="latest/box")
    ap.add_argument("--season", type=int, default=None)
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    season = a.season or season_now(now)
    res = check(Path(a.box), season, now)
    for level, code, msg in res:
        print(f"{'::error::' if level == 'fail' else '::warning::'}{code}: {msg}")
    fails = [r for r in res if r[0] == "fail"]
    print(f"{season}: {len(fails)} failed, {len(res) - len(fails)} warning(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
