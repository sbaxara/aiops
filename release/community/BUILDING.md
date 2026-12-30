# Building the Community offline bundle (vendor side)

The scripts in this folder build a GPG-signed offline install bundle for the Axara AIOps
Community edition: the Community server and dashboard images, the Ollama model, the compiled
Windows and Linux agents (no Python needed on monitored hosts), the installer and the AGPL
licence. They are a separate copy of the Enterprise build: the Enterprise bundle has its own
scripts in the Enterprise repository.

## Requirements (build machine, with internet access)

- Docker with Compose 2.24+ (images, the Linux agent, pulling the model)
- GnuPG and the **Community** release signing key (never the Enterprise key)
- Python 3.9+
- Windows, to compile the Windows agent (`--agent-os linux` builds the Linux agent only)

## Build

```
release\community\build_package.bat 2.1.0 --sign-key community@axara.example       (Windows)
release/community/build_package.sh  2.1.0 --sign-key community@axara.example       (Linux/macOS)
```

Set `AXARA_COMMUNITY_SIGN_KEY` instead of passing `--sign-key`. Output goes to `AXARA_DIST_DIR`,
else `AxaraDist` next to the repository:

- `axara-aiops-community-<version>/` the bundle (customers read `README-OFFLINE.md` inside)
- `axara-aiops-community-<version>.tar` and `.asc` the single-file archive and its signature
- `axara-community-release-public-key.asc` the public key: publish it, and its fingerprint,
  separately from the bundle

Options: `--replace` rebuilds an existing version, `--no-archive` skips the single file; any
other option goes to `build_offline_package.py` (for example `--agent-os linux`, `--skip-model`,
`--no-agent-browser`). Run it from the Community repository: it refuses a tree that contains
Enterprise code.
