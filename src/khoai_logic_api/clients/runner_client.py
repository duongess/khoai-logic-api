"""HTTP adapter for the separate khoai-logic-runner service."""

import logging
from uuid import UUID

import httpx

from khoai_logic_api.config import Settings
from khoai_logic_api.schemas.jobs import VerifyRequest

logger = logging.getLogger(__name__)
# httpx INFO messages include request URLs, so keep its transport log quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)


class RunnerServiceError(Exception):
    """A safe error message suitable for storing with a failed job."""

    def __init__(self, message: str, may_complete: bool = False) -> None:
        super().__init__(message)
        self.may_complete = may_complete


class RunnerClient:
    """Call the runner without logging URLs, headers, or response bodies."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def verify(self, job_id: UUID, request: VerifyRequest) -> int:
        """Dispatch one job; the runner sends its result through the callback."""

        if not self.settings.runner_api_key:
            raise RunnerServiceError("Runner API key is not configured")
        headers = {"Authorization": f"Bearer {self.settings.runner_api_key}", "X-Callback-Required": "1"}
        payload = {
            "job_id": str(job_id),
            "claim_text": request.claim,
            "source_urls": [str(url) for url in request.source_urls],
            "mode": request.mode,
            "is_public": request.is_public,
        }
        timeout = httpx.Timeout(self.settings.runner_timeout_seconds, connect=min(10, self.settings.runner_timeout_seconds))
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(f"{self.settings.runner_base_url}/verify", json=payload, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            logger.warning("Runner connection failed for job %s", job_id)
            raise RunnerServiceError("Runner connection failed") from exc
        except httpx.TimeoutException as exc:
            logger.warning("Runner request timed out for job %s", job_id)
            raise RunnerServiceError("Runner request timed out", may_complete=True) from exc
        except httpx.HTTPError as exc:
            logger.warning("Runner transport failed for job %s", job_id)
            raise RunnerServiceError("Runner transport failed", may_complete=True) from exc

        if response.status_code not in (200, 503):
            logger.warning("Runner returned HTTP %s for job %s", response.status_code, job_id)
            raise RunnerServiceError(f"Runner returned HTTP {response.status_code}")
        return response.status_code
