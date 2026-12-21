"""Best-effort SMTP notifications for terminal jobs."""

import logging
import smtplib
from email.message import EmailMessage

from khoai_logic_api.config import get_settings
from khoai_logic_api.db.models import VerificationJob

logger = logging.getLogger(__name__)


def notify_job(job: VerificationJob) -> None:
    """Send one status update without affecting the saved job."""

    recipient = getattr(job, "email", None)
    if not recipient:
        return
    try:
        settings = get_settings()
        if not settings.email_enabled or not settings.smtp_host or not settings.smtp_from or not settings.smtp_port:
            logger.info("Email disabled or SMTP not configured for job %s", job.id)
            return
        if bool(settings.smtp_user) != bool(settings.smtp_password):
            logger.info("SMTP credentials incomplete for job %s", job.id)
            return

        message = EmailMessage()
        message["From"] = settings.smtp_from
        message["To"] = recipient
        message["Subject"] = f"Verification job {job.status}"
        message.set_content(f"Job {job.id} is {job.status}." + (f"\nReason: {job.error}" if job.error else ""))

        # Port 465 uses implicit TLS; port 587 upgrades before authentication.
        client_type = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        with client_type(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_port == 587:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(message)
    except Exception:
        logger.warning("Email delivery failed for job %s", getattr(job, "id", "unknown"))
