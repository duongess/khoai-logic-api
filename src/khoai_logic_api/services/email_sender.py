"""Best-effort SMTP notifications for submitted and terminal jobs."""

import logging
import re
import smtplib
from email.message import EmailMessage
from urllib.parse import urlsplit
from uuid import UUID

from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob

logger = logging.getLogger(__name__)


def _job_url(job_id: UUID) -> str | None:
    """Build a public report URL only from the configured web origin."""

    base_url = get_settings().web_base_url
    parsed = urlsplit(base_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        logger.info("WEB_BASE_URL is missing or invalid for job %s", job_id)
        return None
    return f"{base_url}/jobs/{job_id}"


def is_valid_email(email: str | None) -> bool:
    """Recognize a nonempty address without changing the request contract."""

    return bool(email and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email))


def _send_email(recipient: str | None, job_id: UUID, subject: str, body: str) -> None:
    """Use the configured SMTP connection and contain delivery failures."""

    if not recipient:
        return
    try:
        settings = get_settings()
        if not settings.email_enabled or not settings.smtp_host or not settings.smtp_from or not settings.smtp_port:
            logger.info("Email disabled or SMTP not configured for job %s", job_id)
            return
        if bool(settings.smtp_user) != bool(settings.smtp_password):
            logger.info("SMTP credentials incomplete for job %s", job_id)
            return

        message = EmailMessage()
        message["From"] = settings.smtp_from
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)

        # Port 465 uses implicit TLS; port 587 upgrades before authentication.
        client_type = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        with client_type(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_port == 587:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(message)
    except Exception:
        logger.warning("Email delivery failed for job %s", job_id)


def notify_job(job: VerificationJob) -> None:
    """Send a formal completed or rejected notice without affecting the job."""

    recipient = getattr(job, "email", None)
    if not recipient or job.status not in {"completed", "rejected"}:
        return
    try:
        link = _job_url(job.id)
        if link is None:
            return
        if job.status == "completed":
            subject = "Khoai Logic - Báo cáo kiểm chứng đã hoàn tất"
            body = (
                "Kính gửi Quý khách,\n\n"
                "Yêu cầu kiểm chứng của Quý khách đã hoàn tất. Báo cáo kết quả hiện đã sẵn sàng.\n\n"
                f"Mã công việc: {job.id}\n"
                f"Xem báo cáo: {link}\n\n"
                "Trân trọng,\nĐội ngũ Khoai Logic"
            )
        else:
            subject = "Khoai Logic - Thông báo từ chối yêu cầu kiểm chứng"
            reason = job.error if job.error and job.error != "Job rejected" else "Không có lý do cụ thể."
            body = (
                "Kính gửi Quý khách,\n\n"
                "Rất tiếc, yêu cầu kiểm chứng của Quý khách đã bị từ chối.\n\n"
                f"Mã công việc: {job.id}\n"
                f"Lý do: {reason}\n"
                f"Xem trạng thái công việc: {link}\n\n"
                "Trân trọng,\nĐội ngũ Khoai Logic"
            )
        _send_email(
            recipient, job.id, subject, body,
        )
    except Exception:
        logger.warning("Email delivery failed for job %s", getattr(job, "id", "unknown"))


def notify_submission(job_id: UUID, email: str, claim: str) -> None:
    """Confirm a committed submission with its web report link."""

    if not is_valid_email(email):
        return
    try:
        link = _job_url(job_id)
        if link is None:
            return
        normalized_claim = " ".join(claim.split())
        snippet = normalized_claim[:160] + ("…" if len(normalized_claim) > 160 else "")
        _send_email(
            email, job_id, "Khoai Logic - Xác nhận tiếp nhận yêu cầu kiểm chứng",
            "Kính gửi Quý khách,\n\n"
            "Khoai Logic đã tiếp nhận yêu cầu kiểm chứng của Quý khách.\n\n"
            f"Nội dung: {snippet}\n"
            f"Mã công việc: {job_id}\n"
            f"Theo dõi trạng thái và xem báo cáo: {link}\n\n"
            "Trân trọng,\nĐội ngũ Khoai Logic",
        )
    except Exception:
        logger.warning("Email delivery failed for job %s", job_id)
