---
macrostrat.schema_management: patch
---

- Retry a GRANT or REVOKE that the applying role could run but not apply as the connector, instead of letting it silently change nothing.
