# Building the Community offline bundle (vendor side)

The scripts in this folder build an offline install bundle for the Axara AIOps
Community edition: the Community server and dashboard images, the Ollama model, the compiled
Windows and Linux agents (no Python needed on monitored hosts), the installer and the AGPL
licence. The bundle is not signed (the code is public); every file is listed in `SHA256SUMS`.
These scripts are a separate copy of the Enterprise build: the Enterprise bundle has its own
scripts in the Enterprise repository.

## Requirements (build machine, with internet access)

- Docker with Compose 2.24+ (images, the Linux agent, pulling the model)
- Python 3.9+
- Windows, to compile the Windows agent (`--agent-os linux` builds the Linux agent only)

## Build

```
release\community\build_package.bat 2.1.0       (Windows)
release/community/build_package.sh  2.1.0       (Linux/macOS)
```

Output goes to `AXARA_DIST_DIR`, else `AxaraDist` next to the repository:

- `axara-aiops-community-<version>/` the bundle (customers read `README-OFFLINE.md` inside)
- `axara-aiops-community-<version>.tar` and `.tar.sha256` the single-file archive and its SHA-256:
  publish the SHA-256 on the release page next to the download

Options: `--replace` rebuilds an existing version, `--no-archive` skips the single file; any
other option goes to `build_offline_package.py` (for example `--agent-os linux`, `--skip-model`,
`--no-agent-browser`). Run it from the Community repository: it refuses a tree that contains
Enterprise code.
