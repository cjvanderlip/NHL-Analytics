# Contributing

Bug reports, fixes and improvements are welcome. For larger changes, please open an issue first so we can agree on the approach.

## Making a change

1. Fork the repository and clone your fork. Add `--depth 1` for a faster download.
2. Create a branch from `main`.
3. Make the change, with tests where it affects behavior.
4. Run the tests:

   ```bash
   python -m pytest packages/nhl_model/nhl_model/tests -q
   ```

5. Open a pull request that explains what changed and why.

## Guidelines

- Keep each pull request to one topic.
- Match the style of the code around your change.
- Do not edit files in `latest/` by hand. The collectors own them and update them automatically.
- Never commit API keys or other secrets. Keep them in `.env`, which git ignores.

Changes to the original pipeline, dashboard or research may belong in the [upstream project](https://github.com/justinjjlee/NHL-Analytics).
