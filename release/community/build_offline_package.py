#!/usr/bin/env python3
# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Build a GPG-signed offline installation bundle for the Axara AIOps Community edition.

Run once per release on a build machine WITH internet access, Docker and GnuPG:

    python release/community/build_offline_package.py --version 2.1.0 --sign-key community@axara.example --archive

Sign with the Community release key, never the Enterprise one (one key per edition). The
bundle is licensed under the AGPL (LICENSE inside it): no EULA and no licence file.

The agent is compiled for Windows and Linux x86-64 (agent_build/build_agent.py): customers need no
Python on agent hosts. The Windows agent must be built on Windows; the Linux agent is built in Docker.

Outputs (in --out, default ./dist):
  axara-aiops-community-<version>/            the bundle (see README-OFFLINE.md inside)
  axara-aiops-community-<version>.tar[.asc]   single-file transfer archive + signature (--archive)
  axara-community-release-public-key.asc      public key — distribute SEPARATELY from the bundle
and prints the signing-key fingerprint. Publish that fingerprint out-of-band
(contract, support portal, phone) — the customer confirms it at install time.
Shipping the key inside the bundle would let an attacker swap key and contents together.

Never included: .env, data/, logs/, certs (private keys), virtualenvs, .git,
node_modules, per-server generated monitors.yaml, agent identity files, dev-only scripts.
"""
import argparse
import datetime as dt
import gzip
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent        # release/community/ -> repository
SERVER = ROOT / "monitoring-server"
AGENT = ROOT / "monitoring-agent"
RELEASE = ROOT / "release"
HERE = Path(__file__).resolve().parent                      # the Community installer files
BUNDLE_PREFIX = "axara-aiops-community"

EXCLUDE_DIR_NAMES = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "data", "logs",
                     "uploads", "dist", "backups", "certs", ".pytest_cache", ".idea", ".vscode",
                     "queue", "videos", "ms-playwright"}
EXCLUDE_FILE_NAMES = {".env", "agent_config.yaml", "monitors.yaml", ".DS_Store", "Thumbs.db",
                      # dev-only helpers: hard-coded sample password / autogenerate migrations /
                      # destructive cleanup lines — never ship to customers
                      "admin_user.bat", "dbupg.bat", "build.bat", "implementation_status.md"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".log", ".bak", ".swp")
UUID_DIR = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
APP_TOP_LEVEL = ["bootstrap.sh", "bootstrap.bat", "monitoring-server", "docs"]

# Slim bundle: the server and dashboard run from the signed images, so their source is NEVER
# shipped. Only what the host needs to run compose and the bootstrap is copied (allowlist).
SERVER_ALLOWLIST = ["docker-compose.yml", "docker-compose.hardened.yml",
                    "ensure_env.py", "server.sh", "server.bat", ".env.example", "branding"]
# Licence and notices, at the bundle's top level.
NOTICES = ["LICENSE", "THIRD_PARTY_NOTICES.md", "README.md"]
# The agent ships compiled (agent/ in the bundle); its source never ships.
AGENT_OSES = ("windows", "linux")


def log(msg):
    """Print a build message."""
    print(f"[build] {msg}", flush=True)


def run(cmd, **kw):
    """Run a command, echoing it first; raises CalledProcessError on failure."""
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, check=True, **kw)


def sha256_file(path: Path) -> str:
    """SHA-256 of a file, read in 1 MiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(ref: str) -> str:
    """A file-name-safe version of an image reference."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", ref)


# ------------------------------------------------------------------ app source

def _ignore(dirpath, names):
    """shutil.copytree ignore function: drop build output, caches and per-install folders."""
    out = set()
    for n in names:
        p = Path(dirpath) / n
        if p.is_dir():
            if n in EXCLUDE_DIR_NAMES or (Path(dirpath).name == "config" and UUID_DIR.match(n)):
                out.add(n)
        elif n in EXCLUDE_FILE_NAMES or n.endswith(EXCLUDE_SUFFIXES):
            out.add(n)
    return out


def _copy_item(src: Path, dst: Path):
    """Copy a file or folder into the bundle (folders with the ignore rules)."""
    if src.is_dir():
        shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def copy_app(dest: Path, root: Path = ROOT):
    """Copy the files the installed server needs into the bundle's app folder.

    Args:
        dest: Bundle app folder.
        root: Repository root.
    """
    dest.mkdir(parents=True, exist_ok=True)
    for item in ("bootstrap.sh", "bootstrap.bat"):
        if (root / item).exists():
            shutil.copy2(root / item, dest / item)

    srv_src, srv_dst = root / "monitoring-server", dest / "monitoring-server"
    for item in SERVER_ALLOWLIST:
        if (srv_src / item).exists():
            _copy_item(srv_src / item, srv_dst / item)
        else:
            log(f"  (skip missing monitoring-server/{item})")
    certs = srv_dst / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    (certs / "README.txt").write_text(
        "Place server.crt / server.key here (CA-signed recommended).\n"
        "If absent, the installer generates a self-signed certificate.\n", encoding="utf-8")

    # The agent is shipped compiled (agent/ packages), never as source.

    leaked = [p for p in srv_dst.rglob("*.py") if p.name != "ensure_env.py"]
    if leaked:
        raise SystemExit(f"Refusing to build: server source would be shipped: {leaked[:5]}")
    if (dest / "monitoring-agent").exists():
        raise SystemExit("Refusing to build: agent source would be shipped")


def lay_out_bundle(bundle: Path, root: Path = ROOT):
    """Copy the app files, the installer and the licence into a new bundle folder (everything but
    the images, model and agents).

    Args:
        bundle: Bundle folder.
        root: Repository root.
    """
    copy_app(bundle / "app", root=root)
    for f in ("install_offline.py", "install.sh", "install.bat", "README-OFFLINE.md"):
        shutil.copy2(root / "release" / "community" / f, bundle / f)
    if not (root / "LICENSE").exists():
        raise SystemExit(f"{root / 'LICENSE'} is missing - the bundle must carry the AGPL licence")
    for f in NOTICES:
        if (root / f).exists():
            shutil.copy2(root / f, bundle / f)


# ------------------------------------------------------------------ images

def list_images(version: str):
    """Images of the compose stack.

    Args:
        version: Release version (AXARA_VERSION).

    Returns:
        Image references.
    """
    env = {**os.environ, "AXARA_VERSION": version}
    out = subprocess.run(["docker", "compose", "config", "--images"], cwd=SERVER, env=env,
                         check=True, capture_output=True, text=True).stdout
    return sorted({l.strip() for l in out.splitlines() if l.strip()})


def build_and_save_images(bundle: Path, version: str):
    """Build the server and dashboard images and save every stack image as a tar.

    Args:
        bundle: Bundle folder.
        version: Release version.

    Returns:
        Manifest entries (reference, image id, file).
    """
    # The Community server image (monitoring-server/Dockerfile), never the Enterprise one.
    env = {**os.environ, "AXARA_VERSION": version, "AXARA_SERVER_DOCKERFILE": "Dockerfile"}
    run(["docker", "compose", "build", "monitoring-server", "dashboard"], cwd=SERVER, env=env)
    refs = list_images(version)
    images_dir = bundle / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for ref in refs:
        if not ref.startswith("axara/"):
            run(["docker", "pull", ref])
        image_id = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", ref],
                                  check=True, capture_output=True, text=True).stdout.strip()
        target = images_dir / f"{safe_name(ref)}.tar.gz"
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "image.tar"
            run(["docker", "save", "-o", str(raw), ref])
            with open(raw, "rb") as fin, gzip.open(target, "wb", compresslevel=6) as fout:
                shutil.copyfileobj(fin, fout, length=1 << 20)
        manifest.append({"ref": ref, "id": image_id, "file": f"images/{target.name}"})
        log(f"  saved {ref} -> {target.name} ({target.stat().st_size // (1 << 20)} MiB)")
    return manifest


# ------------------------------------------------------------------ model

def manifest_path(models_dir: Path, ref: str) -> Path:
    """Path of an Ollama model's manifest inside a models folder."""
    name, tag = (ref.rsplit(":", 1) if ":" in ref.split("/")[-1] else (ref, "latest"))
    parts = name.split("/")
    if len(parts) == 1:
        host, ns, model = "registry.ollama.ai", "library", parts[0]
    elif len(parts) == 2:
        host, (ns, model) = "registry.ollama.ai", parts
    else:
        host, ns, model = parts[0], "/".join(parts[1:-1]), parts[-1]
    return models_dir / "manifests" / host / ns / model / tag


def blob_path(models_dir: Path, digest: str) -> Path:
    """Path of an Ollama blob by digest.

    Raises:
        FileNotFoundError: when the blob is missing.
    """
    for cand in (digest.replace(":", "-"), digest):
        p = models_dir / "blobs" / cand
        if p.exists():
            return p
    raise FileNotFoundError(f"blob {digest} missing under {models_dir / 'blobs'}")


def export_model(models_dir: Path, ref: str, out_file: Path) -> dict:
    """Export an Ollama model (manifest and blobs) to a tar for offline install.

    Args:
        models_dir: Ollama models folder.
        ref: Model reference (e.g. gemma4:26b).
        out_file: Tar to write.

    Returns:
        Manifest entry for the model.
    """
    mpath = manifest_path(models_dir, ref)
    if not mpath.exists():
        raise SystemExit(f"Model manifest not found for {ref!r}: {mpath}\n"
                         f"Pull the model on the build machine first (ollama pull {ref}).")
    m = json.loads(mpath.read_text(encoding="utf-8"))
    digests = [m["config"]["digest"]] + [l["digest"] for l in m.get("layers", [])]
    out_file.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with tarfile.open(out_file, "w:gz", compresslevel=1) as tar:   # weights are incompressible
        tar.add(mpath, arcname=mpath.relative_to(models_dir).as_posix())
        for d in digests:
            b = blob_path(models_dir, d)
            total += b.stat().st_size
            tar.add(b, arcname=b.relative_to(models_dir).as_posix())
    log(f"  model {ref}: {len(digests)} blob(s), {total // (1 << 20)} MiB")
    return {"ref": ref, "file": f"model/{out_file.name}", "blobs": len(digests)}


def _model_complete(models_dir: Path, ref: str) -> bool:
    """True if the manifest AND every blob it references are present (catches interrupted pulls)."""
    mp = manifest_path(models_dir, ref)
    if not mp.exists():
        return False
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
        for d in [m["config"]["digest"]] + [l["digest"] for l in m.get("layers", [])]:
            blob_path(models_dir, d)
        return True
    except (FileNotFoundError, KeyError, ValueError):
        return False


def _ollama_image() -> str:
    """The Ollama image of the compose stack."""
    r = subprocess.run(["docker", "compose", "config", "--images"], cwd=SERVER, capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.strip().startswith(("ollama/ollama", "docker.io/ollama/ollama")):
            return line.strip()
    return "ollama/ollama:latest"


def pull_model(models_dir: Path, ref: str):
    """Pull `ref` into models_dir with a throwaway Ollama container (same layout the server uses)."""
    if not shutil.which("docker"):
        raise SystemExit(f"Model {ref!r} is not present and Docker is not available to pull it.\n"
                         f"Either install Docker, or run 'ollama pull {ref}' and pass "
                         f"--ollama-models-dir <your Ollama models folder>.")
    models_dir.mkdir(parents=True, exist_ok=True)
    name = f"axara-build-ollama-{os.getpid()}"
    run(["docker", "run", "-d", "--rm", "--name", name,
         "-v", f"{models_dir.resolve()}:/root/.ollama/models", _ollama_image()], stdout=subprocess.DEVNULL)
    try:
        for _ in range(60):                       # wait for 'ollama serve' inside the container
            if subprocess.run(["docker", "exec", name, "ollama", "list"], capture_output=True).returncode == 0:
                break
            time.sleep(2)
        else:
            raise SystemExit("Temporary Ollama container did not become ready within 120 s.")
        run(["docker", "exec", name, "ollama", "pull", ref])
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


def ensure_model(a) -> Path:
    """Locate the model on the build machine, pulling it if absent. Returns the models dir to export from.
    Without --ollama-models-dir, checks the dev stack folder, then $OLLAMA_MODELS, then the native
    Ollama folder (~/.ollama/models); a missing model is pulled into the dev stack folder."""
    if a.ollama_models_dir:
        cands = [Path(a.ollama_models_dir)]
    else:
        cands = [SERVER / "data" / "ollama" / "models"]
        if os.getenv("OLLAMA_MODELS"):
            cands.append(Path(os.environ["OLLAMA_MODELS"]))
        cands.append(Path.home() / ".ollama" / "models")
    for c in cands:
        if _model_complete(c, a.model):
            log(f"model {a.model} found in {c}")
            return c
    target = cands[0]
    log(f"model {a.model} not found (checked: {', '.join(str(c) for c in cands)}) - pulling into {target}")
    pull_model(target, a.model)
    if not _model_complete(target, a.model):
        raise SystemExit(f"Pull finished but {a.model!r} is incomplete under {target}.")
    return target


# ------------------------------------------------------------------ compiled agent

def build_agent_packages(bundle: Path, version: str, oses, browser: bool):
    """Compiled agent per OS (no Python needed on customer hosts) + optional Chromium packages.
    Windows is compiled natively (build on Windows); Linux in Docker. See agent_build/build_agent.py."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_agent", RELEASE / "agent_build" / "build_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = bundle / "agent"
    for target_os in oses:
        log(f"compiling the {target_os} agent (several minutes)")
        mod.build(target_os, version, out, browser=browser)      # Community: no extensions, AGPL (no EULA)
    # Every file must be named exactly as the installer expects, so a naming slip fails the
    # build instead of producing a bundle with a mislabelled package.
    expected = re.compile(rf"^(?:axara-agent-{re.escape(version)}|chromium)-(windows|linux)-x64\.(zip|tar\.gz)$")
    packages = []
    for f in sorted(out.iterdir()):
        m = expected.match(f.name)
        if not m:
            raise SystemExit(f"Unexpected file in the agent packages: {f.name} "
                             f"(expected axara-agent-{version}-<windows|linux>-x64.* or chromium-<os>-x64.*)")
        os_name, ext = m.groups()
        if (os_name == "windows") != (ext == "zip"):
            raise SystemExit(f"{f.name}: Windows packages must be .zip and Linux packages .tar.gz")
        packages.append({"file": f"agent/{f.name}", "os": os_name,
                         "kind": "chromium" if f.name.startswith("chromium-") else "agent",
                         "sha256": sha256_file(f)})
    for os_name in oses:
        if not any(p["kind"] == "agent" and p["os"] == os_name for p in packages):
            raise SystemExit(f"No {os_name} agent package was produced")
    return packages


# ------------------------------------------------------------------ signing

def normalise_scripts(bundle: Path):
    """Shell scripts must have LF line endings to run on Linux, whatever OS built the bundle."""
    for p in bundle.rglob("*.sh"):
        data = p.read_bytes()
        if b"\r\n" in data:
            p.write_bytes(data.replace(b"\r\n", b"\n"))


def _tar_modes(ti: tarfile.TarInfo) -> tarfile.TarInfo:
    """Unix permissions in the transfer archive. A bundle built on Windows has no executable
    bits, so shell scripts and directories are set explicitly."""
    if ti.isdir() or ti.name.endswith(".sh"):
        ti.mode = 0o755
    elif ti.isfile():
        ti.mode = 0o644
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    return ti


def write_sums(bundle: Path):
    """Write SHA256SUMS for every bundle file (LF line endings)."""
    lines = []
    for p in sorted(bundle.rglob("*")):
        if p.is_file() and p.name not in ("SHA256SUMS", "SHA256SUMS.asc"):
            lines.append(f"{sha256_file(p)}  {p.relative_to(bundle).as_posix()}")
    # LF line endings on every OS, so `sha256sum -c` works on Linux for bundles built on Windows.
    (bundle / "SHA256SUMS").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return len(lines)


GPG = "gpg"   # resolved by preflight()


def _find_gpg():
    """The gpg executable (PATH, or the usual Windows install folders), or None."""
    g = shutil.which("gpg") or shutil.which("gpg2")
    if not g and os.name == "nt":
        for c in (r"C:\Program Files (x86)\GnuPG\bin\gpg.exe", r"C:\Program Files\GnuPG\bin\gpg.exe"):
            if os.path.exists(c):
                return c
    return g


def preflight(a):
    """Check build-machine prerequisites before any long-running work; report all problems at once."""
    global GPG
    problems = []
    g = _find_gpg()
    if g:
        GPG = g
    else:
        problems.append("GnuPG not found. Windows: install Gpg4win (https://gpg4win.org) and open a new "
                        "terminal; Linux: install the 'gnupg' package; macOS: brew install gnupg.")
    if not a.skip_images:
        if not shutil.which("docker"):
            problems.append("Docker not found (needed to build and save images). Install Docker Desktop / "
                            "Docker Engine, or pass --skip-images.")
        else:
            r = subprocess.run(["docker", "compose", "version", "--short"], capture_output=True, text=True)
            v = r.stdout.strip().lstrip("v")
            have = tuple(int(x) for x in re.findall(r"\d+", v)[:3])
            if r.returncode != 0 or not have:
                problems.append("Docker Compose v2 not available ('docker compose version' failed).")
            elif have < (2, 24, 0):
                problems.append(f"Docker Compose 2.24+ required (found {v}).")
            if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
                problems.append("Docker is installed but the daemon is not reachable - start Docker Desktop.")
    if not a.skip_agent and subprocess.run([sys.executable, "-m", "pip", "--version"],
                                                  capture_output=True).returncode != 0:
        problems.append(f"pip is not available for {sys.executable} (needed to build the agent).")
    if not a.skip_agent:
        bad = [o for o in a.agent_os if o not in AGENT_OSES]
        if bad:
            problems.append(f"--agent-os: unknown {bad} (use windows,linux)")
        if "windows" in a.agent_os and os.name != "nt":
            problems.append("The Windows agent must be built on Windows (or pass --agent-os linux).")
        if "linux" in a.agent_os and not shutil.which("docker"):
            problems.append("Docker is needed to build the Linux agent (build time only).")
    if (ROOT / "monitoring-server" / "axara" / "enterprise").exists() \
            or (ROOT / "monitoring-agent" / "axara" / "agent_enterprise").exists():
        problems.append("This tree contains Enterprise code; build the Community edition from the Community "
                        "repository only (the Enterprise bundle has its own build).")
    if problems:
        raise SystemExit("Build prerequisites missing:\n  - " + "\n  - ".join(problems))
    log(f"preflight ok (gpg: {GPG})")


def key_fingerprint(key: str) -> str:
    """Fingerprint of a GPG secret key.

    Raises:
        SystemExit: when no such secret key exists.
    """
    r = subprocess.run([GPG, "--batch", "--with-colons", "--list-secret-keys", key],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"No GPG secret key found for {key!r}. Create one (e.g. gpg --quick-gen-key "
                         f"\"Name <{key}>\" rsa3072 sign 1y) or check: gpg --list-secret-keys")
    out = r.stdout
    fprs = [l.split(":")[9] for l in out.splitlines() if l.startswith("fpr:")]
    if not fprs:
        raise SystemExit(f"No GPG key found for {key!r}")
    return fprs[0]          # primary key fingerprint


CACHE_TTL_MIN_S = 4 * 3600      # a full build takes hours; the passphrase must outlast it


def agent_cache_ttls(gpgconf_output: str) -> dict:
    """gpg-agent's passphrase cache times from `gpgconf --list-options gpg-agent`.

    Args:
        gpgconf_output: The command's output (colon-separated fields; the default is field 8
            and a configured value field 10).

    Returns:
        {"default-cache-ttl": seconds, "max-cache-ttl": seconds} for the options found.
    """
    out = {}
    for line in gpgconf_output.splitlines():
        f = line.split(":")
        if len(f) > 9 and f[0] in ("default-cache-ttl", "max-cache-ttl"):
            v = f[9] or f[7]
            if v.isdigit():
                out[f[0]] = int(v)
    return out


def check_signing(key: str):
    """Sign a small test file with the release key before any long work: GnuPG asks for the
    passphrase now, while the operator is there, and a missing key or wrong passphrase fails
    in seconds. Warns when gpg-agent would forget the passphrase before the final signing.

    Args:
        key: --sign-key value.

    Raises:
        SystemExit: when the test signature cannot be made or does not verify.
    """
    log(f"test signature with {key} (enter the key's passphrase if GnuPG asks)")
    with tempfile.TemporaryDirectory(prefix="axara-signcheck-") as d:
        probe = Path(d) / "probe.txt"
        probe.write_text("axara release signing check\n", encoding="utf-8")
        r = subprocess.run([GPG, "--batch", "--yes", "--local-user", key, "--armor", "--detach-sign",
                            "--output", str(probe) + ".asc", str(probe)], capture_output=True, text=True)
        v = subprocess.run([GPG, "--batch", "--verify", str(probe) + ".asc", str(probe)],
                           capture_output=True, text=True) if r.returncode == 0 else r
    if r.returncode != 0 or v.returncode != 0:
        raise SystemExit(f"GnuPG could not sign with {key!r} - nothing was built.\n"
                         f"{(r.stderr or v.stderr).strip()}\n"
                         "Check the passphrase, or that the key exists: gpg --list-secret-keys")
    gpgconf = Path(GPG).with_name("gpgconf.exe" if os.name == "nt" else "gpgconf")
    gpgconf = str(gpgconf) if gpgconf.exists() else shutil.which("gpgconf")
    if not gpgconf:
        return
    ttl = agent_cache_ttls(subprocess.run([gpgconf, "--list-options", "gpg-agent"],
                                          capture_output=True, text=True).stdout)
    short = {k: s for k, s in ttl.items() if s < CACHE_TTL_MIN_S}
    if short:
        log("WARNING: gpg-agent forgets the passphrase after "
            + ", ".join(f"{k} {s // 60} min" for k, s in short.items())
            + "; the final signing hours from now may ask again and time out if nobody answers. "
              "To keep it for 4 hours, add 'default-cache-ttl 14400' and 'max-cache-ttl 14400' to "
            + ("%APPDATA%\\gnupg\\gpg-agent.conf" if os.name == "nt" else "~/.gnupg/gpg-agent.conf")
            + " and run 'gpgconf --reload gpg-agent' before the next build, or be here to answer the "
              "prompt at the end.")


def gpg_sign(path: Path, key: str):
    """Write an armored detached signature next to a file."""
    run([GPG, "--batch", "--yes", "--local-user", key, "--armor", "--detach-sign",
         "--output", str(path) + ".asc", str(path)])


# ------------------------------------------------------------------ main

def main(argv=None):
    """Command-line entry point: build, checksum and sign the Community offline bundle.

    Args:
        argv: Arguments (default sys.argv[1:]).

    Returns:
        Exit status.
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", required=True)
    ap.add_argument("--sign-key", required=True, help="GPG key id / email of the Community release signing key")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--model", default=os.getenv("LLM_MODEL", "gemma4:26b"))
    ap.add_argument("--ollama-models-dir", default=None,
                    help="Ollama models folder to export from (default: auto-detect; pulls the model if absent)")
    ap.add_argument("--agent-os", default="windows,linux",
                    type=lambda v: [x.strip().lower() for x in v.split(",") if x.strip()],
                    help="agents to compile (default: windows,linux; Windows only on a Windows build machine)")
    ap.add_argument("--no-agent-browser", action="store_true",
                    help="do not include Chromium packages for browser monitors")
    ap.add_argument("--skip-images", action="store_true", help="(testing / agent-only refresh)")
    ap.add_argument("--skip-model", action="store_true")
    ap.add_argument("--skip-agent", action="store_true", help="(testing) bundle without agents")
    ap.add_argument("--archive", action="store_true", help="also produce a signed single .tar")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", a.version) or ".." in a.version:
        raise SystemExit(f"Invalid --version {a.version!r}: letters, digits, '.', '_' and '-' only")

    preflight(a)
    # docker-compose.yml requires DB_PASSWORD (${DB_PASSWORD:?}); `compose config/build` only
    # interpolate it, nothing is baked into images. Placeholder for this process only.
    os.environ.setdefault("DB_PASSWORD", "build-time-placeholder")
    fpr = key_fingerprint(a.sign_key)               # fail fast before hours of work
    check_signing(a.sign_key)                       # passphrase now, while someone is there
    models_dir = None if a.skip_model else ensure_model(a)
    out = Path(a.out).resolve()
    bundle = out / f"{BUNDLE_PREFIX}-{a.version}"
    if bundle.exists():
        raise SystemExit(f"{bundle} already exists — remove it or bump --version")
    bundle.mkdir(parents=True)
    log(f"bundle: {bundle}")

    try:
        lay_out_bundle(bundle)

        images = [] if a.skip_images else build_and_save_images(bundle, a.version)
        model = None if a.skip_model else export_model(models_dir, a.model,
                                                       bundle / "model" / f"ollama-{safe_name(a.model)}.tar.gz")
        agents = [] if a.skip_agent else build_agent_packages(bundle, a.version, a.agent_os,
                                                              browser=not a.no_agent_browser)

        manifest = {
            "product": "Axara AIOps", "edition": "community", "version": a.version,
            "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "signer_fingerprint": fpr, "compose_min_version": "2.24.0",
            "images": images, "model": model, "agent_packages": agents,
            "build_host": {"python": platform.python_version(), "platform": platform.platform()},
        }
        (bundle / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        normalise_scripts(bundle)
        n = write_sums(bundle)
        gpg_sign(bundle / "SHA256SUMS", a.sign_key)
        log(f"signed SHA256SUMS ({n} files)")

        pub = out / "axara-community-release-public-key.asc"
        with open(pub, "wb") as f:
            subprocess.run([GPG, "--batch", "--armor", "--export", a.sign_key], check=True, stdout=f)

        if a.archive:
            arc = out / f"{BUNDLE_PREFIX}-{a.version}.tar"
            with tarfile.open(arc, "w") as tar:
                tar.add(bundle, arcname=bundle.name, filter=_tar_modes)
            gpg_sign(arc, a.sign_key)
            log(f"archive: {arc} (+ .asc)")

        grouped = " ".join(fpr[i:i + 4] for i in range(0, len(fpr), 4))
        print("\n" + "=" * 72)
        print(f"Bundle ready: {bundle}")
        print(f"Public key  : {pub}   (ship separately from the bundle)")
        print(f"Fingerprint : {grouped}")
        print("Publish this fingerprint out-of-band; customers confirm it at install time.")
        print("=" * 72)
    except BaseException:
        # never leave a half-built bundle behind (it would block the re-run)
        log(f"build failed - removing partial bundle {bundle}")
        shutil.rmtree(bundle, ignore_errors=True)
        for leftover in (out / f"{BUNDLE_PREFIX}-{a.version}.tar", out / f"{BUNDLE_PREFIX}-{a.version}.tar.asc"):
            leftover.unlink(missing_ok=True)
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
