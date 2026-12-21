"""HTTP adapter for the separate khoai-logic-runner service."""

import logging
from dataclasses import dataclass
from uuid import UUID

import httpx
from pydantic import ValidationError

from khoai_logic_api.config import Settings
from khoai_logic_api.schemas.jobs import RunnerResult, VerifyRequest

logger = logging.getLogger(__name__)
# httpx INFO messages include request URLs, so keep its transport log quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)


class RunnerServiceError(Exception):
    """A safe error message suitable for storing with a failed job."""


@dataclass(frozen=True, slots=True)
class RunnerReply:
    status_code: int
    result: RunnerResult


class RunnerClient:
    """Call the runner without logging URLs, headers, or response bodies."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def verify(self, job_id: UUID, request: VerifyRequest) -> RunnerReply:
        """Submit one job and validate the complete or partial result."""

        headers = {"Authorization": f"Bearer {self.settings.runner_api_key}"} if self.settings.runner_api_key else {}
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
        except httpx.TimeoutException as exc:
            logger.warning("Runner request timed out for job %s", job_id)
            raise RunnerServiceError("Runner request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning("Runner transport failed for job %s", job_id)
            raise RunnerServiceError("Runner transport failed") from exc

        if response.status_code not in (200, 503):
            logger.warning("Runner returned HTTP %s for job %s", response.status_code, job_id)
            raise RunnerServiceError(f"Runner returned HTTP {response.status_code}")
        try:
            result = RunnerResult.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            logger.warning("Runner returned invalid JSON for job %s", job_id)
            raise RunnerServiceError("Runner returned invalid result JSON") from exc
        if result.job_id != job_id:
            logger.warning("Runner returned a mismatched job ID for job %s", job_id)
            raise RunnerServiceError("Runner returned a mismatched job ID")
        return RunnerReply(status_code=response.status_code, result=result)
