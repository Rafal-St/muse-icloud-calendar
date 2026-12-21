# iCloud Calendar for Muse

Connect your iCloud calendars to [Muse](https://muse.ai) over CalDAV — Apple's official protocol for third-party calendar clients — using an app-specific password stored in Muse's secure vault.

## Quick start

Paste this to Muse:

> Install the iCloud Calendar connector from https://github.com/Rafal-St/muse-icloud-calendar — follow the SKILL.md in that repo.

Muse will guide you through setup: generating an app-specific password at [account.apple.com](https://account.apple.com), preparing the credential locally, and pasting it into Muse's secure form. The password never goes through chat.

## How it works

- **Protocol:** CalDAV. Discovery runs against `caldav.icloud.com`; Apple then points to your account's shard host (`pNNN-caldav.icloud.com`), where the calendar data lives.
- **Auth:** HTTP Basic with your Apple ID email and an **app-specific password** (never your main Apple Account password). The complete `Authorization: Basic base64(...)` header value is stored in Muse's secure vault as an injected credential, registered separately for the discovery host and your shard host, because Muse only swaps the secret toward registered hosts.
- **Helper:** a small Python script (`custom-connectors/custom.icloud-calendar/bin/icloud-calendar.py`) that discovers your principal and calendar home set on every run — no hardcoded calendar URLs — and uses credential surrogates, so the secret never lands in a file, argument, or log. Redirects on authenticated requests are refused.

## What you get

- `calendars` — list your calendars, their components (VEVENT/VTODO), and writability
- `events --start ... --end ... [--calendar ...]` — events in a date range
- `create-event --calendar ... --summary ... --start ... --end ... [--description ...]` — create a single event (stored in UTC, refuses to overwrite, read-back verified)

## Limitations

- Does not edit or delete existing events
- Does not expand recurring events into occurrences (returns the stored object with its RRULE)
- Does not manage invitations
- Does not read VTODO reminders

## Security notes

- An app-specific password also grants access to iCloud Mail and Contacts — that is an Apple limitation, not a choice of this connector. The helper only ever talks to Apple's CalDAV hosts.
- Revoke the password any time at account.apple.com → Sign-In and Security → App-Specific Passwords. Changing your main Apple Account password revokes it automatically.
- If Apple moves your account to a different shard host, you will need to paste the same prepared value once more for the new host. The helper tells you exactly which host.
- Requires two-factor authentication on your Apple Account (Apple's requirement for app-specific passwords).

## License

MIT
