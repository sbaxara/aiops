# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Chromium package layout (1 Jan 2027).

Every file in chromium-<os>-x64.tar.gz / .zip is under ms-playwright/, the folder the agent
points PLAYWRIGHT_BROWSERS_PATH at, so extracting the package inside the agent folder installs
Chromium. The bundle installer extracts it there, and `install --with-browser` accepts it in
place (and still the pre-2.1.0 chromium-<os>-x64 folder).
"""
import importlib.util
import sys
import tarfile
import types
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]


def _load(name, path):
    """Import a script by path."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load("build_agent_pkgtest", REPO / "release" / "agent_build" / "build_agent.py")
if str(REPO / "monitoring-agent") not in sys.path:
    sys.path.insert(0, str(REPO / "monitoring-agent"))
aa = _load("axara_agent_pkgtest", REPO / "monitoring-agent" / "axara_agent.py")
INSTALLERS = [p for p in (REPO / "release" / "community" / "install_offline.py",
                          REPO / "release" / "install_offline.py") if p.is_file()]


def _fake_playwright_install(cmd, env=None, **_kw):
    """Stand-in for `playwright install --only-shell chromium`: a headless shell tree."""
    root = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
    shell = root / "chromium_headless_shell-1194" / "chrome-linux"
    shell.mkdir(parents=True)
    (shell / "headless_shell").write_text("#!/bin/sh\n")
    (shell / "libGLESv2.so").write_text("x")
    (root / "ffmpeg-1011").mkdir()


@pytest.mark.parametrize("target_os,ext", [("linux", ".tar.gz"), ("windows", ".zip")])
def test_package_files_are_under_ms_playwright(tmp_path, monkeypatch, target_os, ext):
    """fetch_chromium keeps the file name chromium-<os>-x64 but roots every member at ms-playwright/."""
    monkeypatch.setattr(build, "run", _fake_playwright_install)
    monkeypatch.setattr(build, "log", lambda *_: None)
    build.fetch_chromium(target_os, tmp_path)
    arc = tmp_path / f"chromium-{build.os_tag(target_os)}{ext}"
    assert arc.is_file()
    if ext == ".zip":
        names = zipfile.ZipFile(arc).namelist()
    else:
        with tarfile.open(arc) as t:
            names = t.getnames()
            shell = t.getmember("ms-playwright/chromium_headless_shell-1194/chrome-linux/headless_shell")
            assert shell.mode == 0o755 and shell.uid == 0
    assert names and all(n.replace("\\", "/").split("/")[0] == "ms-playwright" for n in names)
    assert any("chromium_headless_shell-1194" in n for n in names)


def _agent(tmp_path, monkeypatch):
    """An agent folder inside tmp_path/opt; BASE points at it."""
    agent = tmp_path / "opt" / "axara-agent"
    agent.mkdir(parents=True)
    monkeypatch.setattr(aa, "BASE", agent)
    monkeypatch.setattr(aa, "say", lambda *_: None)
    return agent


def _shell(folder):
    """A Chromium tree (headless shell) in folder."""
    exe = folder / "chromium_headless_shell-1194" / "chrome-linux" / "headless_shell"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    return exe


def test_install_browser_in_place_keeps_files(tmp_path, monkeypatch):
    """Extracted inside the agent folder: nothing is copied or deleted, modes are fixed."""
    agent = _agent(tmp_path, monkeypatch)
    exe = _shell(agent / "ms-playwright")
    exe.chmod(0o644)
    aa._install_browser(None)
    assert exe.is_file()
    if not aa.IS_WINDOWS:
        assert exe.stat().st_mode & 0o777 == 0o755
    aa._install_browser(str(agent / "ms-playwright"))           # the path the bundle installer passes
    assert exe.is_file()


@pytest.mark.parametrize("where", ["parent_ms_playwright", "old_layout", "given_parent"])
def test_install_browser_copies_from_other_places(tmp_path, monkeypatch, where):
    """ms-playwright next to the agent, a pre-2.1.0 chromium-<os>-x64, or a folder holding ms-playwright."""
    agent = _agent(tmp_path, monkeypatch)
    src = None
    if where == "parent_ms_playwright":
        _shell(agent.parent / "ms-playwright")
    elif where == "old_layout":
        _shell(agent.parent / f"chromium-{aa.OS_TAG}")
    else:
        _shell(tmp_path / "download" / "ms-playwright")
        src = str(tmp_path / "download")
    aa._install_browser(src)
    assert (agent / "ms-playwright" / "chromium_headless_shell-1194" / "chrome-linux" / "headless_shell").is_file()
    assert aa._chromium_status().startswith("Chromium installed")


def test_install_browser_not_found_says_where_to_extract(tmp_path, monkeypatch):
    """No Chromium anywhere: the message says to extract it inside the agent folder."""
    _agent(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        aa._install_browser(None)


@pytest.mark.parametrize("installer", INSTALLERS, ids=lambda p: p.parent.name)
def test_bundle_installer_extracts_chromium_into_agent_folder(tmp_path, monkeypatch, installer):
    """install agent --with-browser: the package lands as <agent>/ms-playwright, nothing next to it."""
    inst = _load(f"install_offline_{installer.parent.name}", installer)
    bundle = tmp_path / "bundle"
    (bundle / "agent").mkdir(parents=True)
    # agent package: axara-agent/ with the executable name the installer expects
    pkg_root = tmp_path / "pkg" / "axara-agent"
    pkg_root.mkdir(parents=True)
    (pkg_root / ("axara-agent.exe" if sys.platform == "win32" else "axara-agent")).write_text("x")
    agent_arc = build._archive(pkg_root, bundle / "agent" / "axara-agent-2.1.0-linux-x64", "linux")
    monkeypatch.setattr(build, "run", _fake_playwright_install)
    monkeypatch.setattr(build, "log", lambda *_: None)
    build.fetch_chromium("linux", bundle / "agent")
    manifest = {"agent_packages": [
        {"os": "linux", "kind": "agent", "file": f"agent/{agent_arc.name}"},
        {"os": "linux", "kind": "chromium", "file": "agent/chromium-linux-x64.tar.gz"}]}
    calls = []
    monkeypatch.setattr(inst, "BUNDLE", bundle)
    monkeypatch.setattr(inst, "verify_bundle", lambda *a, **k: manifest)
    for name in ("show_licence", "accept_eula"):            # Community shows the AGPL; Enterprise asks for the EULA
        if hasattr(inst, name):
            monkeypatch.setattr(inst, name, lambda *a, **k: None)
    manifest["version"] = "2.1.0"
    monkeypatch.setattr(inst, "say", lambda *_: None)
    monkeypatch.setattr(inst, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(inst.os, "name", "posix")
    monkeypatch.setattr(inst.sys, "platform", "linux")
    monkeypatch.setattr(inst.platform, "machine", lambda: "x86_64")
    target = tmp_path / "opt"
    a = types.SimpleNamespace(target=str(target), server_url="https://mon.example.test:9090",
                              server_ca=None, with_browser=True, app_name=None, environment=None,
                              no_service=True, enrol_token_file=None, enrol_token=None)
    for k in ("accept_eula", "pubkey", "fingerprint", "yes"):
        setattr(a, k, None)
    inst.install_agent(a)
    agent = target / "axara-agent"
    assert (agent / "ms-playwright" / "chromium_headless_shell-1194" / "chrome-linux" / "headless_shell").is_file()
    assert not (target / "ms-playwright").exists() and not (target / "chromium-linux-x64").exists()
    cmd = calls[-1]
    assert cmd[cmd.index("--with-browser") + 1] == str(agent / "ms-playwright")
    # the agent then accepts that folder in place
    monkeypatch.setattr(aa, "BASE", agent)
    monkeypatch.setattr(aa, "say", lambda *_: None)
    aa._install_browser(cmd[cmd.index("--with-browser") + 1])
    assert aa._chromium_status().startswith("Chromium installed")
