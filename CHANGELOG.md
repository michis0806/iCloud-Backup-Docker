# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.15.8] - 2026-12-13

### Fixed
- Die Ordner- und Foto-Mediatheken-Auswahl liest aktuelle iCloud-Sitzungen aus
  einer isolierten Cookie-Kopie. Erneuerte Zugangsdaten laufender Backups werden
  übernommen, ohne dass alte Web-Sitzungen sie wieder überschreiben können.
  Fehler 421 wird einmal mit neu eingelesenen Cookies wiederholt; automatische
  Passwort-Anmeldungen und Eingriffe in offene 2FA-Abfragen bleiben ausgeschlossen.
- Fehler beim Laden von Drive-Ordnern werden als Fehler gemeldet statt als
  erfolgreiche leere Liste. Die Abfrage blockiert nicht mehr den Webserver.

## [0.15.7] - 2026-12-11

### Changed
- pyicloud auf **2026.12.0** aktualisiert. [Änderungen in pyicloud](https://github.com/timlaing/pyicloud/releases/tag/2026.12.0)

## [0.15.6] - 2026-12-06

### Changed
- Erfolgreiche Kompatibilitätsprüfungen neuer pyicloud-Versionen lösen jetzt
  automatisch ein Patch-Release aus: Versions-Pin, Changelog, Commit und Tag
  werden erstellt; anschließend veröffentlicht der Release-Workflow die
  erneut geprüften Docker-Images und das GitHub-Release.
- Fehlgeschlagene Prüfungen bleiben als Update-PR zur Bearbeitung sichtbar.
  Fehlgeschlagene Veröffentlichungen können beim nächsten Versionscheck erneut
  angestoßen werden. Laufende Container werden nicht automatisch aktualisiert.

## [0.15.5] - 2026-12-06

### Changed
- pyicloud auf **2026.11.2** aktualisiert. Der Anmeldeadapter verwendet den
  umbenannten Authentifizierungs-Hook; die explizite Auswahl von Push oder SMS
  und die strikte Prüfung bestätigter Codes bleiben erhalten. Die
  Mediathekserkennung nutzt den neuen Importpfad des Photos-Clients.
- Die tägliche Prüfung neuer pyicloud-Versionen vergleicht direkt mit dem
  Versions-Pin, erstellt einen Docker-Testbuild und führt die Tests darin aus.
  Build- und Testergebnisse stehen im Update-PR; fehlgeschlagene Prüfungen
  markieren auch den Workflow als fehlgeschlagen. Der bisherige Versionscache
  entfällt. Stabile Releases und Container-Updates bleiben separate Schritte.
- Zusätzliche Regressionstests sichern die verzögerte Fotoindex-Prüfung der neuen
  pyicloud-Version ab: Eine noch nicht bereite Mediathek wird erneut versucht
  und löst keinen lokalen Lösch-/Archivabgleich aus.

## [0.15.4] - 2026-12-06

### Fixed
- Geteilte iCloud-Fotomediatheken werden über die CloudKit-Zonenliste erkannt,
  auch wenn der Fotoindex noch nicht bereit ist. Gelöschte Zonen und geteilte
  Alben werden dabei nicht als geteilte Mediathek angeboten.
- Der Fotosicherungs-Schritt unterstützt die `shared:SharedSync-…`-Schlüssel
  von pyicloud und behält bestehende Mediathek-IDs in der Konfiguration bei.
  Eine nicht verfügbare konfigurierte Mediathek zählt als Fehler und wird nicht
  als leere Fotoliste für den Lösch-/Archivabgleich behandelt.
- Fehler beim Laden der Mediatheken erscheinen mit einer Wiederholen-Schaltfläche
  statt der irreführenden Meldung, es gebe keine geteilte Mediathek. Die Abfrage
  blockiert nicht mehr den Webserver. Indexprüfungen vor Fotosicherungen bleiben
  unverändert aktiv.

## [0.15.3] - 2026-11-17

### Fixed
- Fehlgeschlagene oder abgebrochene Drive-Ordnerabfragen werden nicht mehr als
  leere Ordner behandelt. Bei einer unvollständigen Dateiliste entfällt der
  lokale Lösch-/Archivabgleich; vorhandene Backups und Etag-Caches bleiben
  erhalten. Der betroffene Schritt wird über die bestehende Fehlerbehandlung
  erneut versucht.

## [0.15.2] - 2026-11-17

Vorabversion; Docker-Veröffentlichung zugunsten von 0.15.3 angehalten.

### Fixed
- **Hängende Backups blockieren nicht mehr tagelang den Zeitplan:** Jeder
  Account läuft in einem überwachten separaten Prozess. Nach standardmäßig
  sechs Stunden (`BACKUP_TIMEOUT_SECONDS`, mindestens 60 Sekunden) wird der
  Prozess beendet und der Lauf als fehlgeschlagen gemeldet; die übrigen
  Accounts laufen weiter. Die Grenze umfasst auch die Speicherstatistik.
  Fortschritt, Logs und Abbrechen funktionieren über die Prozessgrenze hinweg.
- iCloud-Anfragen haben standardmäßig 10 Sekunden Verbindungs- und 120 Sekunden
  Lese-Timeout. Laufende Downloads dürfen länger dauern, solange Daten ankommen.
- Geplante Backups speichern Start, Ende und Laufzeit korrekt mit UTC-Zeitzone.
  „Alle starten“ berücksichtigt auch Notizen und Erinnerungen.

### Documentation
- Archivierung auf SMB-Freigaben: Liegt das Archiv im Backup-Verzeichnis,
  sollte `ARCHIVE_PATH` denselben Container-Mount verwenden, damit große
  Dateien verschoben statt zwischen getrennten Bind-Mounts kopiert werden.

## [0.15.1] - 2026-11-03

### Changed
- **pyicloud 2026.10.1:** Update von 2026.10.0. Für Anmeldung, Fotos und Drive
  ändert sich nichts; neu sind Sicherheitsschlüssel-Abbruch und erweiterte
  Erinnerungsdaten („Frühe Erinnerungen“, „Dringend“), die jetzt mitgesichert
  werden. Die Erinnerungsdateien werden deshalb beim ersten Lauf einmal neu
  geschrieben.

### Fixed
- Interne Verwaltungsfelder der Erinnerungsmodelle (Serverkopien von Titel und
  Notiz, Apple-Konto-ID aus frühen Erinnerungen) landen nicht im Backup.
- Tests verwenden eigene temporäre Datenverzeichnisse statt `/config`. Dadurch
  laufen sie auch ohne Root-Rechte, etwa im pyicloud-Update-Workflow, der für
  2026.10.1 fälschlich fehlgeschlagene Tests gemeldet hatte.

## [0.15.0] - 2026-10-14

### Changed
- **pyicloud 2026.10.0:** Update von 2.7.0 auf die aktuelle pyicloud-Version
  (Kalender-Versionierung). Der Pin bleibt exakt. Der 2FA-Adapter überspringt
  die neue zusätzliche JSON-Abfrage des Auth-Endpunkts, damit Apple vor der
  Kanalauswahl weiterhin keinen Code verschickt. Die eigene 409-Prüfung und der
  Fallback für geteilte Drive-Ordner bleiben, weil sie strenger bzw. breiter
  sind als die neuen Upstream-Varianten. `rich` ist keine Abhängigkeit mehr.
- Gesperrte Apple-Accounts werden erkannt und klar gemeldet; gegen einen
  gesperrten Account wird nicht erneut mit dem gespeicherten Passwort
  angemeldet. Ist iCloud während der 2FA-Eingabe nicht erreichbar, bleibt die
  laufende Abfrage für einen neuen Versuch offen.
- Der pyicloud-Update-Workflow veröffentlicht nichts mehr automatisch. Er legt
  für eine neue pyicloud-Version einen PR mit angehobenem Pin und
  Testergebnis an, der vor dem Release geprüft wird.

### Fixed
- Ein abgebrochener Backup-Schritt (Drive, Fotos, Kontakte, Kalender,
  Erinnerungen, Notizen), z. B. weil der iCloud-Fotodienst kurzzeitig nicht
  verfügbar ist („Photos service not available“), stoppt den Job nicht mehr.
  Die übrigen Schritte laufen weiter, der abgebrochene Schritt wird am Ende des
  Jobs (frühestens 60 s nach dem ersten Abbruch) einmal wiederholt. Es gibt
  keine Wartezeiten mehr innerhalb eines Schritts. Schlägt auch der zweite
  Versuch fehl, wird der Job als fehlgeschlagen markiert; die echte
  Apple-Fehlermeldung (HTTP-Status, Grund, URL-Pfad, Antwortinhalt) steht im
  Log, eine Kurzfassung in Zusammenfassung und Pushover-Benachrichtigung. Für
  nicht verfügbare Schritte läuft nie ein Abgleich (Archivieren/Löschen).

## [0.14.2] - 2026-10-13

### Changed
- Neubau des Images ohne inhaltliche Änderung. Der ursprünglich automatisch
  erzeugte Eintrag „Bump pyicloud dependency to version 2026.10.0“ war falsch:
  `requirements.txt` pinnte weiterhin pyicloud 2.7.0, und genau diese Version
  war im Image enthalten. Das tatsächliche Update folgt in 0.15.0.

## [0.14.1] - 2026-10-11

### Fixed
- Laufende Backups werden während der Verbindungsprüfung und der abschließenden
  Speicherstatistik nicht mehr durch eine Statusabfrage fälschlich als
  „durch Neustart unterbrochen“ markiert. Tatsächlich unterbrochene Läufe werden
  weiterhin beim Anwendungsstart zurückgesetzt.

## [0.14.0] - 2026-10-02

### Added
- **Französisch, Italienisch und Spanisch:** `UI_LANGUAGE` akzeptiert jetzt
  zusätzlich `fr`, `it` und `es`. Die Kataloge wurden maschinell aus dem
  englischen und deutschen Katalog übersetzt; Verbesserungen von
  Muttersprachlern sind willkommen. Baut auf der Übersetzungsgrundlage von
  Jeremy Mikkelsen (0.13.0) auf.

## [0.13.0] - 2026-10-02

### Added
- **Englische Oberfläche:** Neue Umgebungsvariable `UI_LANGUAGE` (`de` oder `en`,
  Standard `de`). Sie schaltet Web-Oberfläche, Status- und Fehlermeldungen,
  2FA-Texte, Scheduler- und Backup-Fortschritt sowie die Logzeilen im Log-Viewer
  um. Das Datumsformat folgt der Sprache. Die Texte liegen in
  `app/locales/de.json` und `app/locales/en.json`. Mit dem Standardwert ändert
  sich für bestehende Installationen nichts; bereits in `config.yaml`
  gespeicherte Meldungen behalten ihre Sprache.
  Beigetragen von Jeremy Mikkelsen.

## [0.12.2] - 2026-09-25

### Fixed
- **Healthcheck erkennt nicht erreichbaren Speicher:** `/health` liest jetzt
  `/backups`, `/config` und `/archive` und antwortet mit HTTP 503 samt
  betroffenen Pfaden, wenn ein Volume nicht lesbar ist (z. B. `Host is down`
  bei abgerissener SMB-Verbindung). Docker markiert den Container dann als
  `unhealthy`, statt ihn trotz fehlschlagender Backups als `healthy` zu führen.
  Hängende Mounts werden nach 3 Sekunden als Fehler gemeldet.

### Documentation
- README und `docker-compose.yml` beschreiben das Einbinden von
  Netzwerkfreigaben: dauerhaft auf dem Host mounten (kein systemd-Automount mit
  Idle-Timeout) und per `propagation: rslave` einbinden, damit ein Remount auf
  dem Host ohne Container-Neustart ankommt.

## [0.12.1] - 2026-09-20

### Fixed
- Explizit als gültig bestätigte 2FA-Codes in Apples HTTP-409/HSA2-Antworten
  schließen jetzt die Session-Vertrauensprüfung ab; HTTP 409 allein gilt nicht
  als erfolgreiche Anmeldung.
- Die Konto-Detailseite startet Reauth nicht mehr automatisch und initialisiert
  sich nur einmal. Verbindung prüfen bleibt unabhängig vom Reauth-Dialog nutzbar
  und prüft bei ausstehender 2FA die bestehenden Cookies ohne neuen Login.

## [0.12.0] - 2026-09-19

### Fixed
- **Reauth sendet nur den gewählten 2FA-Kanal:** Apple Push und SMS werden
  explizit im Dialog angefordert. Automatischer Codeversand beim Login,
  zusätzliche Push-Anfragen und automatischer SMS-Fallback entfallen.
- **Korrekte Code-Prüfung und Session-Bestätigung:** Der beim Versand gewählte
  Kanal bleibt für die Prüfung erhalten. Nach einer mehrdeutigen Apple-Antwort
  wird die bestehende Session geprüft. Bereits akzeptierte Codes werden bei
  einem erneuten Abschlussversuch nicht nochmals eingelöst.
- Laufende Challenges werden bei Reconnect wiederverwendet, statt einen
  konkurrierenden Login zu starten. Abgelaufene Challenges können nach zehn
  Minuten neu gestartet werden.

### Changed
- pyicloud ist auf die mit dem interaktiven Auth-Adapter getestete Version
  2.7.0 festgelegt. Ein Upgrade erfordert die erneute Prüfung der Pause- und
  Bridge-Schnittstellen.

## [0.11.4] 2026-09-15
### Fixed
- **Container startete nicht mehr (`ModuleNotFoundError: No module named 'rich'`)** –
  pyicloud 2.7.0 importiert beim Laden von `pyicloud.services.notes` das Paket
  `rich`, deklariert es aber nicht als Dependency. Da der Import bereits in
  `app/main.py` ausgelöst wird, brach uvicorn beim Start ab und der Container
  lief in eine Restart-Schleife. `rich` ist jetzt explizit in
  `requirements.txt` aufgeführt.

### Changed
- **CI: Image wird vor dem Push gegen `/health` smoke-getestet** – der
  Release-Workflow hat das Image bisher ungetestet nach `:latest`
  gepusht, sodass ein Container, der gar nicht startet, unbemerkt an
  alle Nutzer ausgerollt wurde. `docker-publish.yml` baut jetzt zuerst
  ein lokales amd64-Image, startet es und wartet auf eine Antwort von
  `/health`; schlägt das fehl, bricht der Workflow mit den
  Container-Logs ab, bevor irgendetwas gepusht wird.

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
- **Zombie `[curl] <defunct>` Prozesse** – Der Container lief mit `uvicorn`
  als PID 1 ohne Init. Die Docker `HEALTHCHECK`-Aufrufe von `curl` (alle 30 s
  via `sh -c`) wurden nach Beenden ihrer Shell-Wrapper an PID 1 reparented,
  aber von uvicorn nicht reaped, sodass sich Hunderte Zombies ansammeln
  konnten. Das Image installiert jetzt `tini` und nutzt es als
  `ENTRYPOINT`, der Kindprozesse korrekt reaped. Zusätzlich aktiviert
  `docker-compose.yml` `init: true` als Defense-in-Depth.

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
- **Reconnect-Button funktioniert jetzt** – Der „Erneut verbinden"-Button auf dem Dashboard hat bei abgelaufener Session nichts getan, weil `authenticate()` ohne Passwort aufgerufen wurde. Der Button zeigt jetzt einen Lade-Spinner und öffnet bei Bedarf ein Passwort-Eingabefeld.
- Bessere Fehlermeldungen bei abgelaufenen Sessions (statt kryptischem „No password set")

### Added
- **Neu autorisieren auf der Detailseite** – Neuer „Neu autorisieren"-Button mit Passwort-Eingabe und 2FA-Dialog direkt auf der Account-Konfigurationsseite
- „Verbindung prüfen" blendet bei abgelaufenem Token automatisch das Reauth-Formular ein

## [0.9.12] 2026-03-16

### Added
- **Pushover-Benachrichtigungen** – Push-Notifications bei fehlerhaften Backups, ablaufenden und abgelaufenen Tokens über [Pushover](https://pushover.net). Konfiguration über `PUSHOVER_ENABLED`, `PUSHOVER_API_TOKEN`, `PUSHOVER_USER_KEY` und optional `PUSHOVER_DEVICES` (kommaseparierte Gerätenamen). Funktioniert parallel zu den bestehenden Synology DSM-Benachrichtigungen.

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
