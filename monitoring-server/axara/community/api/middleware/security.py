# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Security Hardening Middleware

  SecurityHeadersMiddleware — OWASP security headers on every response.

Wired in main.py as:
    from axara.community.api.middleware.security import SecurityHeadersMiddleware
    app.add_middleware(SecurityHeadersMiddleware)

CSP note:
  The React dashboard is served by Nginx on :443 and makes API calls
  to the FastAPI server on :9090.  Because these are different ports,
  the browser treats them as different origins.  The CSP connect-src
  directive must therefore allow the API origin explicitly.  We read
  ALLOWED_API_ORIGINS from the environment (default: 'self') so the
  deployment can set it to 'https://hostname:9090' without code changes.
"""
import logging
import os

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)


# ── Middleware ────────────────────────────────────────────────────────────────

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Add OWASP-recommended security headers to every HTTP response.

    - X-Content-Type-Options: nosniff
    - X-Frame-Options: DENY
    - Strict-Transport-Security (HSTS): 1 year, includeSubDomains
    - Content-Security-Policy: configurable via ALLOWED_API_ORIGINS env var
    - Referrer-Policy: strict-origin-when-cross-origin
    - Permissions-Policy: disable geolocation, microphone, camera

    Removed:
    - X-XSS-Protection — deprecated, modern browsers ignore it, MDN
      recommends removal. The XSS Auditor was removed from Chrome 78+,
      Edge, and Firefox never implemented it.
    """

    def __init__(self, app):
        """Build the Content-Security-Policy once at start-up (connect-src from ALLOWED_API_ORIGINS).

        Args:
            app: ASGI application.
        """
        super().__init__(app)

        # Build CSP once at startup.
        # ALLOWED_API_ORIGINS controls connect-src so the React dashboard
        # (served on :443) can call the API (on :9090).
        # Default 'self' works when both are behind the same Nginx proxy.
        api_origins = os.getenv('ALLOWED_API_ORIGINS', "'self'")

        self.csp = (
            "default-src 'self'; "
            f"script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            f"style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: https:; "
            f"font-src 'self' data:; "
            f"connect-src 'self' {api_origins}; "
            f"frame-ancestors 'none'"
        )

    async def dispatch(self, request: Request, call_next):
        """Add the security headers (nosniff, frame deny, HSTS, CSP, referrer and permissions policy).

        Args:
            request: Incoming request.
            call_next: Next handler.

        Returns:
            The response with the headers set.
        """
        response = await call_next(request)

        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Strict-Transport-Security'] = (
            'max-age=31536000; includeSubDomains'
        )
        response.headers['Content-Security-Policy'] = self.csp
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response.headers['Permissions-Policy'] = (
            'geolocation=(), microphone=(), camera=()'
        )

        return response
