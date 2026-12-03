"""Tests for Issue #10: Self-Serve Password Reset (HMAC + Mailer) & Billing/Email Readiness."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.api.routes import auth_team as auth_team_mod
from cyelec.saas import mailer as mailer_mod


def test_self_serve_password_reset_roundtrip_anti_enumeration_and_replay_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full lifecycle: register -> forgot-password (anti-enum) -> reset -> login -> replay 400."""
    monkeypatch.setenv("CYELEC_REQUIRE_AUTH", "1")
    monkeypatch.delenv("CYELEC_PILOT_INVITE_CODE", raising=False)
    monkeypatch.setenv("CYELEC_JWT_SECRET", "test-secret-key-for-pw-reset-hmac-32chars!")
    monkeypatch.setenv("CYELEC_MAIL_PROVIDER", "console")

    sent_emails: list[dict[str, Any]] = []

    def _capture_email(
        *,
        to_email: str,
        reset_url: str,
        token: str,
        expires_minutes: int = 30,
    ) -> bool:
        sent_emails.append(
            {
                "to_email": to_email,
                "reset_url": reset_url,
                "token": token,
                "expires_minutes": expires_minutes,
            }
        )
        return True

    monkeypatch.setattr(auth_team_mod, "send_password_reset_email", _capture_email)

    app = create_app(db_path=tmp_path / "saas_pw_reset.db")
    client = TestClient(app)

    # 1. Register new ETEK firm owner
    reg = client.post(
        "/v1/auth/register",
        json={
            "firm_name": "Nicosia MEP Consultants",
            "display_name": "Andreas ETEK",
            "email": "andreas@nicosia-mep.cy",
            "password": "OldPassword!2026",
        },
    )
    assert reg.status_code == 201, reg.text

    # 2. Anti-enumeration: unknown email returns identical 200 status & shape as known email
    r_unknown = client.post(
        "/v1/auth/forgot-password",
        json={"email": "does-not-exist@unknown.cy"},
    )
    assert r_unknown.status_code == 200, r_unknown.text
    assert r_unknown.json()["accepted"] is True
    assert len(sent_emails) == 0

    r_known = client.post(
        "/v1/auth/forgot-password",
        json={"email": "ANDREAS@nicosia-mep.cy"},
    )
    assert r_known.status_code == 200, r_known.text
    assert r_known.json() == r_unknown.json()
    assert len(sent_emails) == 1
    captured_token = str(sent_emails[0]["token"])
    assert len(captured_token) >= 32
    assert "reset_token=" in str(sent_emails[0]["reset_url"])

    # 3. Weak password rejected (400) WITHOUT burning the reset token
    r_weak = client.post(
        "/v1/auth/reset-password",
        json={"token": captured_token, "new_password": "short"},
    )
    assert r_weak.status_code == 400

    # 4. Valid password update succeeds (200)
    r_ok = client.post(
        "/v1/auth/reset-password",
        json={"token": captured_token, "new_password": "NewStrongPassword!2026"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json() == {"updated": True, "email": "andreas@nicosia-mep.cy"}

    # 5. Replay of already-consumed single-use token is rejected (400)
    r_replay = client.post(
        "/v1/auth/reset-password",
        json={"token": captured_token, "new_password": "AnotherPassword!2026"},
    )
    assert r_replay.status_code == 400

    # 6. Old password rejected (401), new password logs in (200)
    r_old_login = client.post(
        "/v1/auth/login",
        json={"email": "andreas@nicosia-mep.cy", "password": "OldPassword!2026"},
    )
    assert r_old_login.status_code == 401

    r_new_login = client.post(
        "/v1/auth/login",
        json={"email": "andreas@nicosia-mep.cy", "password": "NewStrongPassword!2026"},
    )
    assert r_new_login.status_code == 200, r_new_login.text
    assert "access_token" in r_new_login.json()


def test_expired_reset_token_rejected_and_health_reports_readiness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expired reset tokens fail cleanly; /health & mailer report Stripe/Email readiness."""
    monkeypatch.delenv("CYELEC_MAIL_PROVIDER", raising=False)
    monkeypatch.delenv("CYELEC_RESEND_API_KEY", raising=False)
    monkeypatch.delenv("CYELEC_SENDGRID_API_KEY", raising=False)
    monkeypatch.delenv("CYELEC_SMTP_HOST", raising=False)
    monkeypatch.delenv("CYELEC_STRIPE_SECRET_KEY", raising=False)

    assert mailer_mod.get_mail_provider_name() == "console"
    assert mailer_mod.is_email_configured() is False

    app = create_app(db_path=tmp_path / "saas_health.db")
    client = TestClient(app)
    h1 = client.get("/health")
    assert h1.status_code == 200
    body1 = h1.json()
    assert body1["email_configured"] is False
    assert body1["mail_provider"] == "console"
    assert body1["stripe_configured"] is False

    # Enable SMTP configuration dynamically -> /health reflects live email readiness
    monkeypatch.setenv("CYELEC_SMTP_HOST", "smtp.eu.example.com")
    assert mailer_mod.get_mail_provider_name() == "smtp"
    assert mailer_mod.is_email_configured() is True
    h2 = client.get("/health")
    assert h2.status_code == 200
    assert h2.json()["email_configured"] is True
    assert h2.json()["mail_provider"] == "smtp"

    # Console fallback mailer returns False cleanly without crashing
    monkeypatch.setenv("CYELEC_MAIL_PROVIDER", "console")
    assert (
        mailer_mod.send_password_reset_email(
            to_email="engineer@cyprus.cy",
            reset_url="https://cyelec.example/?reset_token=abc",
            token="abc",
        )
        is False
    )

    # Expired token is rejected cleanly by store
    from cyelec.saas.auth import generate_password_reset_token
    from cyelec.saas.store import WorkspaceStore

    store = WorkspaceStore(tmp_path / "expired_check.db")
    store.get_or_create_tenant("t1")
    store.create_user("t1", "exp@cyprus.cy", "Exp User", password="ValidPassword!2026")
    _, tok_hash = generate_password_reset_token()
    store.create_password_reset_token("exp@cyprus.cy", tok_hash, ttl_minutes=1)
    # Force expiry into the past directly in SQLite
    store._conn.execute(
        "UPDATE password_reset_tokens SET expires_epoch = 1.0 WHERE token_hash = ?",
        (tok_hash,),
    )
    store._conn.commit()
    assert store.consume_password_reset_token(tok_hash, "NewValidPassword!2026") is None
