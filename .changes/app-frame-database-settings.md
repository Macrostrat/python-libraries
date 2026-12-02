---
macrostrat.app_frame: minor
---

- Add `Settings.database_url` and `Settings.describe_database`, which accept a URL or a table of connection fields.
- Add `Environments(default_env=…)` and `Environments.settings_for` to read another environment's settings.
- `reauthorize` refetches secrets nested in a table setting.
