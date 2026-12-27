# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Operating-system names: one display form, compared without regard to case.

Agents report the OS as "Linux", "Windows" or "MacOS" (older agents sent "linux" or
"windows", and platform.system() gives "Darwin" on a Mac). Store and show os_label(); test
the OS with os_family() or is_windows() / is_linux(), never with == on the raw value.

The server (axara/community/common/os_names.py) and the agent (axara/agent/core/os_names.py)
keep identical copies; a test checks that they match.
"""
from typing import Optional

_FAMILIES = {"linux": "linux", "windows": "windows", "darwin": "macos", "macos": "macos"}
_LABELS = {"linux": "Linux", "windows": "Windows", "macos": "MacOS"}


def os_family(value: Optional[str]) -> str:
    """The OS family in lower case: "linux", "windows", "macos", or the value lower-cased.

    Args:
        value: An OS name in any case ("Linux", "windows", "Darwin", ...), or None.

    Returns:
        The family ("" for None or blank).
    """
    v = (value or "").strip().lower()
    return _FAMILIES.get(v, v)


def os_label(value: Optional[str]) -> str:
    """The display form: "Linux", "Windows", "MacOS", or the value capitalised.

    Args:
        value: An OS name in any case, or None.

    Returns:
        The label ("" for None or blank).
    """
    fam = os_family(value)
    return _LABELS.get(fam, fam.capitalize())


def is_windows(value: Optional[str]) -> bool:
    """Whether the OS name is Windows (any case).

    Args:
        value: An OS name, or None.

    Returns:
        True for Windows.
    """
    return os_family(value) == "windows"


def is_linux(value: Optional[str]) -> bool:
    """Whether the OS name is Linux (any case).

    Args:
        value: An OS name, or None.

    Returns:
        True for Linux.
    """
    return os_family(value) == "linux"
