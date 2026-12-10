# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | Yes |

## Reporting a vulnerability

Please report vulnerabilities privately using GitHub's **Report a vulnerability**
button (private security advisories) on the repository's Security tab. Please do
not open a public issue for a security problem, and do not include real tokens,
emails or personal data in a report.

## Security model

Porterly is built for a single user running it on their own machine. It is not a
multi-tenant service.

- Telegram mini app routes accept `initData` on an approved app host. Porterly checks its HMAC,
  allow-listed user, and timestamp. The maximum age is one hour, with up to 60 seconds of future clock skew.
- The PWA uses a passkey-based session cookie on the configured Serve origin. Its login routes are
  available before sign-in. API writes check the exact request origin.
- Tailscale Funnel exposes the mini app page at `/`. Its content security policy hashes the inline script
  and allows the Telegram script, Leaflet, and map tiles. Inline styles support the mini app's dynamic
  layout and Telegram's SDK. The PWA keeps its separate policy.
- The PWA trusts `Tailscale-User-Login` only on loopback requests to `127.0.0.1`
  behind `tailscale serve`. Strip any incoming `Tailscale-User-Login` header if you
  put another reverse proxy in front of Porterly.
- Secrets live in `.env` and `data/`. Keep them readable only by you (files `600`,
  directories `700`).
- Email sends check the confirmed draft fields and revision together. An edit invalidates the approval.
  Telegram's second tap consumes a one-time approval tied to the user and draft card. The assistant
  tool only creates drafts.
- Dev mode (`COMPANION_ENV=dev`) never talks to Telegram and never sends email.

## Known limitation

Anyone who can reach the origin can trigger the global login-failure limiter and
lock everyone out of signing in for 15 minutes.

This is a small personal project, not an audited one. Review it before exposing it
to the internet.
