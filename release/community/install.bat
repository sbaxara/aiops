@echo off
rem Copyright (c) 2026 Axara Pty Ltd.
rem SPDX-License-Identifier: AGPL-3.0-or-later
rem Axara AIOps Community offline installer (Windows). Verify the bundle FIRST - see README-OFFLINE.md.
where python >nul 2>&1 || (echo Python 3.9+ is required & exit /b 1)
python "%~dp0install_offline.py" %*
