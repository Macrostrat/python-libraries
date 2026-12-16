---
macrostrat.auth_system: minor
---

- `auth_system.session`: native apps can sign in. The callback hands an approved app address (`AuthSettings.app_redirect_uris`, `AUTH_APP_REDIRECT_URIS`) a one-time code, which the app swaps for a session at `/token` (PKCE). Sessions are recorded per device through an application-supplied `AppSessionStore`, last 90 days from their latest use, and end at `/token/revoke`.
- `auth_system.session`: a service reached under several names can list further callback addresses (`AuthSettings.redirect_uris`, `AUTH_REDIRECT_URIS`); a sign-in uses the one for the host it started on.
- `auth_system.session`: declining at the identity provider answers 400 with a message, not a validation error.
