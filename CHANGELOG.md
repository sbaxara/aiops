# Changelog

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
