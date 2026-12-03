"""Pluggable transactional email mailer (SMTP / Resend / SendGrid / dev console fallback)."""

from __future__ import annotations

import html
import http.client
import json
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

_logger = logging.getLogger("cyelec.mailer")


def _https_post_json(
    host: str,
    path: str,
    *,
    headers: dict[str, str],
    payload: dict[str, object],
    timeout_s: float = 10.0,
) -> bool:
    """Send an HTTPS JSON POST using Python stdlib (zero extra runtime dependencies)."""
    body = json.dumps(payload).encode("utf-8")
    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, 443, timeout=timeout_s, context=ctx)
    try:
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        resp.read()
        if resp.status < 200 or resp.status >= 300:
            raise RuntimeError(f"HTTP {resp.status} from {host}{path}")
        return True
    finally:
        conn.close()


def get_mail_provider_name() -> str:
    """Resolve active transactional email provider from environment variables."""
    explicit = os.environ.get("CYELEC_MAIL_PROVIDER", "").strip().lower()
    if explicit in ("smtp", "resend", "sendgrid", "console"):
        return explicit
    if os.environ.get("CYELEC_RESEND_API_KEY", "").strip():
        return "resend"
    if os.environ.get("CYELEC_SENDGRID_API_KEY", "").strip():
        return "sendgrid"
    if os.environ.get("CYELEC_SMTP_HOST", "").strip():
        return "smtp"
    return "console"


def is_email_configured() -> bool:
    """Return True when an external transactional email provider has valid runtime credentials."""
    provider = get_mail_provider_name()
    if provider == "resend":
        return bool(os.environ.get("CYELEC_RESEND_API_KEY", "").strip())
    if provider == "sendgrid":
        return bool(os.environ.get("CYELEC_SENDGRID_API_KEY", "").strip())
    if provider == "smtp":
        return bool(os.environ.get("CYELEC_SMTP_HOST", "").strip())
    return False


def _send_via_smtp(to_email: str, subject: str, text_body: str, html_body: str) -> bool:
    host = os.environ.get("CYELEC_SMTP_HOST", "").strip()
    if not host:
        return False
    port = int(os.environ.get("CYELEC_SMTP_PORT", "587") or "587")
    user = os.environ.get("CYELEC_SMTP_USER", "").strip()
    password = os.environ.get("CYELEC_SMTP_PASSWORD", "").strip()
    sender = os.environ.get("CYELEC_MAIL_FROM", "").strip() or user or "no-reply@cyelec.com.cy"
    use_ssl = os.environ.get("CYELEC_SMTP_SSL", "").strip() in ("1", "true", "yes") or port == 465

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    ctx = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=10.0, context=ctx) as server:
            if user and password:
                server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=10.0) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.ehlo()
            if user and password:
                server.login(user, password)
            server.send_message(msg)
    return True


def _send_via_resend(to_email: str, subject: str, text_body: str, html_body: str) -> bool:
    api_key = os.environ.get("CYELEC_RESEND_API_KEY", "").strip()
    if not api_key:
        return False
    sender = os.environ.get("CYELEC_MAIL_FROM", "").strip() or "CyElec <no-reply@cyelec.com.cy>"
    return _https_post_json(
        "api.resend.com",
        "/emails",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        payload={
            "from": sender,
            "to": [to_email],
            "subject": subject,
            "text": text_body,
            "html": html_body,
        },
    )


def _send_via_sendgrid(to_email: str, subject: str, text_body: str, html_body: str) -> bool:
    api_key = os.environ.get("CYELEC_SENDGRID_API_KEY", "").strip()
    if not api_key:
        return False
    sender = os.environ.get("CYELEC_MAIL_FROM", "").strip() or "no-reply@cyelec.com.cy"
    return _https_post_json(
        "api.sendgrid.com",
        "/v3/mail/send",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        payload={
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": {"email": sender, "name": "CyElec ETEK Workbench"},
            "subject": subject,
            "content": [
                {"type": "text/plain", "value": text_body},
                {"type": "text/html", "value": html_body},
            ],
        },
    )


def send_password_reset_email(
    *,
    to_email: str,
    reset_url: str,
    token: str,
    expires_minutes: int = 30,
) -> bool:
    """Deliver a bilingual EN/EL password reset link via the configured email provider.

    Never logs plaintext tokens or provider secrets. Returns ``True`` if handed off to
    an external mail provider, or ``False`` in local console/unconfigured mode.
    """
    subject = "CyElec — Password Reset / Επαναφορά Κωδικού Πρόσβασης"
    text_body = (
        f"CyElec ETEK Workbench — Password Reset\n\n"
        f"A password reset was requested for {to_email}.\n"
        f"Open the link below within {expires_minutes} minutes (single use):\n"
        f"{reset_url}\n\n"
        f"Or enter this reset token in the Sign-In modal:\n{token}\n\n"
        f"---\n"
        f"Ζητήθηκε επαναφορά κωδικού για τον λογαριασμό {to_email}.\n"
        f"Ο σύνδεσμος ισχύει για {expires_minutes} λεπτά (μία χρήση).\n"
        f"Αν δεν ζητήσατε επαναφορά, αγνοήστε αυτό το μήνυμα.\n"
    )
    safe_url = html.escape(reset_url, quote=True)
    safe_token = html.escape(token)
    html_body = (
        "<!doctype html><html><body style='font-family:system-ui,sans-serif;color:#0f172a'>"
        "<div style='max-width:520px;margin:0 auto;padding:20px;border:1px solid #cbd5e1;"
        "border-radius:8px'>"
        "<h2 style='margin:0 0 10px;color:#13294b'>CyElec — Password Reset / Επαναφορά Κωδικού</h2>"
        f"<p>A single-use password reset link was requested (valid {expires_minutes} min):</p>"
        f"<p><a href='{safe_url}' style='display:inline-block;padding:10px 16px;"
        "background:#13294b;color:#fff;text-decoration:none;border-radius:6px;font-weight:600'>"
        "Reset Password / Επαναφορά Κωδικού</a></p>"
        f"<p style='font-size:12px;color:#475569'>Reset token: <code>{safe_token}</code></p>"
        "<p style='font-size:11px;color:#64748b'>If you did not request this, ignore this email. "
        "Αν δεν ζητήσατε επαναφορά κωδικού, αγνοήστε αυτό το μήνυμα.</p>"
        "</div></body></html>"
    )

    provider = get_mail_provider_name()
    try:
        if provider == "resend":
            return _send_via_resend(to_email, subject, text_body, html_body)
        if provider == "sendgrid":
            return _send_via_sendgrid(to_email, subject, text_body, html_body)
        if provider == "smtp":
            return _send_via_smtp(to_email, subject, text_body, html_body)
    except Exception as exc:
        _logger.warning(
            "Password reset email handoff failed via %s: %s",
            provider,
            type(exc).__name__,
        )
        return False

    _logger.info(
        "Password reset token issued (mailer=console; configure CYELEC_SMTP_HOST, "
        "CYELEC_RESEND_API_KEY, or CYELEC_SENDGRID_API_KEY for live email delivery)."
    )
    return False
