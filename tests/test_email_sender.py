"""Check optional SMTP delivery without opening a network connection."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

from khoai_logic_api.config import get_settings
from khoai_logic_api.services.email_sender import notify_job

JOB = SimpleNamespace(id=UUID("12345678-1234-5678-1234-567812345678"),
                      email="person@example.com", status="rejected", error="Not approved")


def settings(enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(email_enabled=enabled, smtp_host="smtp.example.com", smtp_port=587,
                           smtp_user="user", smtp_password="secret", smtp_from="sender@example.com")


def test_disabled_email_skips_smtp(caplog) -> None:
    with caplog.at_level("INFO"):
        with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(False)), \
             patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
            notify_job(JOB)
    smtp.assert_not_called()
    assert "Email disabled" in caplog.text


def test_smtp_sends_status_and_reason() -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", return_value=client):
        notify_job(JOB)
    client.starttls.assert_called_once()
    client.login.assert_called_once_with("user", "secret")
    message = client.send_message.call_args.args[0]
    assert message["To"] == JOB.email
    assert "rejected" in message["Subject"]
    assert "Not approved" in message.get_content()


def test_smtp_failure_does_not_escape(caplog) -> None:
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", side_effect=OSError("offline")):
        notify_job(JOB)
    assert "Email delivery failed" in caplog.text


def test_invalid_smtp_port_skips_without_failing_job(monkeypatch) -> None:
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "sender@example.com")
    monkeypatch.setenv("SMTP_PORT", "invalid")
    get_settings.cache_clear()
    try:
        with patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
            notify_job(JOB)
        smtp.assert_not_called()
    finally:
        get_settings.cache_clear()
