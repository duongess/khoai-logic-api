"""Strict request, response, and runner result schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator


class StrictModel(BaseModel):
    """Reject unexpected JSON fields at the API boundary."""

    model_config = ConfigDict(extra="forbid")


class VerifyRequest(StrictModel):
    """Client input mapped to the runner's JobInput contract."""

    claim: str = Field(min_length=1, max_length=10000)
    mode: Literal["full", "logic_only"] = "full"
    source_urls: list[HttpUrl] = Field(default_factory=list, max_length=8)
    is_public: bool = False
    email: str | None = Field(default=None, max_length=320)

    @field_validator("claim")
    @classmethod
    def nonblank_claim(cls, value: str) -> str:
        """Trim whitespace and reject empty claims."""

        value = value.strip()
        if not value:
            raise ValueError("claim must not be blank")
        return value


class RunnerEvidenceQueries(StrictModel):
    supporting: str
    counter: str
    base_rate: str


class RunnerEvidenceCandidate(StrictModel):
    title: str
    url: str
    snippet: str
    verified: bool
    source: Literal["google_search_grounding", "supplied_text"]


class RunnerEvidence(StrictModel):
    status: Literal["disabled", "ok", "no_results", "error_429", "timeout", "error", "skipped"]
    queries: RunnerEvidenceQueries
    candidates: list[RunnerEvidenceCandidate]
    error: str | None = None


class RunnerSubClaim(StrictModel):
    id: str
    text: str
    quote: str = ""
    lean_verdict: Literal["PROVED", "REFUTED", "GAP", "SKIPPED"]
    axioms_used: list[str]
    evidence: RunnerEvidence
    explanation: str


class RunnerLeanFile(StrictModel):
    path: str
    sha256: str
    content: str


class DefinitionAndCriteria(StrictModel):
    term: str
    criteria: list[str]
    sources: list[str]


class ComparisonCase(StrictModel):
    entity: str
    reason: str
    url: str


class ComparisonCases(StrictModel):
    positive: list[ComparisonCase]
    negative: list[ComparisonCase]


class RunnerResult(StrictModel):
    """Validate the runner demo API's VerificationOutput JSON."""

    job_id: UUID
    status: Literal["complete", "partial"]
    reason: str | None = None
    sub_claims: list[RunnerSubClaim]
    lean_files: list[RunnerLeanFile]
    lean_report: str
    summary: str
    overall_note: str
    definitions_and_criteria: list[DefinitionAndCriteria] | None = None
    comparison_cases: ComparisonCases | None = None
    verified_at: datetime


class SavedSubClaim(StrictModel):
    """A saved sub-claim whose evidence lives in the job evidence map."""

    id: str
    text: str
    quote: str = ""
    lean_verdict: Literal["PROVED", "REFUTED", "GAP", "SKIPPED"]
    axioms_used: list[str]
    explanation: str


class SavedResult(StrictModel):
    """Runner metadata left after moving report fields to the job."""

    job_id: UUID
    status: Literal["complete", "partial"]
    reason: str | None = None
    verified_at: datetime


class RunnerCallback(StrictModel):
    """Require terminal state and fields consistent with a typed runner result."""

    status: Literal["completed", "failed"]
    verdict: Literal["complete", "partial"] | None = None
    sub_claims: list[RunnerSubClaim] | None = None
    evidence: dict[str, RunnerEvidence] | None = None
    lean_files: list[RunnerLeanFile] | None = None
    definitions_and_criteria: list[DefinitionAndCriteria] | None = None
    comparison_cases: ComparisonCases | None = None
    result: RunnerResult | None = None
    error: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def consistent_result(self) -> "RunnerCallback":
        """Reject partial columns that disagree with the saved result."""

        if self.status == "completed" and (self.result is None or self.error is not None):
            raise ValueError("completed callback requires a result and no error")
        if self.status == "failed" and not self.error:
            raise ValueError("failed callback requires an error")
        if self.result is None:
            if any(value is not None for value in (self.verdict, self.sub_claims, self.evidence, self.lean_files,
                                                   self.definitions_and_criteria, self.comparison_cases)):
                raise ValueError("result fields require a typed result")
            return self
        expected_evidence = {item.id: item.evidence for item in self.result.sub_claims}
        if (self.verdict != self.result.status or self.sub_claims != self.result.sub_claims
                or self.evidence != expected_evidence or self.lean_files != self.result.lean_files):
            raise ValueError("callback fields must match the typed result")
        if (self.definitions_and_criteria is not None and
                self.definitions_and_criteria != self.result.definitions_and_criteria):
            raise ValueError("callback definitions must match the typed result")
        if self.comparison_cases is not None and self.comparison_cases != self.result.comparison_cases:
            raise ValueError("callback comparison cases must match the typed result")
        return self


class RejectRequest(StrictModel):
    """Optional reason supplied by the authenticated runner."""

    reason: str | None = Field(default=None, max_length=2000)


class JobResponse(StrictModel):
    """Saved job state returned by create, list, and detail endpoints."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    claim: str
    mode: Literal["full", "logic_only"]
    source_urls: list[str]
    is_public: bool
    status: Literal["queued", "running", "completed", "failed", "rejected"]
    verdict: Literal["complete", "partial"] | None
    sub_claims: list[SavedSubClaim] | None
    evidence: dict[str, RunnerEvidence] | None
    lean_files: list[RunnerLeanFile] | None
    lean_report: str | None
    summary: str | None
    overall_note: str | None
    definitions_and_criteria: list[DefinitionAndCriteria] | None = None
    comparison_cases: ComparisonCases | None = None
    result: SavedResult | None
    error: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class JobListItem(StrictModel):
    """Compact job state returned only by the list endpoint."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    text: str = Field(validation_alias="claim")
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    status: Literal["queued", "running", "completed", "failed", "rejected"]


class VoteRequest(StrictModel):
    """Anonymous voter identity and desired current vote."""

    voter_id: str = Field(min_length=1, max_length=128)
    vote: Literal["agree", "disagree"] | None
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("voter_id")
    @classmethod
    def nonblank_voter_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("voter_id must not be blank")
        return value


class VoteResponse(StrictModel):
    """Current vote totals and the caller's own vote."""

    job_id: UUID
    agree_count: int
    disagree_count: int
    my_vote: Literal["agree", "disagree"] | None


class JobDetailResponse(JobResponse):
    """The saved job plus vote totals and optional voter state."""

    agree_count: int
    disagree_count: int
    my_vote: Literal["agree", "disagree"] | None


class VerifyResponse(JobResponse):
    """Expose the saved job ID for a direct runner request."""

    job_id: UUID = Field(validation_alias="id")
