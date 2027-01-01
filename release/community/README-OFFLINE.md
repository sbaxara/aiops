# Axara AIOps Community — Offline Installation

This bundle installs or upgrades the Axara AIOps **Community edition** on hosts with **no
internet access**. It is free software under the GNU AGPL v3 or later (`LICENSE`); there is no
EULA to accept and no licence file.
It contains container images, the LLM model, the application, and the compiled
agent for Windows and Linux. Every file is listed in `SHA256SUMS`. The Community bundle is not
signed: download it only from the Axara AIOps release page.

## 1. Check the download before running anything

If you received the single-file archive, compare its SHA-256 with the one on the release page
before extracting it:
```
sha256sum axara-aiops-community-<version>.tar            (Linux)
certutil -hashfile axara-aiops-community-<version>.tar SHA256   (Windows)
```
Inside the bundle, every file must match `SHA256SUMS`:
```
sha256sum -c SHA256SUMS                 (Linux: every line must say OK)
python install_offline.py verify        (any OS)
```
The installer runs the same check before it installs anything. It catches a damaged or
incomplete copy; only the release page's checksum tells you the archive is the one published.

## 2. Requirements
- Docker Engine with **Docker Compose 2.24+**; Python 3.9+.
- Disk: images plus the model need roughly 40 GB free, plus room for data.
- NVIDIA GPU + container toolkit recommended for the LLM.

## 3. Install the server
```
sh install.sh server --target /opt/axara
install.bat   server --target C:\Axara  
```
Install into an **empty folder**: a fresh install
refuses a `--target` that already holds other files unless you pass `--force`.
The server install does not include the agent - install it with `install agent` on each
host you want to monitor (the server itself included). Host names are recorded in lower
case, and a generated certificate covers the computer name and its full DNS name
(`--hostname` adds another). The interactive API documentation (`/docs`, `/openapi.json`)
is off; set `API_DOCS_ENABLED=1` in `.env` and restart if an integration needs it.

The bootstrap generates `SECRET_KEY`, `MASTER_ENCRYPTION_KEY` and a random `DB_PASSWORD`
in `monitoring-server/.env`. Jira settings are optional - set them in `.env` and run
`server.bat` / `server.sh` to apply.
`OLLAMA_URL` / `CHROMA_URL` default to the bundled containers; when set in `.env`
they appear read-only under **Settings**. Run the server install as root on Linux and as an administrator on Windows.
The installer verifies the bundle, loads the images, imports the model, and writes
`AXARA_VERSION` and the hardened compose settings to `.env`. It generates a
self-signed TLS certificate if `monitoring-server/certs/server.crt` is absent;
replace it with a CA-issued certificate for production. It then runs the
first-time bootstrap, which creates secrets, applies migrations, and prompts you
for the **admin password**.

**Hardened by default:** Postgres, ChromaDB and Ollama are not
published on host ports. Only 443/80 (dashboard + API proxy) and 9090 (agent
API) are. `--expose-dev-ports` disables this; never use it in production.

## 4. Upgrade
Run the same `server` command with the new bundle and the same `--target`.

**Upgrading a database from before the current schema baseline is not supported.** The
installer checks the database first and stops, without changing anything, if it was created by
such a version. Install into a new, empty folder instead.

The installer:
1. takes a database backup to `<target>/backups/pre-upgrade-<timestamp>.dump`,
2. stops the stack and copies the new application files. It keeps `.env`,
   `data/`, `certs/`, `branding/` and the agent `config/bootstrap.yaml`.
   Server source code and per-agent `config/<server-id>/` folders left by bundles
   before 3.1 are removed: the server runs only the image, and those folders
   held plaintext credentials (they now live in `data/agent-config/`).
3. loads the new images, applies database migrations (`python manage.py migrate`), and
   restarts.

To roll back: restore that dump with `pg_restore`, re-install the previous
bundle, and restart.

## 5. Install an agent (on each monitored host)
The agent is a self-contained program: monitored hosts need **no Python, Docker or other software**.
Supported: Windows Server 2016+ / Windows 10+ (x64) and Linux x86-64 (RHEL/CentOS 7+, Ubuntu 18.04+,
Debian 9+). Browser (synthetic journey) monitors on Linux need RHEL 8+, Ubuntu 20.04+ or Debian 10+.

**Enrolment token (first install):** an agent registers only with an enrolment token. An administrator
creates one in the dashboard (**user menu → Agent enrolment**), choosing how many agents it may register
(1-1000) and when it expires (1-30 days). The token is shown once. Save it in a file on the host
(for example `enrol-token.txt`), pass `--enrol-token-file enrol-token.txt`, and delete the file afterwards.
Without that option the installer asks for the token. A host that already has a registered agent is
refused: remove the old agent first (section 5a). Re-running `install` on a registered agent, for
example after an upgrade, needs no token.

**On a host without Python** (most hosts): copy the package for its OS from the verified bundle,
extract it where the agent should live, and run `install` from that folder as Administrator (Windows)
or root (Linux):

| Host | Package in `agent/` | Install command (inside the extracted `axara-agent` folder) |
|---|---|---|
| Windows | `axara-agent-<version>-windows-x64.zip` | `axara-agent.exe install --server-url https://<server>:9090 --server-ca <server.crt> --enrol-token-file enrol-token.txt` |
| Linux | `axara-agent-<version>-linux-x64.tar.gz` | `./axara-agent install --server-url https://<server>:9090 --server-ca <server.crt> --enrol-token-file enrol-token.txt` |

`install` writes the settings to
`config/`, registers the agent with the server (it prints the new server id), and registers a service
that starts at boot (Windows service `AxaraAgent`, systemd unit `axara-agent`). For browser monitors, also extract `chromium-<os>-x64.*` inside the `axara-agent` folder
and add `--with-browser` (see "Browser monitors on the agent host" below). Other options: `--app-name`, `--environment`, `--no-service`.
`axara-agent status`, `selftest` and `version` are also available; see section 5a to uninstall.

**On a host that has Python 3.9+**, the bundle installer does the same in one step:
```
sh install.sh agent --target /opt/axara --server-url https://<server>:9090 --server-ca <server.crt> --enrol-token-file enrol-token.txt
install.bat  agent --target C:\Axara   --server-url https://<server>:9090 --server-ca <server.crt> --enrol-token-file enrol-token.txt
```
(add `--with-browser` for browser monitors).

**Upgrade:** stop the service (`sc stop AxaraAgent` / `systemctl stop axara-agent`), extract the new
package over the existing folder, and start it again. Your settings in `config/` are kept: packages
contain only example config files. The bundle installer does this automatically.

Browser monitor scripts read URLs and credentials from environment variables set on the agent host,
never from the script itself; see `scripts/browser/example_journey.py` in the agent folder, and
"Browser monitors on the agent host" below.

### Browser monitors on the agent host

A browser monitor runs a Playwright journey script on the agent host. It needs Chromium in the
agent folder, and the script's settings (URLs, expected text, credentials) in the **agent
service's** environment. The script runs as a child of the service, so variables exported in a
shell do not reach it.

**1. Chromium.** Every file in `chromium-<os>-x64.*` is under an `ms-playwright` folder, the only
place the agent looks for Chromium. Extract it **inside the agent folder**:
```
sudo tar -xzf chromium-linux-x64.tar.gz -C /opt/axara/axara-agent      # Linux
tar -xf chromium-windows-x64.zip -C C:\Axara\axara-agent                # Windows (as Administrator)
```
Then check it with `axara-agent selftest`, which should report
`Chromium installed (<agent folder>/ms-playwright, chromium_headless_shell-<n>)`, and restart the
agent service. At install time you can instead extract it the same way first and add `--with-browser`
to `install`; the bundle installer's `--with-browser` does all of this for you. If `selftest` finds
`ms-playwright` next to the agent folder rather than in it, it says so: move it into the agent folder.

**2. Journey settings (Linux).** Put the variables in a root-only file and point the service at it
with a drop-in:
```
sudo mkdir -p /etc/axara-agent /etc/systemd/system/axara-agent.service.d
sudo tee /etc/axara-agent/journeys.env >/dev/null <<'END'
JOURNEY_URL=https://app.example.com/
JOURNEY_EXPECT_TEXT=Welcome
END
sudo chmod 600 /etc/axara-agent/journeys.env
sudo tee /etc/systemd/system/axara-agent.service.d/override.conf >/dev/null <<'END'
[Service]
EnvironmentFile=/etc/axara-agent/journeys.env
END
sudo systemctl daemon-reload && sudo systemctl restart axara-agent
sudo systemctl show axara-agent -p EnvironmentFiles     # shows the file
```
If you use `systemctl edit axara-agent` instead, type the lines between the two `###` comments at
the top: anything below them is discarded.

**2. Journey settings (Windows).** Set them on the service (as Administrator), then restart it:
```
reg add HKLM\SYSTEM\CurrentControlSet\Services\AxaraAgent /v Environment /t REG_MULTI_SZ /d "JOURNEY_URL=https://app.example.com/\0JOURNEY_EXPECT_TEXT=Welcome" /f
sc stop AxaraAgent && sc start AxaraAgent
```
Local users can read service settings in the registry, so keep secrets for Windows journeys out of
this value (for example, read them from a file only administrators can open).

**3. Test the journey by hand** with the same settings (Linux):
```
sudo bash -c 'set -a; . /etc/axara-agent/journeys.env; ./axara-agent --run-script scripts/browser/<journey>.py; echo "exit $?"'
```
It prints a JSON line: `"status": "pass"` and exit code 0 mean the monitor will pass. Otherwise
`step` says where it stopped: `config` (a variable is missing), `open` (the page could not be
reached) or `check` (the expected text did not appear).

**4. Several journeys.** Every script the agent runs sees the same variables, so give each journey
its own names: copy `example_journey.py` per journey, change the names it reads (for example
`EMPLOYEE_APP_URL`, `EMPLOYEE_APP_EXPECT_TEXT`; `PAYROLL_URL`, `PAYROLL_EXPECT_TEXT`), put them all in
the same settings file, and add one Browser monitor per script. Restart the agent after changing
the file.

## 5a. Uninstall

**Agent** - as Administrator (Windows) or root (Linux), in the agent folder:
```
axara-agent.exe uninstall --purge          (Windows)
sudo ./axara-agent uninstall --purge       (Linux)
```
After you confirm (type `REMOVE`, or pass `--yes`), the agent:
1. asks the server to remove it: its monitors are archived (stopped and hidden; past metrics and
   incidents stay for reports), its server-side configuration and discovery data are deleted, its
   key is revoked, and the removal is recorded in the audit log;
2. removes the service;
3. deletes the agent folder (on Windows a few seconds after the command ends; change out of the folder
   first if your prompt is inside it).

If the server cannot be reached, nothing is changed. Add `--force` to remove the agent from the host
anyway, then remove it in the dashboard. A host that no longer exists is removed in the dashboard:
**Servers → host → Remove agent** (administrators). Installing an agent on that host again creates a new
server id. `axara-agent uninstall` without `--purge` only removes the service. With Python on the host,
`install.bat uninstall agent --target C:\Axara\agent` / `sh install.sh uninstall agent --target /opt/axara/agent`
does the same as `--purge`.

**Server** - as Administrator / root, from the bundle folder:
```
install.bat   uninstall server --target C:\Axara
sh install.sh uninstall server --target /opt/axara
```
This stops Axara AIOps and removes its containers and network (`--remove-images` also removes the Docker
images). The data, certificates, `.env` and backups stay in the install folder, so installing again into
the same folder continues with them. For a completely fresh install (a new database), delete the install
folder after uninstalling.
