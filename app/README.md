# Dashboard

The Streamlit dashboard. To run it, follow the [quick start](../README.md#quick-start).

| Path | Contents |
| :--- | :--- |
| `app.py` | Entry point and navigation |
| `views/` | One file per page |
| `exe/` | Data loading, charts and the link to the prediction model |
| `i18n.py` | Interface translations |
| `data/`, `assets/` | Static data and images |

Set `RINKLYTICS_DATA_DIR` to a folder built by [`bootstrap_dataset.py`](../deploy/huggingface/bootstrap_dataset.py) to read local data. Without it, the app reads the original author's [public dataset](https://huggingface.co/datasets/jjerlee/nhl-analytics).
