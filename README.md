<h1>
<img src="app/assets/img_main.jpeg" width="80" align="left" alt="Rinklytics logo">
Rinklytics: NHL Analytics
</h1>

NHL data collection, game and player-prop predictions, and an interactive dashboard, with data from the 2013 season onward.

[![Data checks](https://github.com/cjvanderlip/NHL-Analytics/actions/workflows/data_checks.yml/badge.svg?branch=main)](https://github.com/cjvanderlip/NHL-Analytics/actions/workflows/data_checks.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-blue)

> This is a fork of [justinjjlee/NHL-Analytics](https://github.com/justinjjlee/NHL-Analytics), which created the data pipeline, the Rinklytics dashboard and the research in `dev/`. This fork adds the prediction model and runs the whole project locally.

## What it does

- **Collects data.** GitHub Actions pulls box scores, play-by-play, shifts, player stats and betting odds every day during the season.
- **Predicts games.** Moneyline, totals and goal differential for each day's slate, plus skater and goalie props, trained only on earlier games.
- **Checks itself.** Data checks run on every update, and picks pause automatically when the data behind them is stale.
- **Shows the results.** A Streamlit dashboard covers predictions, game recaps, skater and goalie stats, team trends and hit analysis.
- **Answers questions.** Agent Zamboni, an optional chat assistant, runs on a local LLM through Ollama.

## Quick start

You need Git and Python 3.11–3.13. The repository holds more than 1 GB of data, so a shallow clone is much faster:

```bash
git clone --depth 1 https://github.com/cjvanderlip/NHL-Analytics.git
cd NHL-Analytics
```

**Windows:** one script creates the environment, updates the data, predicts today's games and starts the dashboard:

```powershell
.\run_local.ps1
```

Then open <http://localhost:8501>. Options such as `-NoRefresh`, `-NoLLM` and `-Port` are described at the top of [run_local.ps1](run_local.ps1).

**macOS and Linux:**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-local.txt

python deploy/huggingface/bootstrap_dataset.py                       # build the dashboard tables
python packages/nhl_model/nhl_model/scripts/predict_tomorrow.py --date "$(date +%F)" --out "outputs/predictions_$(date +%F).csv"

LOCAL_STREAMLIT=true RINKLYTICS_DATA_DIR="$PWD/deploy/huggingface/staging_data" streamlit run app/app.py
```

To use Docker instead, see [deploy/local](deploy/local/README.md).

## How it fits together

```mermaid
flowchart LR
    A[NHL API and odds feeds] --> B[GitHub Actions collectors]
    B --> C[Data pull request]
    C -->|checks pass| D[latest/ on main]
    D --> E[Prediction model]
    D --> F[Dashboard tables]
    E --> G[Streamlit dashboard]
    F --> G
```

| Path | Contents |
| :--- | :--- |
| [`app/`](app/) | Streamlit dashboard |
| [`packages/nhl_model/`](packages/nhl_model/) | Prediction model, backtests and tests |
| [`src/data/apinhle/`](src/data/apinhle/) | NHL API and odds collectors, data checks |
| [`latest/`](latest/) | Collected data, updated automatically |
| [`scripts/`](scripts/) | Scheduled daily predictions on Windows |
| [`deploy/`](deploy/) | Dashboard table build and Docker setup |
| [`dev/`](dev/) | Research projects and Agent Zamboni |
| [`databricks/`](databricks/) | Databricks jobs and reference material |
| [`doc/`](doc/) | Documentation |

## Model performance

The model is tested walk-forward: each season is predicted using only earlier seasons. **It has not shown an edge over the betting market**, whose prices were slightly more accurate in each season tested. For that reason the dashboard leads with a blend that stays close to the market price.

See [the prediction guide](doc/predictions.md) for methods and full results, and [model_card.json](packages/nhl_model/nhl_model/model_card.json) for the latest backtest.

## Documentation

- [Prediction guide](doc/predictions.md): running the model, features, backtests, props and data sources
- [Data and API reference](doc/README.md): endpoints, schemas and measurements
- [Data collection](latest/box/readme.md): how automated updates reach `main`
- [Agent Zamboni](dev/zamboni/README.md): the chat assistant
- [Contributing](.github/CONTRIBUTING.md) and [security policy](.github/SECURITY.md)

Research articles by the original author are on [Substack](https://rinklytics.substack.com/).

## Tests

```bash
pip install pytest
python -m pytest packages/nhl_model/nhl_model/tests -q
```

## License

[MIT](LICENSE), copyright Justin J. Lee. This project is not affiliated with the NHL. Predictions are for information only and are not betting advice.
