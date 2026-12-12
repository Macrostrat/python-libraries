# Changelog

## [3.3.1] - 2026-12-12 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.app_frame-v3.3.0...macrostrat.app_frame-v3.3.1)

- Keep the case of the action in confirmation prompts, which had lowercased paths and names.

## [3.3.0] - 2026-12-02 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.app_frame-v3.2.1...macrostrat.app_frame-v3.3.0)

- Add `Settings.database_url` and `Settings.describe_database`, which accept a URL or a table of connection fields.
- Add `Environments(default_env=…)` and `Environments.settings_for` to read another environment's settings.
- `reauthorize` refetches secrets nested in a table setting.

## [3.2.1] - 2026-11-22 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.app_frame-v3.2.0...macrostrat.app_frame-v3.2.1)

- Restore `--help` on control commands, which hiding the completion options had dropped.

## [3.2.0] - 2026-11-16 [_changes_](https://github.com/Macrostrat/python-libraries/compare/macrostrat.app_frame-v3.1.0...macrostrat.app_frame-v3.2.0)

- Add `macrostrat.app_frame.environments`: a TOML file with a table per environment, layered settings with `<PREFIX>_*` overrides, an active environment (`--env`, per shell, or remembered with a time-to-live), environment classes, and per-scope confirmation before access. `Environments(...).cli()` gives the `env` command. Generalized from Macrostrat's CLI.
- Add `macrostrat.app_frame.secrets`: deferred, redacting secret references (`op://`, `env://`, `file://`, `keychain://`) with a per-secret 1Password account. Environment settings return them, and the `reauthorize` level re-fetches the settings named in `credentials`.
