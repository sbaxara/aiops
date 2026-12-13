# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The LLM chat call never writes prompts or replies to the log, at any level."""
import logging
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from axara.community.common import llm_chat  # noqa: E402


class _Resp:
    """Stand-in for the Ollama /api/chat response."""

    def raise_for_status(self):
        """Always OK."""

    def json(self):
        """A reply carrying a recognisable secret."""
        return {"message": {"role": "assistant", "content": '{"root_cause": "REPLY-SECRET-42"}'}}


def test_prompt_and_reply_not_logged(monkeypatch, caplog):
    """Even at DEBUG, the log holds only sizes: no system prompt, user data or reply text."""
    monkeypatch.setattr(llm_chat.requests, "post", lambda *a, **k: _Resp())
    caplog.set_level(logging.DEBUG)
    out = llm_chat.call_chat(ollama_url="http://127.0.0.1:1", model="m",
                             messages=[{"role": "system", "content": "PROMPT-SECRET-1"},
                                       {"role": "user", "content": "INCIDENT-DATA-SECRET-2"}],
                             options={}, request_timeout=5, fmt="json", think=False)
    assert "REPLY-SECRET-42" in out
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("PROMPT-SECRET-1", "INCIDENT-DATA-SECRET-2", "REPLY-SECRET-42"):
        assert secret not in logged
    assert "2 message(s)" in logged and "LLM reply:" in logged
