"""Put back pre-game prices that in-game snapshots overwrote, using the odds files' own git history.

Before the pre-game rule in merge_odds (oddspapi.py / data_pull_box_odds.py), every run kept the NEWEST
snapshot per (game, market, partner), so runs during games replaced the pre-game line with in-game prices
(e.g. 2026020009: DraftKings -180 at 22:30 UTC, replaced by -105 and then -154 after puck drop; 256 of 581
2026-27 moneylines on main were in-game in Dec 2026). The pre-game rows still exist in earlier commits.

For each latest/box/<season>_odds_<key>.csv this scans every version of the file reachable from the given
refs and, for each (gameid, odds_description, bettingPartner) whose CURRENT row is in-game (stamped after
its start time), takes the latest pre-game row ever stored. It is deliberately narrow:

  * clean current rows are never touched;
  * only MONEY_LINE_2_WAY, OVER_UNDER and PUCK_LINE (old MONEY_LINE_3_WAY rows can hold the draw price;
    see repair_odds.py), and OVER_UNDER / PUCK_LINE only with their line;
  * of identical snapshots in several versions the newest version's copy is used (newest schema).

Idempotent: running it again changes nothing. The odds workflow runs it before publishing, so a repaired
file can't be overwritten by an older copy on the data branch.

Run from the repo root:
  python src/data/apinhle/restore_pregame_odds.py --dry-run
  python src/data/apinhle/restore_pregame_odds.py --refs HEAD origin/main backup/f1978d45-clean-odds
"""
from __future__ import annotations

import argparse
import glob
import io
import os
import subprocess
import sys

import pandas as pd

KEY = ["gameid", "odds_description", "bettingPartner"]
MARKETS = ("MONEY_LINE_2_WAY", "OVER_UNDER", "PUCK_LINE")
NEEDS_LINE = ("OVER_UNDER", "PUCK_LINE")


def _git(repo, *args, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=repo, input=data, capture_output=True, check=True).stdout


def history_versions(repo: str, rel_path: str, refs) -> list:
    """Every distinct version of rel_path reachable from refs, newest commit first, as DataFrames."""
    refs = [r for r in refs if subprocess.run(["git", "rev-parse", "--verify", "--quiet", r], cwd=repo,
                                              capture_output=True).returncode == 0]
    if not refs:
        return []
    commits = _git(repo, "rev-list", "--date-order", *refs, "--", rel_path).decode().split()
    if not commits:
        return []
    # blob id of the file in each commit, then all blobs in one cat-file --batch call
    spec = "".join(f"{c}:{rel_path}\n" for c in commits).encode()
    out = _git(repo, "cat-file", "--batch-check=%(objectname) %(objecttype)", data=spec).decode().splitlines()
    blobs, seen = [], set()
    for line in out:
        parts = line.split()
        if len(parts) == 2 and parts[1] == "blob" and parts[0] not in seen:
            seen.add(parts[0])
            blobs.append(parts[0])
    raw = _git(repo, "cat-file", "--batch", data="".join(b + "\n" for b in blobs).encode())
    frames, pos = [], 0
    for _ in blobs:
        nl = raw.index(b"\n", pos)
        size = int(raw[pos:nl].split()[2])
        body = raw[nl + 1: nl + 1 + size]
        pos = nl + 1 + size + 1
        try:
            frames.append(pd.read_csv(io.BytesIO(body), low_memory=False))
        except Exception:
            continue
    return frames


def _pregame(df: pd.DataFrame) -> pd.Series:
    return (pd.to_datetime(df["lastUpdatedUTC"], utc=True, errors="coerce")
            <= pd.to_datetime(df["startTimeUTC"], utc=True, errors="coerce"))


def restore(current: pd.DataFrame, versions: list, add_missing: bool = False) -> tuple[pd.DataFrame, dict]:
    """current with in-game rows (and, with add_missing, keys absent from current) of MARKETS replaced by the latest pre-game row in versions."""
    cur = current.copy()
    stats = {"rows": len(cur), "in_game_before": 0, "restored": 0, "added": 0}
    if not {"lastUpdatedUTC", "startTimeUTC"} <= set(cur.columns) or not versions:
        return cur, stats
    cur_pre = _pregame(cur)
    stats["in_game_before"] = int((~cur_pre & cur["odds_description"].isin(MARKETS)).sum())

    hist = []
    for rank, v in enumerate(versions):  # versions[0] = newest commit
        if not {"lastUpdatedUTC", "startTimeUTC", *KEY} <= set(v.columns):
            continue
        v = v[v["odds_description"].isin(MARKETS)].copy()
        v["_rank"] = rank
        hist.append(v)
    if not hist:
        return cur, stats
    h = pd.concat(hist, ignore_index=True)
    h = h[_pregame(h)]
    if "line" in h:
        h = h[~h["odds_description"].isin(NEEDS_LINE) | h["line"].notna()]
    else:
        h = h[~h["odds_description"].isin(NEEDS_LINE)]
    h["_t"] = pd.to_datetime(h["lastUpdatedUTC"], utc=True, errors="coerce")
    # same snapshot in several versions: newest version's copy; then the latest pre-game snapshot per key
    h = (h.sort_values(["_t", "_rank"], ascending=[False, True])
          .drop_duplicates(KEY, keep="first"))

    ok_keys = set(map(tuple, cur.loc[cur_pre | ~cur["odds_description"].isin(MARKETS), KEY].to_numpy()))
    bad = ~cur_pre & cur["odds_description"].isin(MARKETS)
    bad_keys = set(map(tuple, cur.loc[bad, KEY].to_numpy()))
    hk = h.set_index(KEY)
    replace_keys = [k for k in bad_keys if k in hk.index]
    add_keys = [k for k in hk.index.unique() if k not in ok_keys and k not in bad_keys] if add_missing else []
    cols = list(cur.columns)
    if replace_keys:
        rk = set(replace_keys)
        keep = ~pd.Series([tuple(r) in rk for r in cur[KEY].to_numpy()], index=cur.index)
        cur = pd.concat([cur[keep], hk.loc[replace_keys].reset_index().reindex(columns=cols)], ignore_index=True)
    if add_keys:
        cur = pd.concat([cur, hk.loc[add_keys].reset_index().reindex(columns=cols)], ignore_index=True)
    stats["restored"], stats["added"] = len(replace_keys), len(add_keys)
    cur = cur.sort_values(["gameid", "odds_description"], kind="stable").reset_index(drop=True)
    return cur, stats


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", default="latest/box")
    ap.add_argument("--refs", nargs="+", default=["HEAD", "origin/main", "origin/automation/data"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--add-missing", action="store_true",
                    help="also add keys that exist only in history (off by default: only in-game rows are replaced)")
    a = ap.parse_args(argv)
    repo = _git(".", "rev-parse", "--show-toplevel").decode().strip()
    total = 0
    paths = glob.glob(os.path.join(a.box, "*_odds_*.csv")) + glob.glob(os.path.join(a.box, "*_odds.csv"))
    for path in sorted(p for p in paths if "prop_odds" not in os.path.basename(p)):
        rel = os.path.relpath(os.path.abspath(path), repo).replace(os.sep, "/")
        cur = pd.read_csv(path, low_memory=False)
        res, st = restore(cur, history_versions(repo, rel, a.refs), a.add_missing)
        total += st["restored"] + st["added"]
        print(f"{os.path.basename(path)}: {st}")
        if not a.dry_run and (st["restored"] or st["added"]):
            res.to_csv(path, index=False)
    print(f"{'would restore' if a.dry_run else 'restored'} {total} row(s)")


if __name__ == "__main__":
    sys.exit(main())
