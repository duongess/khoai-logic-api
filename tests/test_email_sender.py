"""Check optional SMTP delivery without opening a network connection."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

from khoai_logic_api.config import get_settings
from khoai_logic_api.services.email_sender import notify_job, notify_submission

JOB = SimpleNamespace(id=UUID("12345678-1234-5678-1234-567812345678"),
                      email="person@example.com", status="rejected", error="Not approved")


def settings(enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(email_enabled=enabled, smtp_host="smtp.example.com", smtp_port=587,
                           smtp_user="user", smtp_password="secret", smtp_from="sender@example.com",
                           web_base_url="https://khoai.example")


def test_disabled_email_skips_smtp(caplog) -> None:
    with caplog.at_level("INFO"):
        with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(False)), \
             patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
            notify_job(JOB)
    smtp.assert_not_called()
    assert "Email disabled" in caplog.text


def test_rejection_email_has_reason_and_configured_link() -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", return_value=client):
        notify_job(JOB)
    client.starttls.assert_called_once()
    client.login.assert_called_once_with("user", "secret")
    message = client.send_message.call_args.args[0]
    assert message["To"] == JOB.email
    assert message["Subject"] == "Khoai Logic - Thông báo từ chối yêu cầu kiểm chứng"
    assert "Kính gửi Quý khách" in message.get_content()
    assert "Not approved" in message.get_content()
    assert f"https://khoai.example/jobs/{JOB.id}" in message.get_content()


def test_completed_email_has_report_link() -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    job = SimpleNamespace(id=JOB.id, email=JOB.email, status="completed", error=None)
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", return_value=client):
        notify_job(job)
    message = client.send_message.call_args.args[0]
    assert message["Subject"] == "Khoai Logic - Báo cáo kiểm chứng đã hoàn tất"
    assert "Kính gửi Quý khách" in message.get_content()
    assert f"Xem báo cáo: https://khoai.example/jobs/{JOB.id}" in message.get_content()


def test_failed_job_does_not_send_email() -> None:
    job = SimpleNamespace(id=JOB.id, email=JOB.email, status="failed", error="Runner failed")
    with patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
        notify_job(job)
    smtp.assert_not_called()


def test_smtp_failure_does_not_escape(caplog) -> None:
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", side_effect=OSError("offline")):
        notify_job(JOB)
    assert "Email delivery failed" in caplog.text


def test_submission_email_in_vietnamese_with_snippet_and_report_link() -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    claim = "  Đây là một nhận định cần xác minh.  "
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(True)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP", return_value=client):
        notify_submission(JOB.id, JOB.email, claim)
    message = client.send_message.call_args.args[0]
    assert message["To"] == JOB.email
    assert message["Subject"] == "Khoai Logic - Xác nhận tiếp nhận yêu cầu kiểm chứng"
    body = message.get_content()
    assert "Kính gửi Quý khách" in body
    assert "Đây là một nhận định cần xác minh." in body
    assert str(JOB.id) in body
    assert f"https://khoai.example/jobs/{JOB.id}" in body


def test_submission_email_disabled_or_invalid_skips_smtp() -> None:
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=settings(False)), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
        notify_submission(JOB.id, JOB.email, "Claim")
    smtp.assert_not_called()
    with patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
        notify_submission(JOB.id, "invalid-address", "Claim")
    smtp.assert_not_called()


def test_missing_web_base_url_skips_email() -> None:
    configuration = settings(True)
    configuration.web_base_url = ""
    with patch("khoai_logic_api.services.email_sender.get_settings", return_value=configuration), \
         patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
        notify_submission(JOB.id, JOB.email, "Claim")
        notify_job(JOB)
    smtp.assert_not_called()


def test_invalid_smtp_port_skips_without_failing_job(monkeypatch) -> None:
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "sender@example.com")
    monkeypatch.setenv("SMTP_PORT", "invalid")
    monkeypatch.setenv("WEB_BASE_URL", "https://khoai.example")
    get_settings.cache_clear()
    try:
        with patch("khoai_logic_api.services.email_sender.smtplib.SMTP") as smtp:
            notify_job(JOB)
        smtp.assert_not_called()
    finally:
        get_settings.cache_clear()
