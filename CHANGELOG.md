# Changelog

## 2.1.0 (31 Dec 2026)

Upgrade from 2.0.x by installing over it with the same `--target`: no database migration. The
installer backs up the database first. Agents from 2.0.x keep working; update them when
convenient.

### Added
- **Offline install bundle for the Community edition** (`release/community/`). It builds
  `axara-aiops-community-<version>` from this repository alone: the server and dashboard images,
  the Ollama model, the compiled Windows and Linux agents, the installer, `LICENSE`,
  `THIRD_PARTY_NOTICES.md` and `README.md`. `build_package.sh` / `build_package.bat`;
  see `release/community/BUILDING.md`. The build refuses a tree that contains Enterprise code.
- **Offline installer** (`install.sh` / `install.bat`, `install_offline.py`): `verify`,
  `server` (install or upgrade, with the hardened compose overlay and a database backup before an
  upgrade) and `agent`. It shows the AGPL notice; there is no EULA and no licence file.
- **Monitor Report: Export CSV** downloads every result matching the filters (up to 100,000
  rows; narrow the filters past that). Text a spreadsheet would run as a formula is prefixed
  with an apostrophe, and each export is recorded in the audit log.

### Changed
- **Monitor Report** is filtered, sorted and paged by the server: it shows a true total
  ("Rows 1–100 of 12,300") with previous/next. "All time" now covers every result still kept;
  it used to stop at 10,000 rows per server (about 8 days of data) without saying so, and the
  30- and 90-day ranges sent every row to the browser. New API: `GET /api/v1/metrics/report`
  and `GET /api/v1/metrics/report.csv`.
- **Settings** is split into tabs, **General** and **LLM / AI**, instead of one long form.
  `?tab=<id>` opens a tab directly; **Save Changes** still saves every tab.
- The Community bundle is **not signed**. Every file is listed in `SHA256SUMS`, which the
  installer checks before installing anything, and `--archive` writes
  `axara-aiops-community-<version>.tar.sha256` to publish next to the download. Compare the
  archive's SHA-256 with the one on the release page.

- **Browser monitors on the agent host** (new section in `README-OFFLINE.md`, pointed to from the
  agent README): putting Chromium in `<agent folder>/ms-playwright`, giving the agent *service* the
  journey variables (systemd `EnvironmentFile` drop-in; Windows service `Environment` value),
  testing a journey by hand, and running several journeys. `selftest` now names the folder it
  checked and the Chromium build it found, and points out a copy left next to the agent folder.
- **Chromium package layout.** Every file in `chromium-<os>-x64.tar.gz` / `.zip` is now under an
  `ms-playwright` folder (it was `chromium-<os>-x64`), so extracting the package inside the agent
  folder installs Chromium; no renaming or copying. The bundle installer extracts it there directly.
  `install --with-browser` finds it in place and still accepts the old layout.

### Fixed
- **Server health icons.** The Servers list and the Dashboard's health matrix showed a yellow
  warning for every working server: both read the agent's lifecycle status (`active`) instead
  of its health. The server now sends `health` on `/api/v1/agents/` and `/api/v1/agents/{id}`
  as well as `/api/v1/dashboard/servers-health`, from one rule: **critical** (red, an open
  critical incident), **degraded** (yellow, another open incident), **unknown** (grey, no
  metrics in the last 15 minutes) and **healthy** (green). The Servers list has a Health
  column (sorted worst first) and the icon's tooltip says what each health means. `status`
  stays the lifecycle (`active` or `decommissioned`).
- The page title in the top bar said "Dashboard" on User Management, Agent enrolment, Audit
  Log and on detail pages such as a server or incident. It now names the page (a detail page
  shows its section, for example Servers).
- After an upgrade a browser could keep showing the previous dashboard: nginx sent `index.html`
  without a `Cache-Control` header, so browsers could reuse a cached copy. It is now sent with
  `Cache-Control: no-cache` (checked on every visit; unchanged pages are a quick 304). The
  hashed `/assets/` files keep their long cache. A tab that was already open still needs one
  reload after an upgrade.
- On a fresh database every server worker wrote the default settings over the others and each
  logged "platform_config row not found — defaults written to DB". Now exactly one writes them
  and the others load that row; defaults never overwrite saved settings.

## 2.0.1 (28 Dec 2026)

Upgrade from 2.0.0 by installing over it: the server applies one small data migration at
start-up (OS names, below). **Update the agents too**: they pick up the fixed monitor scripts
from the server, but the OS name is set by the agent itself.

### Fixed
- **Database monitors lost Redis, Oracle and SQL Server support a few minutes after the agent
  started.** The server's copies of `db_monitor.py` and `base_monitor.py` were older than the
  agent's, and agents replace any monitor script whose checksum differs from the server's. The
  server now ships the same scripts, and a test fails the build if any copy differs.
- Editing a database monitor saved the form but dropped the engine (it stayed PostgreSQL).
- The monitor form showed the default thresholds but saved none when a monitor had none stored.
- Port monitor (1.1.0): protocol `tcp6` passed when only an IPv4 socket was listening. `tcp6`
  now needs an IPv6 listener, `tcp4` an IPv4 one, `tcp` either; the connection test uses `::1`
  for `tcp6`. An unknown protocol is reported as an error.

### Added
- Monitors page: **Show archived** lists the monitors of removed agents, read-only, with their
  history; the monitor page says when and why it was archived.

### Changed
- Servers are stored and shown as **Linux**, **Windows** or **MacOS** (agents sent `linux` /
  `windows` before). Existing servers are renamed by the migration `core_0002_os_labels`; agents
  from 2.0.0 that register later are stored the same way.
- Incidents list a CPU or memory alert's top processes as one readable line
  (`Top processes: java (pid 4211) 310.5%, ...`).
- The incident analyser uses the shared Ollama client, so it follows the same TLS setting as the
  rest of the server.

### Removed
- `POST /api/v1/agents/heartbeat`: no agent called it (agents report their heartbeat with every
  metrics batch).
- Unused code found by a full review: helpers with no caller, unused imports and variables,
  dashboard helpers and components no page used. The dashboard lint now fails on unused code.

## 2.0.0 (26 Dec 2026)

**Breaking: a database created by 1.0.x cannot be upgraded.** The database migrations were
replaced by a single baseline. The server refuses a 1.0.x database at start-up with a clear
message; back up what you need and install into a new, empty database.

### Added
- Database monitors for **Redis**, **Oracle** and **SQL Server**, besides PostgreSQL, MySQL and
  MongoDB. TLS for the three, with a CA file or "trust the server certificate". Statistics are
  shown when the account may read them; a missing privilege never fails the check.
- Agent registration creates disabled placeholder monitors for each database the agent can check.
- **Resolve an incident by hand** (administrators): a required resolution note, shown on the
  incident and sent to the Jira or ServiceNow ticket.
- **Data retention:** a nightly job removes metrics and resolved or closed incidents older than
  their setting (default and minimum 100 days) and server log files older than the log setting.
  The audit log and the similar-incident memory are kept.
- Server and agent write one log file per day; agents get the log retention from the server.
  Container logs are limited to 5 × 10 MB.
- The server applies missing database migrations at start-up (`AXARA_AUTO_MIGRATE`, on by
  default), under a lock so only one process migrates.

### Changed
- **Incident deduplication:** while a monitor's incident is open, further failures update it
  (failure count, last failure time) instead of opening another; a failure comment is added at
  most once per deduplication window. An incident resolved by a person while the monitor still
  fails is not reused.
- With auto-resolution off, a recovered monitor comments and leaves the incident open.
- A database monitor must have its engine chosen in the form; choosing one sets its default port.
- The bootstrap builds the images when run from a source tree.
- LLM prompts and replies are no longer logged (only message counts and sizes, at debug level).
- `PATCH /incidents/{id}` can no longer set an incident to resolved or closed.
- Ollama 0.40.21 with a 16k context; Nuitka 4.4.4 for compiled builds.

### Removed
- Open WebUI (the optional `webui` compose profile). Install it separately if you want it.

### Fixed
- A monitor with no thresholds (`threshold_config: null`) failed every check on the agent.
- Compiled server image: `manage.py migrate` could not find the migrations; the compile list
  named a package that no longer exists.
- Linux agent build: Playwright's Node.js needs `libatomic1`.
- Tests no longer depend on NTFS timestamps (a TEMP folder on FAT/exFAT failed them).

## 1.0.1 (26 Nov 2026)
- The embedding model loads from the copy in the server image only (no Hugging Face lookup).
- Default LLM analysis timeout raised to 300 seconds.
- The full LLM request and response are no longer logged.
- New demo browser journey: `monitoring-agent/scripts/browser/demo_search_journey.py`.
- Unused settings and fields removed; shell scripts executable on Linux.

## 1.0.0 (Nov 2026)
- First public release.
