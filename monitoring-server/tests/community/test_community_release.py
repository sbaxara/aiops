# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Community offline bundle (release/community): its layout ships no source, no Enterprise
files and the AGPL licence, and its installer has no EULA or licence-file options."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
RELEASE = ROOT / "release" / "community"

pytestmark = pytest.mark.skipif(not (RELEASE / "build_offline_package.py").exists(),
                                reason="release/community not beside the server (installed layout)")


def _load(name: str):
    """A release/community module by file name."""
    spec = importlib.util.spec_from_file_location(f"community_release_{name}", RELEASE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bundle_layout(tmp_path):
    """The bundle carries the installer, the licence and the compose files, and nothing else."""
    build = _load("build_offline_package")
    bundle = tmp_path / "axara-aiops-community-1.0.0"
    build.lay_out_bundle(bundle, root=ROOT)
    names = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*")}
    for need in ("LICENSE", "install_offline.py", "install.sh", "install.bat", "README-OFFLINE.md",
                 "app/bootstrap.sh", "app/bootstrap.bat", "app/monitoring-server/docker-compose.yml",
                 "app/monitoring-server/docker-compose.hardened.yml", "app/monitoring-server/.env.example"):
        assert need in names, need
    assert sorted(n for n in names if n.endswith(".py")) == ["app/monitoring-server/ensure_env.py",
                                                            "install_offline.py"]
    assert not [n for n in names if "enterprise" in n or "licence" in n or "EULA" in n]
    assert not (bundle / "app" / "monitoring-agent").exists()


def test_installer_has_no_eula_or_licence_options(capsys):
    """The Community installer asks for no EULA and takes no licence file."""
    inst = _load("install_offline")
    with pytest.raises(SystemExit):
        inst.main(["server", "--help"])
    out = capsys.readouterr().out
    assert "--target" in out and "--accept-eula" not in out and "--licence" not in out


def test_unsigned_by_design():
    """Community bundles are named apart from the Enterprise ones and are not signed: no
    signing key, no GnuPG, no signature options in the build or the installer."""
    build = _load("build_offline_package")
    assert build.BUNDLE_PREFIX == "axara-aiops-community"
    for f in ("build_offline_package.py", "install_offline.py", "build_package.sh", "build_package.bat"):
        text = (RELEASE / f).read_text(encoding="utf-8").lower()
        assert "gpg" not in text and "--sign-key" not in text and "--pubkey" not in text and "fingerprint" not in text, f
    assert '"Dockerfile"' in (RELEASE / "build_offline_package.py").read_text(encoding="utf-8")


def test_verify_checks_every_file(tmp_path):
    """verify_bundle refuses a missing or changed file and a path that escapes the bundle."""
    import hashlib
    import json
    inst = _load("install_offline")
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    sums = lambda body: (tmp_path / "SHA256SUMS").write_text(body, encoding="utf-8")   # noqa: E731
    good = f"{hashlib.sha256(b'hello').hexdigest()}  a.txt\n"
    sums(good)
    assert inst.verify_bundle(tmp_path)["version"] == "1.0.0"
    (tmp_path / "a.txt").write_text("changed", encoding="utf-8")
    with pytest.raises(SystemExit):
        inst.verify_bundle(tmp_path)
    sums(good.replace("a.txt", "../escape.txt"))
    with pytest.raises(SystemExit):
        inst.verify_bundle(tmp_path)
