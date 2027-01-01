# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.15.16] - 2027-01-01

### Changed
- Updated pyicloud to **2026.12.7**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.7)

## [0.15.15] - 2026-12-30

### Changed
- Updated pyicloud to **2026.12.6**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.6)

## [0.15.14] - 2026-12-29

### Changed
- Updated pyicloud to **2026.12.5**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.5)

## [0.15.13] - 2026-12-19

### Changed
- Updated pyicloud to **2026.12.4**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.4)

## [0.15.12] - 2026-12-16

### Changed
- Updated pyicloud to **2026.12.3**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.3)

## [0.15.11] - 2026-12-15

### Changed
- Updated pyicloud to **2026.12.2**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.2)

## [0.15.10] - 2026-12-14

### Changed
- Updated pyicloud to **2026.12.1**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.1)

## [0.15.9] - 2026-12-13

### Fixed
- Back up personal and shared photo libraries independently. An unfinished
  iCloud index in one library no longer prevents backing up the other.
- Open only the configured shared library in its owner or participant scope,
  without depending on the personal library's index.
- Retry only unavailable photo libraries after the other backup services have
  run. Preserve completed library totals and identify unavailable libraries in
  the backup summary. Incomplete backups remain marked as failed, and existing
  files in unavailable libraries are not deleted or archived.

## [0.15.8] - 2026-12-13

### Fixed
- Folder and photo library discovery reads current iCloud sessions from an
  isolated copy of the cookies. Renewed credentials from running backups are
  picked up without allowing stale web sessions to overwrite them.
  Error 421 is retried once with freshly loaded cookies; discovery never starts
  automatic password logins or interferes with pending 2FA challenges.
- Drive folder discovery failures are reported as errors instead of successful
  empty lists. The query no longer blocks the web server.

## [0.15.7] - 2026-12-11

### Changed
- Updated pyicloud to **2026.12.0**. [Changes in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.0)

## [0.15.6] - 2026-12-06

### Changed
- Successful compatibility checks for new pyicloud versions now trigger an
  automatic patch release: the version pin, changelog, commit and tag are
  created, then the release workflow publishes the Docker images and GitHub
  release after testing them again.
- Failed checks remain visible as update PRs for review. Failed publications
  can be retried during the next version check. Running containers are not
  updated automatically.

## [0.15.5] - 2026-12-06

### Changed
- Updated pyicloud to **2026.11.2**. The login adapter uses the renamed
  authentication hook while retaining explicit push/SMS selection and strict
  validation of accepted codes. Library discovery uses the Photos client's
  new import path.
- The daily pyicloud version check compares directly against the version pin,
  builds a Docker test image and runs the tests inside it. Build and test
  results appear in the update PR; failed checks also fail the workflow.
  The previous version cache has been removed. Stable releases and container
  updates remain separate steps.
- Additional regression tests cover the new pyicloud version's deferred photo
  index check: a library that is not ready is retried and never triggers local
  deletion or archive reconciliation.

## [0.15.4] - 2026-12-06

### Fixed
- Shared iCloud photo libraries are discovered through the CloudKit zone list,
  even when the photo index is not ready. Deleted zones and shared albums are
  not offered as shared libraries.
- The photo backup step supports pyicloud's `shared:SharedSync-…` keys and
  preserves existing library IDs in the configuration. An unavailable
  configured library counts as an error instead of being treated as an empty
  photo list for deletion or archive reconciliation.
- Library discovery failures appear with a retry button instead of the
  misleading message that no shared library exists. The query no longer
  blocks the web server. Index checks before photo backups remain enabled.

## [0.15.3] - 2026-11-17

### Fixed
- Failed or interrupted Drive folder listings are no longer treated as empty
  folders. Local deletion or archive reconciliation is skipped when the file
  list is incomplete, preserving existing backups and Etag caches. The affected
  step is retried through the existing error handling.

## [0.15.2] - 2026-11-17

Prerelease; Docker publication was stopped in favor of 0.15.3.

### Fixed
- **Stalled backups no longer block the schedule for days:** Each account runs
  in a supervised separate process. After six hours by default
  (`BACKUP_TIMEOUT_SECONDS`, minimum 60 seconds), the process is terminated
  and the run is reported as failed; the remaining accounts continue. The
  deadline also covers storage statistics. Progress, logs and cancellation
  work across the process boundary.
- iCloud requests have default connection and read timeouts of 10 and 120
  seconds. Active downloads may take longer as long as data keeps arriving.
- Scheduled backups correctly store start time, end time and duration with
  the UTC timezone. "Start all" also includes Notes and Reminders.

### Documentation
- Archiving on SMB shares: when the archive is inside the backup directory,
  `ARCHIVE_PATH` should use the same container mount so large files can be
  moved instead of copied between separate bind mounts.

## [0.15.1] - 2026-11-03

### Changed
- **pyicloud 2026.10.1:** Updated from 2026.10.0. Authentication, Photos and
  Drive behavior is unchanged. New features include cancelling security-key
  authentication and extended reminder data ("Early Reminders", "Urgent"),
  which is now backed up. Reminder files are therefore rewritten once on the
  first run.

### Fixed
- Internal reminder model fields (server copies of the title and note, and
  the Apple Account ID from early reminders) are excluded from backups.
- Tests use their own temporary data directories instead of `/config`, so
  they also run without root privileges. This fixes the pyicloud update
  workflow, which had incorrectly reported test failures for 2026.10.1.

## [0.15.0] - 2026-10-14

### Changed
- **pyicloud 2026.10.0:** Updated from 2.7.0 to the current pyicloud version
  (calendar versioning). The exact version pin is retained. The 2FA adapter
  skips the new additional JSON request to the authentication endpoint so
  Apple still does not send a code before the user selects a channel. The
  custom 409 check and shared Drive folder fallback are retained because
  they are stricter and cover more cases, respectively, than the new upstream
  implementations. `rich` is no longer a dependency.
- Locked Apple Accounts are detected and clearly reported; stored-password
  login is not retried against a locked account. If iCloud is unreachable
  while a 2FA code is being entered, the pending challenge remains available
  for another attempt.
- The pyicloud update workflow no longer publishes automatically. For a new
  pyicloud version, it creates a PR with the updated pin and test results for
  review before release.

### Fixed
- An aborted backup step (Drive, Photos, Contacts, Calendar, Reminders or
  Notes), for example because the iCloud Photos service is temporarily
  unavailable ("Photos service not available"), no longer stops the job.
  The other steps continue, and the aborted step is retried once at the end
  of the job, at least 60 seconds after the first failure. Steps no longer
  wait internally. If the second attempt also fails, the job is marked as
  failed. The actual Apple error (HTTP status, reason, URL path and response
  body) is recorded in the log, with a shorter version in the summary and
  Pushover notification. Unavailable steps never run archive or deletion
  reconciliation.

## [0.14.2] - 2026-10-13

### Changed
- Rebuilt the image without functional changes. The originally generated
  entry, "Bump pyicloud dependency to version 2026.10.0", was incorrect:
  `requirements.txt` still pinned pyicloud 2.7.0, which was the version
  included in the image. The actual update follows in 0.15.0.

## [0.14.1] - 2026-10-11

### Fixed
- Status queries no longer incorrectly mark running backups as "interrupted
  by restart" during the connection check or final storage statistics scan.
  Runs that were actually interrupted are still reset at application startup.

## [0.14.0] - 2026-10-02

### Added
- **French, Italian and Spanish:** `UI_LANGUAGE` now also accepts `fr`, `it`
  and `es`. The catalogs were machine-translated from the English and German
  catalogs; improvements from native speakers are welcome. Built on Jeremy
  Mikkelsen's translation groundwork in 0.13.0.

## [0.13.0] - 2026-10-02

### Added
- **English interface:** New environment variable `UI_LANGUAGE` (`de` or
  `en`, default `de`). It controls the web interface, status and error
  messages, 2FA text, scheduler and backup progress, and log viewer messages.
  Date formatting follows the selected language. Text is stored in
  `app/locales/de.json` and `app/locales/en.json`. The default preserves
  existing installations' behavior; messages already stored in `config.yaml`
  keep their original language.
  Contributed by Jeremy Mikkelsen.

## [0.12.2] - 2026-09-25

### Fixed
- **Health check detects unreachable storage:** `/health` now reads
  `/backups`, `/config` and `/archive` and returns HTTP 503 with the affected
  paths if a volume is unreadable, for example `Host is down` after an SMB
  connection drops. Docker then marks the container as `unhealthy` instead
  of reporting it as `healthy` despite failing backups. Stalled mounts are
  reported as errors after 3 seconds.

### Documentation
- The README and `docker-compose.yml` explain how to attach network shares:
  mount them persistently on the host (without systemd automount idle
  timeouts) and use `propagation: rslave` so host remounts become visible
  without restarting the container.

## [0.12.1] - 2026-09-20

### Fixed
- 2FA codes explicitly confirmed as valid in Apple's HTTP 409/HSA2 responses
  now complete session trust verification. HTTP 409 alone is not treated as
  a successful login.
- The account detail page no longer starts reauthentication automatically
  and initializes only once. The connection check remains available
  independently of the reauthentication dialog and checks existing cookies
  without a new login when 2FA is pending.

## [0.12.0] - 2026-09-19

### Fixed
- **Reauthentication uses only the selected 2FA channel:** Apple push and
  SMS are explicitly requested in the dialog. Automatic code delivery on
  login, additional push requests and automatic SMS fallback have been removed.
- **Correct code verification and session confirmation:** The channel selected
  when sending the code is retained for verification. After an ambiguous
  Apple response, the existing session is checked. Previously accepted codes
  are not submitted again when retrying session completion.
- Pending challenges are reused on reconnect instead of starting a competing
  login. Expired challenges can be restarted after ten minutes.

### Changed
- pyicloud is pinned to version 2.7.0, which was tested with the interactive
  authentication adapter. An upgrade requires rechecking the pause and bridge
  interfaces.

## [0.11.4] 2026-09-15
### Fixed
- **Container failed to start (`ModuleNotFoundError: No module named 'rich'`)** –
  pyicloud 2.7.0 imports `rich` when loading `pyicloud.services.notes` but does
  not declare it as a dependency. Because the import is already triggered in
  `app/main.py`, uvicorn failed at startup and the container entered a restart
  loop. `rich` is now explicitly listed in `requirements.txt`.

### Changed
- **CI smoke-tests the image against `/health` before pushing** – the release
  workflow previously pushed the untested image to `:latest`, distributing
  a container that could not start without detecting the failure.
  `docker-publish.yml` now first builds a local amd64 image, starts it and
  waits for a response from `/health`. If this fails, the workflow stops and
  displays the container logs before pushing anything.

## [0.11.3] 2026-09-05

- Bump pyicloud dependency to version 2.7.0

## [0.11.2] 2026-08-19

### Fixed
- **Photo backup crashed with `[Errno 2] No such file or directory` on a
  date folder** – two backups for the same account could run at the same
  time (the manual trigger had no "already running" guard, unlike the
  scheduler). One run's photo reconciliation removes empty `YYYY/MM/DD`
  folders while the other run is still scanning them, aborting the whole
  backup with an unhandled `FileNotFoundError`. Concurrent runs per
  account are now rejected at both the API level (HTTP 409) and inside
  `run_backup()` itself; a rejected second start no longer overwrites
  the running backup's status or sends a failure notification.
- **Photo reconciliation could delete local photos after a broken
  iteration** – when the photo listing aborted mid-way (e.g. an Apple
  API error), the reconciliation still ran against the incomplete remote
  list, so with sync policy "delete"/"archive" it would remove local
  photos that still exist in iCloud. Reconciliation is now skipped
  whenever the iteration did not complete cleanly.
- The empty-directory cleanup after photo reconciliation now tolerates
  paths vanishing mid-walk instead of aborting the backup.

## [0.11.1] 2026-08-19

### Fixed
- **2FA codes were rejected during re-authentication with a stored
  password** – every entry point (account detail page load, "Verbindung
  prüfen", the dashboard bulk check, the scheduler's pre-backup check)
  started its own fresh Apple login once a password was stored. Apple
  invalidates the previously sent verification code on each new login,
  so users received unsolicited pushes/SMS and every code they entered
  was already void. A session that is waiting for a 2FA code is now
  detected and reused across all entry points: `check_connection()` and
  the stored-password login no longer replace it, and the reconnect
  endpoint re-triggers the device push on the pending session instead
  of logging in again (falling back to a fresh login only when the
  pending session went stale).

## [0.11.0] 2026-08-19

### Added
- **Opt-in stored account password for automatic re-authentication** –
  Apple's session tokens expire regularly, and re-authenticating always
  required typing the account password before the 2FA push could be
  triggered. The add-account dialog and the re-auth form now offer a
  "Passwort speichern" checkbox. When enabled, the password is stored
  Fernet-encrypted in `/config/config.yaml` (key derived from the new
  `ICLOUD_SECRET_KEY` environment variable, falling back to `SECRET_KEY`
  or `AUTH_PASSWORD`). On an expired session the app then performs the
  fresh password login itself and immediately triggers the device push –
  only the 6-digit 2FA code needs to be confirmed, matching the flow of
  a login where the token is still valid.
- Stored passwords are also used by the scheduler path: `get_session()`
  and `check_connection()` retry with a fresh password login when token
  reuse fails, so scheduled backups survive an expired session token as
  long as the trust cookie is still valid (no 2FA round-trip needed).
- New endpoint `DELETE /api/accounts/{apple_id}/password` and a
  matching "entfernen" action in the account detail page to delete a
  stored password. The account API now reports `password_saved`.
- New dependency: `cryptography` (Fernet encryption).

### Changed
- The default behaviour is unchanged: without the opt-in checkbox the
  password is still used only for the initial login and never stored.
- Passwords are only persisted after Apple accepted them (successful
  login or reaching the 2FA stage), never on failed logins.
- Constrain the pyicloud dependency to `>=2.6.5,<3.0`. The app relies on
  pyicloud internals (`_get_auth_headers`, `_auth_data`, `session_data`,
  attachment caches), so a future pyicloud 3.0 must not slip into image
  builds untested.

## [0.10.7] 2026-07-23

- Bump pyicloud dependency to version 2.6.5

## [0.10.6] 2026-06-29

### Fixed
- **Backups failed for accounts without Notes or Reminders** – When an
  account never used Notes or Reminders, the corresponding CloudKit zone
  does not exist and Apple answers with `ZONE_NOT_FOUND` (Notes surface it
  as a `404`, Reminders as a wrapped "Changes response validation failed").
  Both were treated as hard errors, which marked the whole backup as failed
  and triggered the failure notification. A missing zone is now recognised
  as a benign empty result (zero items, no error), so the backup succeeds
  and only the genuinely failing sources count as errors.

## [0.10.5] 2026-06-10

### Fixed
- **Notes attachments failed with "Gone (410)" on scheduled runs** – pyicloud
  caches attachment metadata including the signed CloudKit download URLs
  inside its notes service, and the app keeps the iCloud session alive
  between backup runs. The signed URLs expire after a few hours, so every
  follow-up run tried to download attachments through stale links and
  logged one `410 Gone` warning per attachment. The attachment cache is
  now cleared before each notes fetch so every run gets freshly signed
  URLs. Notes whose attachment download failed are also no longer recorded
  in the content-hash cache, so their attachments are retried on the next
  run instead of being skipped as "unchanged".

### Changed
- **Re-authorization works without password, like `icloudpd --auth-only`** –
  The "Neu autorisieren" button (which always demanded the Apple ID
  password first) is gone. "Verbindung prüfen" now drives the whole flow:
  it validates the saved session against Apple and, when the trust token
  has expired, directly triggers the device push and opens the 2FA dialog.
  The password form only appears in the rare case that Apple requires a
  full re-login. The account detail page starts this flow automatically
  when the account needs re-authorization.
- **Session is validated against Apple before every backup run** – Scheduled
  and manual backups now begin with a real connection check (reconnect from
  the saved cookies plus a lightweight API call) instead of trusting a
  cached in-memory session. An expired token aborts the run immediately
  with a clear message, sets the account to `requires_2fa` and sends the
  "Token abgelaufen" notification once instead of failing mid-backup.

### Added
- **"Alle prüfen" button on the dashboard** – Checks the connection of all
  accounts in one go, shows a compact summary (e.g. "2 OK, 1× 2FA nötig")
  and then walks through every account that needs re-authorization: the
  2FA dialog opens for each one in turn, right on the dashboard.

### Removed
- **Token-age heuristic** – The ~30-day lifetime estimate (token-age
  progress bar, "geschätzt noch ~N Tage gültig" labels, "läuft bald ab"
  warning notification) has been removed. The trust token cannot be
  renewed ahead of time anyway, and the real per-backup validation plus
  the expiry notification make the guesswork obsolete. The account pages
  still show the timestamp of the last token refresh.

## [0.10.4] 2026-06-10

- Bump pyicloud dependency to version 2.6.5

## [0.10.3] 2026-05-30

- Bump pyicloud dependency to version 2.6.4

## [0.10.2] 2026-05-28

- Bump pyicloud dependency to version 2.6.1

## [0.10.1] 2026-05-23

- Bump pyicloud dependency to version 2.6.0

## [0.10.0] - 2026-05-20

### Fixed
- **Misleading app-specific password hint** – The add-account form and the
  README recommended an app-specific password, but those do not work with
  pyicloud: the iCloud web-service login goes through the 2FA/HSA2
  challenge, which app-specific passwords cannot satisfy. The UI now asks
  for the regular Apple ID password and explains why.

### Added
- **iCloud Notes & Reminders backup** – Two new backup sources can be
  toggled per account. Reminders are written as JSON
  (`reminders/reminders.json` plus one `reminders/<list>.json` per list).
  Each note gets its own folder
  `notes/<folder>/<title>/` containing `note.html`, `note.txt` and an
  `attachments/` subfolder with the note's downloaded attachments, plus a
  complete `notes/notes.json` dump; locked notes are listed in the JSON
  but skipped for file export since they can't be decrypted server-side.
  Both use a content-hash cache for change detection (note attachments are
  part of the hash, so new attachments trigger a re-download) and appear
  in the per-run progress, the backup summary, and the local storage
  stats. Renamed/deleted notes have their stale folders cleaned up.

### Changed
- **Token-lifetime estimate lowered from 60 to 30 days** – Apple now expires
  iCloud session tokens after roughly 30 days, so the re-auth countdown,
  the token-age progress bar/colour thresholds on the account detail page,
  and the "~N Tage verbleibend" labels on the dashboard were all off by 2×.
  The expiry warning notification now fires when ~7 days of validity
  remain (previously ~10 days against the 60-day assumption).


## [0.9.23] - 2026-05-15

### Added
- **Backup mount disk-usage indicator** – The dashboard now shows a compact
  card with total / used / free space for the filesystem hosting
  `BACKUP_PATH` (default `/backups`), along with a coloured progress bar
  (green / amber / red as utilisation approaches 100 %). Handy when the
  backup target is a remote mount (CIFS, NFS) and free space matters.
  Powered by a new `GET /api/backup/disk-usage` endpoint that uses
  `shutil.disk_usage` under the hood.
- **Per-run archive folders with retention policy** – Files that the sync
  policy moves into the archive are now grouped per backup run under
  `/archive/YYYY-MM-DD_HH-MM/<account>/<type>/…` instead of being mixed
  into a single account-scoped directory. A new global setting
  *Aufbewahrung (Tage)* (default `30`, `0` disables pruning) controls how
  long these run folders are kept; entries older than the cutoff are
  removed automatically after every backup run. A "Jetzt aufräumen"
  button in the settings page triggers a one-shot prune via the new
  `POST /api/settings/archive/prune` endpoint. Empty per-run folders are
  cleaned up automatically so the archive root stays tidy when nothing
  was archived during a run.

### Fixed
- **Scheduled backups silently ran in UTC** – APScheduler was initialised
  without an explicit timezone and the `python:3.12-slim` base image ships
  without `tzdata`, so even with `TZ=Europe/Berlin` in the compose file
  `tzlocal` fell back to UTC. A cron like `0 2 * * *` therefore fired at
  02:00 UTC (03:00 / 04:00 local time) instead of 02:00 Berlin time. The
  image now installs `tzdata`, and the scheduler resolves the timezone
  explicitly from the `TZ` env var via `zoneinfo.ZoneInfo`, falling back
  to UTC with an explicit log warning when `TZ` is unset or unknown. The
  cron trigger is bound to the same timezone and the next run time is
  logged when the schedule is registered.

## [0.9.22] - 2026-05-15

### Fixed
- **Clunky 2FA flow when adding a new account** – Previously the dashboard
  simply closed the modal after the Apple ID and password were submitted,
  ignoring the `requires_2fa` status in the response. The push to the
  user's Apple devices was only triggered when opening the account detail
  page, which forced the user to enter the password a second time.
  `POST /api/accounts` now triggers the push notification directly after
  authentication (matching the `reconnect` behaviour), and the dashboard
  opens the 2FA modal automatically afterwards. Once the code is
  submitted, backup status and iCloud storage info are refreshed
  immediately.

## [0.9.21] - 2026-05-04

### Fixed
- **Zombie `[curl] <defunct>` processes** – The container ran `uvicorn` as
  PID 1 without an init process. Docker's `curl` `HEALTHCHECK` calls (every
  30 seconds through `sh -c`) were reparented to PID 1 after their shell
  wrappers exited, but uvicorn did not reap them, allowing hundreds of zombies
  to accumulate. The image now installs `tini` and uses it as the `ENTRYPOINT`
  to reap child processes correctly. In addition, `docker-compose.yml` enables
  `init: true` as defense in depth.

## [0.9.20] - 2026-04-19

### Removed
- **Synology DSM notifications** – Removed completely. Even when invoked with
  the correct DSM 7.3 syntax, `synodsmnotify` consistently segfaulted inside
  the container because the bundled Synology C++ libraries require a DSM
  runtime environment that cannot be reproduced in a generic Docker image.
  Pushover remains the only supported notification backend. The `DSM_NOTIFY`
  environment variable, the `dsm_notify` config key, the DSM section in the
  *Einstellungen* UI, and the `synodsmnotify` / `/usr/lib` volume mounts in
  the Synology docker-compose example have all been removed. Any stored
  `dsm_notify` values in `/config/config.yaml` are ignored.

## [0.9.18] - 2026-04-19

### Fixed
- **DSM notifications call format updated for DSM 7.x** – `synodsmnotify` in
  DSM 7.3 requires the positional `title` argument to be a registered
  mail-string key and the `msg` argument to be a JSON object mapping
  placeholders to values. The service was updated to use
  `DSMSupportFormCustomMessage` with a `{"CUSTOM_MSG":"…"}` payload, fixing
  the previous `title: '…' is neither mail string key nor i18n format.`
  error. (Superseded by the full removal of DSM support in 0.9.19 after the
  binary still segfaulted inside the container despite the correct syntax.)

## [0.9.17] - 2026-04-19

### Changed
- **Cached iCloud storage usage** – The iCloud usage breakdown (photos, drive, backups, mail, …) is now refreshed automatically after every backup and persisted to `/config/.icloud-storage-cache-<account>.json`. The dashboard renders the breakdown from the cache instead of calling Apple on every page load. A manual refresh is available via `GET /api/accounts/<id>/icloud-storage?refresh=true`.
- **Notifications are configured in the web UI** – DSM and Pushover settings are no longer set via `DSM_NOTIFY` / `PUSHOVER_*` in `docker-compose.yml`; they live under the new **Einstellungen** menu and are stored in the existing `/config/config.yaml`. The API never returns stored secrets, and submitting an empty value preserves the previously saved secret.

### Added
- **Test buttons for DSM and Pushover** – The settings page now offers a "Testbenachrichtigung senden" button per backend that triggers a one-off notification (bypassing the enabled toggle) and shows the result inline. Backed by `POST /api/settings/notifications/test` with `{"backend": "dsm"|"pushover"}`.
- Unit tests for the new storage cache (`tests/test_storage_cache.py`) and the notification settings API (`tests/test_notifications_settings.py`).

### Removed
- Environment variables `DSM_NOTIFY`, `PUSHOVER_ENABLED`, `PUSHOVER_API_TOKEN`, `PUSHOVER_USER_KEY`, and `PUSHOVER_DEVICES` are no longer effective. Any values left in an existing `docker-compose.yml` are ignored – please re-enter them once in the web UI.

## [0.9.16] - 2026-04-19

### Fixed
- **SMS 2FA shows phone numbers again** – The SMS tab now loads trusted phone numbers for modern Apple accounts (HSA2) more reliably and falls back to Apple's auth options when `pyicloud` metadata is empty.
- **SMS code verification fixed for HSA2** – Confirming an SMS-delivered 2FA code now goes through Apple's phone verification endpoint instead of the device-code path.

### Added
- Unit tests for phone-number lookup, SMS dispatch, and SMS code verification in the HSA2 flow.

## [0.9.14] 2026-04-04

- Bump pyicloud dependency to version 2.5.0

## [0.9.13] 2026-03-17

### Fixed
- **Reconnect button now works** – The dashboard's "Reconnect" button did
  nothing when the session had expired because `authenticate()` was called
  without a password. The button now shows a loading spinner and opens a
  password field when needed.
- Clearer error messages for expired sessions instead of the cryptic
  "No password set".

### Added
- **Reauthorization on the detail page** – New "Reauthorize" button with
  password entry and a 2FA dialog directly on the account configuration page.
- "Check connection" automatically displays the reauthentication form when
  the token has expired.

## [0.9.12] 2026-03-16

### Added
- **Pushover notifications** – Push notifications for failed backups and
  expiring or expired tokens through [Pushover](https://pushover.net).
  Configured through `PUSHOVER_ENABLED`, `PUSHOVER_API_TOKEN`,
  `PUSHOVER_USER_KEY` and optionally `PUSHOVER_DEVICES` (comma-separated
  device names). Works alongside the existing Synology DSM notifications.

## [0.9.11] 2026-03-02

### Added
- **iCloud Contacts Backup** – Back up all iCloud contacts as individual VCF files (vCard 3.0), a combined `all_contacts.vcf`, and raw JSON. Includes SHA-256 hash caching for change detection.
- **iCloud Calendar Backup** – Back up all iCloud calendars as standard `.ics` files (one per calendar) using `pyicloud` for data retrieval and the `icalendar` library for standards-compliant ICS generation. 7-year date range (5 years back, 2 years forward).
- **Contacts sync policy** – Configurable handling of deleted contacts: keep locally, delete, or archive to `/archive/` (default: archive). Matches the existing Drive/Photos sync policy pattern.
- New UI configuration cards for Contacts and Calendar backup toggles
- Backup stats now include contacts and calendar results (written, skipped, archived, deleted, errors)

## [0.9.10] 2026-03-02

### Fixed
- Scheduled backup job was occasionally skipped if the scheduler missed the trigger time by a few seconds (APScheduler `misfire_grace_time` increased from 1s to 3600s)

## [0.9.9] 2026-02-24

- Bump pyicloud dependency to version 2.4.1

## [0.9.8] 2026-02-25

- Bump pyicloud dependency to version 2.4.1

## [0.9.6] 2026-02-23

- Check token expiry before manual backups (not just scheduled ones)
- Send DSM notification when token has expired during backup (auto-detect via session check)
- Fix ghost re-downloads of .sparsebundle and other macOS package files (package_token size mismatch)

## [0.9.5] 2026-02-23

- Add debug logging for repeated file downloads to diagnose ghost files and persistent metadata mismatches

## [0.9.4] 2026-02-22

- Filter health check requests from uvicorn access log

## [0.9.3] 2026-02-19

- Fix `KeyError` when Apple API omits the `displayColor` field, which caused
  the entire storage info to return `None` (no bar shown at all)
- Fix hex color values without `#` prefix (e.g. `"5EB0EF"`) being passed as
  invalid CSS `background-color`, causing transparent/invisible segments
- Add `_css_color()` helper that validates hex format, ensures `#` prefix, and
  falls back to the palette colors when the API value is unusable

## [0.9.2] 2026-02-18

Three fixes for the storage usage bar display:
- Add explicit height:100% to .icloud-storage-segment (CSS flex child could collapse to 0px height in some browsers)
- Use background-color instead of background shorthand to avoid conflicts with Bootstrap dark theme CSS resets
- Reassign icloudStorage object instead of mutating it in-place to ensure Alpine.js reactivity triggers properly
- Add fallback colors in backend when Apple API returns no displayColor


## [0.9.1] 2026-02-18

### Added
- iCloud storage usage display with Apple-style bar on dashboard
- Apple token refresh tracking and connection check feature
- DSM notifications for token expiry (limit backup notifications to errors)
- Build version metadata exposed in app, image labels, and `/health` endpoint
- CloudKit-based download fallback for shared-with-you folders
- Shared folder detection: skip shared-with-you folders, grey out in GUI, exclude from backup
- Photo-level fingerprint cache to avoid redundant downloads
- Backup trigger buttons and cancel button on dashboard
- Backup end time, duration, and correct timezone display
- Smart shared library detection and cross-account dedup
- Dashboard storage stats (file count + size) per account
- "Backup all folders" option for iCloud Drive
- Configurable sync policy per backup type: keep, delete, or archive
- Centralized backup schedule (one schedule for all accounts)
- SMS-based 2FA (2SA) verification option
- Synology DSM notification support via `synodsmnotify`
- Password-protected web UI with session management
- Multi-arch Docker images (`linux/amd64`, `linux/arm64`)
- Exclusion patterns (glob, paths) for Drive backups
- Etag caching for fast incremental backups
- Live progress tracking and built-in log viewer
- Dark mode support

### Fixed
- Shared folder downloads: owner-qualified zone, shareID support, fallback parameters
- Download fallback for files in folders with URL-special characters (`#`, `%`, `?`, `&`, `+`)
- Exclusion patterns with globs (e.g. `Medien/*`) were ignored for Drive folders
- `SECRET_KEY` now falls back to `AUTH_PASSWORD` when not explicitly set
- Streaming photo downloads to prevent OOM crash on large libraries
- Prevent unnecessary re-downloads of already-existing photos
- Reset stale "running" backup states after container restart
- Synology host lib mount for `synodsmnotify` shared library resolution
- Docker build cache restored by moving build ARGs after install layers
- Photo backup rewritten to use `api.photos.all` instead of album lookup
- Path-based exclusions now work for subfolder paths
- SMS 2FA API fix and empty photo file downloads
- Logging broken after LogLevel change

### Changed
- Sort shared-not-owned folders to the bottom of the Drive list
- Improved user record detection for shared folder ownership
- Improved backup stats readability in dark mode
