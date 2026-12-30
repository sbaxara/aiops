#!/usr/bin/env python3
# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Axara AIOps Community edition offline installer (customer side, no internet required).
The Community edition is licensed under the GNU AGPL (LICENSE in this bundle): there is no
EULA to accept and no licence file.

    install verify  --pubkey axara-release-public-key.asc --fingerprint "ABCD 1234 …"
    install server  --target /opt/axara   --pubkey … --fingerprint …   [--hostname monitoring.corp.local]
    install agent   --target /opt/axara   --pubkey … --fingerprint …   --enrol-token-file token.txt
    install uninstall server --target /opt/axara [--remove-images]
    install uninstall agent  --target /opt/axara [--force]

Every command first verifies the bundle:
  1. the GPG signature on SHA256SUMS, in an ISOLATED temporary keyring containing
     only the key you supplied (your own keyring is never consulted or modified);
  2. that the signer's fingerprint equals the one Axara gave you out-of-band
     (--fingerprint, or interactive confirmation);
  3. the SHA-256 of every file listed in SHA256SUMS (paths that would escape the
     bundle are rejected).
Nothing is installed unless all three pass.

`server` installs or upgrades the central server:
  fresh:   copy app → load images → import model → hardened compose → TLS cert
           (self-signed if none supplied) → bootstrap (secrets, migrations, admin)
  upgrade: refuse a database from before the current schema baseline → pre-upgrade pg_dump → stop → copy app (keeps
           .env, data, certs, branding) → load images → import model → manage.py migrate
           → start
`agent` installs the compiled agent and registers it (first install: enrolment token from
the dashboard, Agent enrolment).
`uninstall server` stops and removes the server containers (data, certificates and backups
stay; delete the folder for a completely fresh install). `uninstall agent` removes the agent
from the server (monitors archived) and deletes its folder.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

BUNDLE = Path(__file__).resolve().parent
PRESERVE = {"monitoring-server/branding", "monitoring-server/certs",
            "monitoring-agent/config/bootstrap.yaml"}

# What a server install puts at the top of --target (anything else = someone else's files).
OWN_TOP_LEVEL = {"bootstrap.sh", "bootstrap.bat", "docs", "monitoring-server", "monitoring-agent",
                 "backups"}

# Server source shipped by bundles before 3.1 (the slim bundle ships none). Removed on upgrade:
# production runs code from the signed image only, and config/<server-id>/ held plaintext
# credentials (monitors.yaml now lives in data/agent-config and is regenerated from the DB).
LEGACY_SERVER_PATHS = ["api", "dca", "common", "database", "processing", "incident_management",
                       "notification", "reporting", "vector_store", "utils", "static", "config",
                       "dashboard", "Dockerfile", "requirements.txt", "alembic.ini", "README.md",
                       "quick_start_final.md", "example.env", "docker-compose.override.yml"]


def remove_legacy_source(srv: Path):
    """Remove server source files shipped by bundles before 3.1.

    Args:
        srv: monitoring-server folder.
    """
    removed = []
    for rel in LEGACY_SERVER_PATHS:
        p = srv / rel
        if p.is_symlink() or p.is_file():
            p.unlink()
            removed.append(rel)
        elif p.is_dir():
            shutil.rmtree(p)
            removed.append(rel + "/")
    if removed:
        say(f"Removed source/config left by an older bundle: {', '.join(removed)}")


def say(msg):
    """Print a progress message.

    Args:
        msg: Message.
    """
    print(f"[axara] {msg}", flush=True)


def die(msg, code=1):
    """Print an error and exit.

    Args:
        msg: Message.
        code: Exit status.

    Raises:
        SystemExit: always.
    """
    print(f"[axara] ERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def run(cmd, **kw):
    """Run a command, echoing it first.

    Args:
        cmd: Command and arguments.
        **kw: subprocess.run options.

    Returns:
        CompletedProcess.

    Raises:
        subprocess.CalledProcessError: when the command fails.
    """
    say("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, check=True, **kw)


# ================================================================== verification

def gpg_binary():
    """Path of the GnuPG executable (exits when GnuPG is missing).

    Returns:
        Path string.
    """
    g = shutil.which("gpg") or shutil.which("gpg2")
    if not g and os.name == "nt":
        for c in (r"C:\Program Files (x86)\GnuPG\bin\gpg.exe", r"C:\Program Files\GnuPG\bin\gpg.exe"):
            if os.path.exists(c):
                g = c
                break
    if not g:
        die("GnuPG is required to verify the bundle (Linux: install gnupg; Windows: Gpg4win).")
    return g


def norm_fpr(f):
    """A key fingerprint as upper-case hex without spaces.

    Args:
        f: Fingerprint as typed.

    Returns:
        Normalised fingerprint.
    """
    return re.sub(r"[^0-9A-Fa-f]", "", f or "").upper()


def parse_status(status: str):
    """Return (ok, signing_fpr, primary_fpr, reason) from gpg --status-fd output."""
    bad = [t for t in ("BADSIG", "ERRSIG", "EXPKEYSIG", "REVKEYSIG", "NO_PUBKEY", "EXPSIG")
           if f"[GNUPG:] {t}" in status]
    if bad:
        return False, None, None, "signature rejected by gpg: " + ", ".join(bad)
    if "[GNUPG:] GOODSIG" not in status:
        return False, None, None, "no good signature"
    for line in status.splitlines():
        if line.startswith("[GNUPG:] VALIDSIG"):
            f = line.split()
            return True, f[2].upper(), f[-1].upper(), None
    return False, None, None, "no VALIDSIG status"


def parse_sums(text: str):
    """Parse SHA256SUMS, rejecting paths that would leave the bundle.

    Args:
        text: SHA256SUMS content.

    Returns:
        [(sha256, relative path)].

    Raises:
        ValueError: on a malformed line or an unsafe path.
    """
    entries = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        m = re.match(r"^([0-9a-f]{64}) [ *](.+)$", line)
        if not m:
            raise ValueError(f"SHA256SUMS line {n} malformed")
        rel = m.group(2)
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts or re.match(r"^[A-Za-z]:", rel) or "\\" in rel:
            raise ValueError(f"SHA256SUMS line {n}: unsafe path {rel!r}")
        entries.append((m.group(1), rel))
    return entries


def sha256_file(path: Path) -> str:
    """SHA-256 of a file.

    Args:
        path: File.

    Returns:
        Hex digest.
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_bundle(pubkey, fingerprint, assume_yes=False, bundle: Path = BUNDLE):
    """Verify the bundle signature, signer fingerprint and every file hash.

    Args:
        pubkey: Axara release public key file (obtained separately).
        fingerprint: Expected signer fingerprint (asked interactively when None).
        assume_yes: Accept the fingerprint without asking (only with --fingerprint).
        bundle: Bundle folder.

    Returns:
        The bundle manifest.

    Raises:
        SystemExit: when any check fails (nothing is installed).
    """
    sums, sig = bundle / "SHA256SUMS", bundle / "SHA256SUMS.asc"
    if not sums.exists() or not sig.exists():
        die("SHA256SUMS / SHA256SUMS.asc missing — this is not a complete signed bundle.")
    if not pubkey or not Path(pubkey).exists():
        die("--pubkey <axara-release-public-key.asc> is required (obtained separately from the bundle).")
    gpg = gpg_binary()
    home = tempfile.mkdtemp(prefix="axara-gpg-")
    try:
        subprocess.run([gpg, "--homedir", home, "--batch", "--quiet", "--import", str(pubkey)],
                       check=True, capture_output=True)
        res = subprocess.run([gpg, "--homedir", home, "--batch", "--status-fd", "1",
                              "--verify", str(sig), str(sums)], capture_output=True, text=True)
    finally:
        subprocess.run(["gpgconf", "--homedir", home, "--kill", "all"], capture_output=True) \
            if shutil.which("gpgconf") else None
        shutil.rmtree(home, ignore_errors=True)
    ok, signing_fpr, primary_fpr, reason = parse_status(res.stdout)
    if not ok:
        die(f"Signature verification FAILED: {reason}")
    grouped = " ".join(primary_fpr[i:i + 4] for i in range(0, len(primary_fpr), 4))
    if fingerprint:
        if norm_fpr(fingerprint) not in (primary_fpr, signing_fpr):
            die(f"Signer fingerprint {grouped} does NOT match the expected fingerprint. Do not install.")
    elif assume_yes or not sys.stdin.isatty():
        die("Non-interactive install requires --fingerprint (the value Axara gave you out-of-band).")
    else:
        say(f"Bundle signed by key: {grouped}")
        if input("Does this EXACTLY match the fingerprint Axara gave you? [y/N] ").strip().lower() != "y":
            die("Fingerprint not confirmed.")
    say(f"Signature OK (signer {grouped})")

    try:
        entries = parse_sums(sums.read_text(encoding="utf-8"))
    except ValueError as e:
        die(str(e))
    bad = []
    for digest, rel in entries:
        p = bundle / rel
        if not p.is_file():
            bad.append(f"missing: {rel}")
        elif sha256_file(p) != digest:
            bad.append(f"checksum mismatch: {rel}")
    if bad:
        die("Bundle integrity check FAILED:\n  " + "\n  ".join(bad[:20]))
    say(f"Integrity OK ({len(entries)} files)")
    return json.loads((bundle / "MANIFEST.json").read_text(encoding="utf-8"))


# ================================================================== helpers

def set_env(env_path: Path, key: str, value: str):
    """Set KEY=value in a .env file (added when missing).

    Args:
        env_path: .env file.
        key: Variable name.
        value: Value.
    """
    text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    pat = re.compile(rf"(?m)^{re.escape(key)}=.*$")
    line = f"{key}={value}"
    if pat.search(text):
        text = pat.sub(lambda _m: line, text, count=1)
    else:
        text = text + ("" if (not text or text.endswith("\n")) else "\n") + line + "\n"
    env_path.write_text(text, encoding="utf-8")


def restrict_env_file(path) -> bool:
    """.env holds DB_PASSWORD, SECRET_KEY and MASTER_ENCRYPTION_KEY in clear text (Docker Compose
    must read them), so only the owner may read it. Linux/macOS: mode 600. Windows: inheritance
    removed; full control for SYSTEM, Administrators and the user running this (so `docker compose`
    still works from a non-elevated terminal). Best effort: warns and returns False on failure."""
    path = str(path)
    if not os.path.exists(path):
        return False
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
            return True
        import subprocess
        who = subprocess.run(["whoami"], capture_output=True, text=True).stdout.strip()
        cmd = ["icacls", path, "/inheritance:r", "/grant:r", "*S-1-5-18:(F)", "*S-1-5-32-544:(F)"]
        if who:
            cmd.append(f"{who}:(F)")
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise OSError((r.stdout or r.stderr).strip())
        return True
    except Exception as e:                                 # never block an install on this
        print(f"  WARNING: could not restrict access to {path}: {e}")
        return False


def get_env(env_path: Path, key: str, default=None):
    """Read a value from a .env file.

    Args:
        env_path: .env file.
        key: Variable name.
        default: Returned when missing or empty.

    Returns:
        The value or default.
    """
    if env_path.exists():
        m = re.search(rf"(?m)^{re.escape(key)}=(.*)$", env_path.read_text(encoding="utf-8"))
        if m and m.group(1).strip():
            return m.group(1).strip()
    return default


def safe_extract(archive: Path, dest: Path):
    """Extract a tarball, refusing absolute paths, '..', links and special files."""
    dest = dest.resolve()
    with tarfile.open(archive) as tar:
        members = []
        for m in tar.getmembers():
            p = PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError(f"unsafe path in archive: {m.name}")
            if not (m.isfile() or m.isdir()):
                raise ValueError(f"refusing link/special member: {m.name}")
            if not (dest / m.name).resolve().is_relative_to(dest):
                raise ValueError(f"path escapes destination: {m.name}")
            members.append(m)
        kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
        tar.extractall(dest, members=members, **kw)


def copy_tree_preserving(src: Path, dst: Path, rel_root: str):
    """Overlay src onto dst, but never overwrite customer-owned paths in PRESERVE."""
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        rel = f"{rel_root}/{item.name}" if rel_root else item.name
        target = dst / item.name
        if rel in PRESERVE and target.exists():
            say(f"  keeping existing {rel}")
            continue
        if item.is_dir():
            copy_tree_preserving(item, target, rel)
        else:
            shutil.copy2(item, target)


def compose(args, cwd: Path, **kw):
    """Run docker compose in a folder.

    Args:
        args: Compose arguments.
        cwd: Folder with the compose files.
        **kw: subprocess.run options.

    Returns:
        CompletedProcess.
    """
    return run(["docker", "compose", *args], cwd=cwd, **kw)


def check_docker(min_version="2.24.0"):
    """Exit unless Docker and Docker Compose v2 (minimum version) are available.

    Args:
        min_version: Minimum Compose version.
    """
    if not shutil.which("docker"):
        die("Docker is not installed or not on PATH.")
    try:
        v = subprocess.run(["docker", "compose", "version", "--short"], check=True,
                           capture_output=True, text=True).stdout.strip().lstrip("v")
    except subprocess.CalledProcessError:
        die("Docker Compose v2 is required.")
    have = tuple(int(x) for x in re.findall(r"\d+", v)[:3])
    need = tuple(int(x) for x in min_version.split("."))
    if have < need:
        die(f"Docker Compose {min_version}+ required (found {v}).")


# Revisions of the pre-3.2 migration chain. 3.2 starts from a new schema baseline with no
# upgrade path, so an installation still on one of these is refused before anything changes.
LEGACY_DB_REVISIONS = {
    "f746779f978d", "a1b2c3d4e5f6", "b2c3d4e5f6a7", "c3d4e5f6a7b8", "d4e5f6a7b8c9",
    "e5f6a7b8c9d0", "f6a7b8c9d0e1", "a7b8c9d0e1f2", "b8c9d0e1f2a3", "c9d0e1f2a3b4",
    "d0e1f2a3b4c5", "e1f2a3b4c5d6",
}


def refuse_legacy_database(srv: Path, user: str, version: str):
    """Stop the upgrade when the running database predates the current schema baseline.

    Args:
        srv: monitoring-server folder of the installation.
        user: Database user.
        version: Version being installed (for the message).
    """
    r = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", user, "-d",
                        "monitoring", "-tAc",
                        "SELECT version_num FROM alembic_version"],
                       cwd=srv, capture_output=True, text=True)       # no table yet: query fails, nothing found
    found = sorted(set(r.stdout.split()) & LEGACY_DB_REVISIONS) if r.returncode == 0 else []
    if found:
        die(f"This installation's database was created before the current schema baseline (revision "
            f"{', '.join(found)}). Axara AIOps {version} uses a new database schema and cannot "
            f"upgrade it. Nothing was changed. Back up what you need, then install {version} into "
            f"a new, empty folder.")


def wait_postgres(srv: Path, user: str, tries=60):
    """Wait until the Postgres container accepts connections (exits on timeout).

    Args:
        srv: monitoring-server folder.
        user: Database user.
        tries: Attempts, 2 seconds apart.
    """
    import time
    for _ in range(tries):
        r = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "pg_isready", "-U", user],
                           cwd=srv, capture_output=True)
        if r.returncode == 0:
            return
        time.sleep(2)
    die("Timed out waiting for Postgres.")


CERT_CODE = r'''
import datetime, os, sys
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
host = sys.argv[1]
extra = [n for n in sys.argv[2:] if n and n != host]
key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
now = datetime.datetime.now(datetime.timezone.utc)
names = [host] + extra + ["localhost", "monitoring-server"]
san = x509.SubjectAlternativeName([x509.DNSName(n) for n in dict.fromkeys(names)])
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=825)).add_extension(san, critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256()))
with open("/certs/server.key", "wb") as f:
    f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                              serialization.NoEncryption()))
os.chmod("/certs/server.key", 0o600)
with open("/certs/server.crt", "wb") as f:
    f.write(cert.public_bytes(serialization.Encoding.PEM))
'''


def host_names(explicit=None):
    """Lower-case host names for this server: the --hostname given (if any), the computer
    name and its fully-qualified DNS name. DNS names are case-insensitive; lower case is
    the convention for certificates and records."""
    import platform
    import socket
    names = []
    for n in (explicit, platform.node(), socket.getfqdn()):
        n = (n or "").strip().lower().rstrip(".")
        if n and n not in names and n != "localhost" and not n.startswith("localhost."):
            names.append(n)
    return names or ["localhost"]


# ================================================================== licence

def show_licence(target: Path):
    """Point to the AGPL licence (nothing to accept: the AGPL is a free-software licence).

    Args:
        target: Install folder (for the message only).
    """
    lic = BUNDLE / "LICENSE"
    if not lic.exists():
        die("LICENSE is missing from the bundle - do not install.")
    say(f"Axara AIOps Community is free software under the GNU AGPL v3 or later ({lic}). If you "
        "modify it and offer it to others over a network, the AGPL requires you to offer them the "
        "source code.")


# ================================================================== server

def install_server(a):
    """Install or upgrade the central server (see the module docstring for the steps).

    Args:
        a: Parsed command-line arguments.
    """
    manifest = verify_bundle(a.pubkey, a.fingerprint, a.yes)
    version = manifest["version"]
    check_docker(manifest.get("compose_min_version", "2.24.0"))
    target = Path(a.target).resolve()
    srv = target / "monitoring-server"
    env = srv / ".env"
    upgrade = env.exists()
    say(f"{'UPGRADE' if upgrade else 'FRESH INSTALL'} of Axara AIOps Community {version} into {target}")
    if not upgrade and target.exists():
        foreign = sorted(p.name for p in target.iterdir() if p.name not in OWN_TOP_LEVEL)
        if foreign and not a.force:
            die(f"{target} already contains other files ({', '.join(foreign[:6])}"
                f"{' ...' if len(foreign) > 6 else ''}). Install into an empty folder, "
                f"or pass --force to install alongside them.")
    show_licence(target)
    if upgrade and not get_env(env, "DB_PASSWORD"):
        die(f"DB_PASSWORD is not set in {env}. Set it to the existing database password, then re-run.")

    if upgrade:
        user = get_env(env, "DB_USER", "monitoring")
        running = subprocess.run(["docker", "compose", "ps", "-q", "postgres"], cwd=srv,
                                 capture_output=True, text=True).stdout.strip()
        if not running:            # started to check the schema version and take the backup
            compose(["up", "-d", "postgres"], cwd=srv)
            wait_postgres(srv, user)
        refuse_legacy_database(srv, user, version)
        bdir = target / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        dump = bdir / f"pre-upgrade-{dt.datetime.now():%Y%m%d-%H%M%S}.dump"
        say(f"Backing up database -> {dump}")
        with open(dump, "wb") as f:
            run(["docker", "compose", "exec", "-T", "postgres", "pg_dump", "-U", user,
                 "-d", "monitoring", "--format=custom"], cwd=srv, stdout=f)
        compose(["down"], cwd=srv)

    if upgrade:
        remove_legacy_source(srv)
    say("Copying application files")
    # The agent is installed separately (`install agent`) on each monitored host - including
    # this one, if wanted - so a server install does not copy monitoring-agent/.
    for item in (BUNDLE / "app").iterdir():
        if item.name == "monitoring-agent":
            continue
        if item.is_dir():
            copy_tree_preserving(item, target / item.name, item.name)
        else:
            shutil.copy2(item, target / item.name)
    if os.name != "nt":
        for sh in [target / "bootstrap.sh", srv / "server.sh", target / "monitoring-agent" / "agent.sh"]:
            if sh.exists():
                sh.chmod(0o755)

    for img in manifest.get("images", []):
        say(f"Loading image {img['ref']}")
        run(["docker", "load", "-i", str(BUNDLE / img["file"])])

    if manifest.get("model"):
        say(f"Importing model {manifest['model']['ref']}")
        safe_extract(BUNDLE / manifest["model"]["file"], srv / "data" / "ollama" / "models")

    if not env.exists() and (srv / ".env.example").exists():
        shutil.copyfile(srv / ".env.example", env)
    set_env(env, "AXARA_VERSION", version)
    if manifest.get("model"):
        set_env(env, "LLM_MODEL", manifest["model"]["ref"])
    if a.expose_dev_ports:
        say("WARNING: --expose-dev-ports: Postgres/ChromaDB/Ollama ports stay published")
    # Always pin COMPOSE_FILE so a stray docker-compose.override.yml (dev source mounts) is never
    # auto-loaded in production.
    files = ["docker-compose.yml"]
    if not a.expose_dev_ports:
        files.append("docker-compose.hardened.yml")
    for need in files:
        if not (srv / need).exists():
            die(f"{need} is missing from this bundle")
    set_env(env, "COMPOSE_PATH_SEPARATOR", ",")
    set_env(env, "COMPOSE_FILE", ",".join(files))

    certs = srv / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    if not (certs / "server.crt").exists():
        names = host_names(a.hostname)
        say(f"No TLS certificate supplied — generating a self-signed one for {', '.join(names)}. "
            f"Replace certs/server.crt and server.key with CA-issued ones for production.")
        run(["docker", "run", "--rm", "-i", "-v", f"{certs}:/certs", "--entrypoint", "python",
             f"axara/monitoring-server:{version}", "-", *names], input=CERT_CODE.encode())

    if upgrade:
        user = get_env(env, "DB_USER", "monitoring")
        compose(["up", "-d", "postgres"], cwd=srv)
        wait_postgres(srv, user)
        compose(["run", "--rm", "monitoring-server", "python", "manage.py", "migrate"], cwd=srv)
        compose(["up", "-d"], cwd=srv)
    else:
        say("Running first-time bootstrap (secrets, migrations, admin account)")
        if os.name == "nt":
            run(["cmd", "/c", str(target / "bootstrap.bat")], cwd=target)
        else:
            run(["bash", str(target / "bootstrap.sh")], cwd=target)
    if restrict_env_file(env):
        say(".env access restricted (it holds the database password and encryption keys in clear text)")
    compose(["ps"], cwd=srv)
    say(f"Done. Axara AIOps Community {version} is running from {srv}")


# ================================================================== agent

def install_agent(a):
    """Install the compiled agent on this host (no Python or Docker needed by the agent itself).
    Hosts without Python can instead copy agent/axara-agent-<ver>-<os>-x64.* from the bundle,
    extract it, and run `axara-agent install ...` (see README-OFFLINE.md)."""
    manifest = verify_bundle(a.pubkey, a.fingerprint, a.yes)
    target = Path(a.target).resolve()
    show_licence(target)
    arch = platform.machine().lower()
    if arch not in ("x86_64", "amd64", "x64"):
        die(f"The agent is built for 64-bit Intel/AMD hosts (this host: {platform.machine()}).")
    os_name = "windows" if os.name == "nt" else ("linux" if sys.platform.startswith("linux") else None)
    if not os_name:
        die(f"No agent package for {sys.platform}.")
    pkgs = manifest.get("agent_packages") or []
    agent_pkg = next((p for p in pkgs if p["os"] == os_name and p["kind"] == "agent"), None)
    browser_pkg = next((p for p in pkgs if p["os"] == os_name and p["kind"] == "chromium"), None)
    if not agent_pkg:
        die(f"This bundle has no {os_name} agent package.")
    agent_dir = target / "axara-agent"
    exe = agent_dir / ("axara-agent.exe" if os_name == "windows" else "axara-agent")
    if exe.exists():                                     # upgrade: stop the running service first
        say("Existing agent found - stopping its service for the upgrade")
        stop = (["sc.exe", "stop", "AxaraAgent"] if os_name == "windows"
                else ["systemctl", "stop", "axara-agent"])
        subprocess.run(stop, capture_output=True)
        time.sleep(3)
    target.mkdir(parents=True, exist_ok=True)
    say(f"Extracting {agent_pkg['file']} into {target}")
    _extract_any(BUNDLE / agent_pkg["file"], target)     # config/ only has templates: settings are kept
    cmd = [str(exe), "install", "--accept-eula"]
    url = a.server_url or _existing_server_url(agent_dir)
    if not url:
        die("--server-url is required (e.g. https://monitoring.corp.local:9090)")
    cmd += ["--server-url", url]
    if a.server_ca:
        cmd += ["--server-ca", str(Path(a.server_ca).resolve())]
    if a.with_browser:
        if not browser_pkg:
            die("This bundle has no Chromium package for browser monitors.")
        bdir = target / f"chromium-{os_name}-x64"
        if bdir.exists():
            shutil.rmtree(bdir)
        _extract_any(BUNDLE / browser_pkg["file"], target)
        cmd += ["--with-browser", str(bdir)]
    if a.app_name:
        cmd += ["--app-name", a.app_name]
    if a.environment:
        cmd += ["--environment", a.environment]
    if a.no_service:
        cmd.append("--no-service")
    env = dict(os.environ)
    if a.enrol_token_file or a.enrol_token:          # passed in the environment: never echoed or in argv
        if a.enrol_token_file:
            tf = Path(a.enrol_token_file)
            if not tf.is_file():
                die(f"--enrol-token-file {tf}: file not found")
            env["AXARA_ENROL_TOKEN"] = tf.read_text(encoding="utf-8").strip()
        else:
            env["AXARA_ENROL_TOKEN"] = a.enrol_token.strip()
    run(cmd, env=env)
    if a.with_browser:
        shutil.rmtree(target / f"chromium-{os_name}-x64", ignore_errors=True)
    say(f"Agent installed in {agent_dir}. Check it with: {exe} status")


def uninstall_server(a):
    """Stop and remove the server containers and network. Data (database, models, incident
    memory), certificates, .env and backups stay, so installing again continues where it left
    off."""
    target = Path(a.target).resolve()
    srv = target / "monitoring-server"
    if not (srv / "docker-compose.yml").is_file() or not (srv / ".env").is_file():
        die(f"No Axara AIOps server installation found in {target}.")
    check_docker()
    if not a.yes:
        say(f"This stops Axara AIOps and removes its containers from {target}"
            f"{' and its Docker images' if a.remove_images else ''}. Your data is kept.")
        if input(f"Type the install folder ({target}) to continue: ").strip().rstrip("\\/") != str(target):
            die("Not confirmed - nothing was changed.")
    images = []
    if a.remove_images:
        images = subprocess.run(["docker", "compose", "config", "--images"], cwd=srv, capture_output=True,
                                text=True).stdout.split()
    compose(["down", "--remove-orphans"], cwd=srv)
    for img in sorted(set(images)):
        subprocess.run(["docker", "image", "rm", img], capture_output=True)
        say(f"Removed image {img}")
    say(f"Axara AIOps server stopped and removed. Kept in {target}: data/, certs/, backups/ and .env - "
        "install again into the same folder to continue with them, or delete the folder for a "
        "completely fresh install (a new database).")


def uninstall_agent(a):
    """Uninstall the agent: deregister it from the server and delete its folder.

    Args:
        a: Parsed command-line arguments (target, force, yes).
    """
    target = Path(a.target).resolve()
    agent_dir = target / "axara-agent" if (target / "axara-agent").is_dir() else target
    exe = agent_dir / ("axara-agent.exe" if os.name == "nt" else "axara-agent")
    if not exe.is_file():
        die(f"No Axara agent found in {target}.")
    cmd = [str(exe), "uninstall", "--purge"] + (["--force"] if a.force else []) + (["--yes"] if a.yes else [])
    os.chdir(target.parent)                             # do not hold the folder that is deleted
    run(cmd)


def _existing_server_url(agent_dir: Path):
    """Server URL from an installed agent's bootstrap.yaml.

    Args:
        agent_dir: Agent folder.

    Returns:
        The URL, or None when absent or still the example.
    """
    boot = agent_dir / "config" / "bootstrap.yaml"
    if not boot.exists():
        return None
    m = re.search(r'(?m)^\s+url:\s*"?(https://[^"\s#]+)', boot.read_text(encoding="utf-8"))
    return m.group(1) if m and "example.com" not in m.group(1) else None


def _extract_any(archive: Path, dest: Path):
    """Extract a .zip or tar archive safely.

    Args:
        archive: Archive file.
        dest: Destination folder.
    """
    if archive.suffix == ".zip":
        safe_extract_zip(archive, dest)
    else:
        safe_extract(archive, dest)


def safe_extract_zip(archive: Path, dest: Path):
    """Extract a zip, refusing absolute paths and '..'."""
    import zipfile
    dest = dest.resolve()
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            p = PurePosixPath(info.filename.replace("\\", "/"))
            if p.is_absolute() or ".." in p.parts or ":" in info.filename:
                raise ValueError(f"unsafe path in archive: {info.filename}")
            if not (dest / p).resolve().is_relative_to(dest):
                raise ValueError(f"path escapes destination: {info.filename}")
        z.extractall(dest)


# ================================================================== CLI

def main(argv=None):
    """Command-line entry point.

    Args:
        argv: Arguments (sys.argv[1:] when None).

    Returns:
        Exit status.
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("uninstall", help="remove the server containers or an agent")
    u.add_argument("component", choices=("server", "agent"))
    u.add_argument("--target", required=True, help="install directory")
    u.add_argument("--remove-images", action="store_true", help="server: also remove the Docker images")
    u.add_argument("--force", action="store_true",
                   help="agent: continue when the server cannot be reached (then remove it in the dashboard)")
    u.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    for name in ("verify", "server", "agent"):
        p = sub.add_parser(name)
        p.add_argument("--pubkey", required=True, help="Axara Community release public key (.asc), supplied separately")
        p.add_argument("--fingerprint", help="expected signer fingerprint (from Axara, out-of-band)")
        p.add_argument("--yes", action="store_true", help="non-interactive (requires --fingerprint)")
        if name in ("server", "agent"):
            p.add_argument("--target", required=True, help="install directory")
        if name == "agent":
            p.add_argument("--server-url", help="central server URL, e.g. https://monitoring.corp.local:9090 "
                                                "(required for a first install)")
            p.add_argument("--server-ca", help="server certificate or CA bundle the agent must trust "
                                               "(enables TLS verification)")
            p.add_argument("--with-browser", action="store_true",
                           help="also install Chromium for browser (synthetic journey) monitors")
            p.add_argument("--app-name", help="application name used at first registration")
            p.add_argument("--environment", help="production / staging / dev")
            p.add_argument("--no-service", action="store_true",
                           help="do not register the agent as a service (start it yourself)")
            p.add_argument("--enrol-token-file", help="file holding the enrolment token from the dashboard "
                                                      "(Agent enrolment); needed for a first install")
            p.add_argument("--enrol-token", help="the enrolment token itself (stays in shell history: "
                                                 "prefer --enrol-token-file)")
        if name == "server":
            p.add_argument("--hostname", help="hostname for a generated self-signed certificate")
            p.add_argument("--force", action="store_true",
                           help="fresh install into a folder that already contains other files")
            p.add_argument("--expose-dev-ports", action="store_true",
                           help="do NOT apply the hardened overlay (development only)")
    a = ap.parse_args(argv)
    if a.cmd == "uninstall":
        return uninstall_server(a) if a.component == "server" else uninstall_agent(a)
    if a.cmd == "verify":
        m = verify_bundle(a.pubkey, a.fingerprint, a.yes)
        say(f"Bundle Axara AIOps Community {m['version']} verified — safe to install.")
    elif a.cmd == "server":
        install_server(a)
    else:
        install_agent(a)


if __name__ == "__main__":
    main()
