---
macrostrat.schema_management: patch
---

- Planning no longer fails with a `KeyError` on `pg_temp_…` while another session has a temporary table with a constraint.
