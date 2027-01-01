"""
Daily NHL Predictions Runner - Scheduled for 6 AM daily
Pulls the latest collected data, then writes predictions for today's games.
Exits 1 if predictions fail, so Task Scheduler shows the failure.
"""

import sys
import os
import subprocess
from datetime import datetime, timedelta
import requests
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Add project to path
sys.path.insert(0, os.path.join(ROOT, 'packages/nhl_model/nhl_model'))

def fetch_nhle_schedule(target_date):
    """Fetch schedule from NHLE API for target date."""
    try:
        url = f'https://api-web.nhle.com/v1/schedule/{target_date}'
        resp = requests.get(url, timeout=10)
        
        if resp.status_code != 200:
            return None
        
        data = resp.json()
        games_list = []
        
        if 'gameWeek' in data:
            for day in data['gameWeek']:
                if day['date'] == target_date:
                    for game in day.get('games', []):
                        away_team = game['awayTeam']['commonName']['default']
                        home_team = game['homeTeam']['commonName']['default']
                        start_time = game.get('startTimeUTC', '').split('T')[1][:5]
                        status = game.get('gameState', 'UNKNOWN')
                        away_score = game['awayTeam'].get('score')
                        home_score = game['homeTeam'].get('score')
                        
                        games_list.append({
                            'id': game['id'],
                            'game_date': day['date'],
                            'start_time_utc': start_time,
                            'away_team': away_team,
                            'home_team': home_team,
                            'status': status,
                            'away_score': away_score,
                            'home_score': home_score,
                        })
        
        return pd.DataFrame(games_list) if games_list else None
        
    except Exception as e:
        print(f"Error fetching schedule: {e}")
        return None


def pull_latest():
    """Fast-forward main so the run uses the newest collected data. Returns a line for the log."""
    def git(*args):
        return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=600, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    try:
        branch = git('rev-parse', '--abbrev-ref', 'HEAD').stdout.strip()
        if branch != 'main':
            return f"⚠️ On branch '{branch}', not main: skipped git pull, using existing data"
        r = git('pull', '--ff-only', 'origin', 'main')
        if r.returncode != 0:
            return f"⚠️ git pull failed, using existing data: {r.stderr.strip()[-500:]}"
        return f"Data up to date at {git('rev-parse', '--short', 'HEAD').stdout.strip()}"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"⚠️ git pull failed, using existing data: {e}"


def main():
    """Run daily predictions. Returns the process exit code."""
    failed = False
    log_file = os.path.join(ROOT, 'logs', f'predictions_{datetime.now().strftime("%Y-%m-%d")}.log')
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    
    with open(log_file, 'w', encoding='utf-8') as log:
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log.write(f"[{timestamp}] Daily NHL Predictions Started\n")
        log.write(f"[{timestamp}] {pull_latest()}\n")
        
        try:
            # Get today's and tomorrow's dates
            today = datetime.now().strftime('%Y-%m-%d')
            tomorrow = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
            
            log.write(f"[{timestamp}] Checking for games on {today}\n")
            
            # Fetch today's games
            today_games = fetch_nhle_schedule(today)
            
            if today_games is not None and len(today_games) > 0:
                log.write(f"[{timestamp}] Found {len(today_games)} games for today\n")
                
                # Count completed games (with scores)
                completed = today_games[today_games['home_score'].notna() & today_games['away_score'].notna()]
                log.write(f"[{timestamp}] Completed games: {len(completed)}\n")
                
                if len(completed) > 0:
                    log.write(f"[{timestamp}] Game scores available - predictions can be generated\n")
            else:
                log.write(f"[{timestamp}] No games found for today\n")
            
            # Fetch tomorrow's schedule for reference
            tomorrow_games = fetch_nhle_schedule(tomorrow)
            if tomorrow_games is not None and len(tomorrow_games) > 0:
                log.write(f"[{timestamp}] Tomorrow has {len(tomorrow_games)} games scheduled\n")
            
            # Actually generate predictions (previously this job only counted games)
            sys.path.insert(0, os.path.join(ROOT, 'packages/nhl_model/nhl_model/scripts'))
            import predict_tomorrow
            out = os.path.join(ROOT, 'outputs', f'predictions_{today}.csv')
            try:
                predict_tomorrow.main(["--date", today, "--out", out])
                log.write(f"[{timestamp}] Predictions written to {out}\n")
            except SystemExit as e:
                log.write(f"[{timestamp}] predict_tomorrow exited with code {e.code}\n")
                failed = e.code not in (None, 0)

            if failed:
                log.write(f"[{timestamp}] ❌ Predictions failed\n")
            else:
                log.write(f"[{timestamp}] ✅ Daily predictions completed successfully\n")
            
        except Exception as e:
            failed = True
            log.write(f"[{timestamp}] ❌ Error: {e}\n")
            import traceback
            log.write(traceback.format_exc())
    
    print(f"Log written to {log_file}")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
