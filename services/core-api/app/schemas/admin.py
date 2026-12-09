"""Public response schemas of the read-only admin endpoints (WP-4; docs/admin-api.md).

Every response is validated through these models with extra="forbid" before it is sent: a
field not listed here (an operational message, document text, a credential) makes the
request fail with the generic 500 instead of leaking.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HarvestStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AdminFeatures(_Strict):
    dispatch_on_upload: bool
    indexing_enabled: bool
    chat_enabled: bool
    harvest_enabled: bool
    quiz_enabled: bool
    dashboard_enabled: bool
    analytics_enabled: bool
    study_events_enabled: bool
    mastery_delivery_enabled: bool
    exams_enabled: bool
    exam_export_enabled: bool


class AdminSourceTotals(_Strict):
    total: int = Field(ge=0)
    enabled: int = Field(ge=0)


class AdminDocumentCounts(_Strict):
    pending: int = Field(ge=0)
    indexed: int = Field(ge=0)
    failed: int = Field(ge=0)
    stale: int = Field(ge=0)


class AdminOverviewDocumentCounts(AdminDocumentCounts):
    withdrawn: int = Field(ge=0, description="Class uploads withdrawn by their course's professor (WP-10).")


class AdminIngestionCounts(_Strict):
    queued: int = Field(ge=0)
    running: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)


class AdminHarvestCounts(AdminIngestionCounts):
    cancelled: int = Field(ge=0)


class AdminJobCounts(_Strict):
    parse: AdminIngestionCounts
    index: AdminIngestionCounts
    harvest: AdminHarvestCounts


class AdminOverview(_Strict):
    as_of: str
    features: AdminFeatures
    sources: AdminSourceTotals
    documents: AdminOverviewDocumentCounts
    jobs: AdminJobCounts


class AdminLastRun(_Strict):
    id: str
    status: HarvestStatus
    created_at: str
    finished_at: str | None
    error_code: str | None


class AdminSource(_Strict):
    id: str
    kind: str | None = Field(description="'website' for an allowed site an admin added; else the connector kind.")
    name: str | None = Field(description="Display name of an allowed site; null for other sources.")
    provider: str | None
    language: str | None
    domain: str | None
    licence: str | None
    licence_url: str | None
    enabled: bool
    created_at: str | None
    courses: int = Field(ge=0, description="Courses with a harvest target for this source.")
    documents: AdminDocumentCounts
    last_run: AdminLastRun | None


class AdminSourceList(_Strict):
    items: list[AdminSource]
    next_cursor: str | None


class AdminSourceCreated(AdminSource):
    audit_event_id: str


class AdminAttempts(_Strict):
    used: int = Field(ge=0)
    limit: int = Field(ge=0, description="max_attempts for parse/index jobs; max_claims (slices) for harvest runs.")


class AdminSubject(_Strict):
    course_id: str | None
    document_id: str | None
    source_id: str | None
    trigger: Literal["dirty", "refresh", "manual"] | None


class AdminJobError(_Strict):
    code: str
    message: str | None = Field(description="Reviewed public text for document jobs; null for harvest runs.")


class AdminJob(_Strict):
    id: str
    kind: Literal["parse", "index", "harvest"]
    status: HarvestStatus
    created_at: str
    started_at: str | None
    finished_at: str | None
    attempts: AdminAttempts
    subject: AdminSubject
    error: AdminJobError | None


class AdminJobList(_Strict):
    items: list[AdminJob]
    next_cursor: str | None


# --- mutations (WP-9) ---------------------------------------------------------------------------------------
# Requests are read with app/json_body.read_json_object and checked field by field after authorization;
# these response models are validated with extra="forbid" like the read-only ones.


class AdminSourceChange(_Strict):
    source_id: str
    enabled: bool
    changed: bool = Field(description="false: the source was already in this state and no run was cancelled.")
    cancelled_runs: int = Field(ge=0)
    audit_event_id: str | None = Field(description="null exactly when changed is false (nothing was written).")


class AdminHarvestRunCreated(_Strict):
    run_id: str
    course_id: str
    source_id: str
    status: Literal["queued"]
    trigger: Literal["manual"]
    created_at: str
    audit_event_id: str


class AdminJobRetry(_Strict):
    job_id: str = Field(description="The new queued job.")
    retried_job_id: str = Field(description="The failed job, kept unchanged as history.")
    document_id: str
    kind: Literal["parse", "index"]
    status: Literal["queued"]
    created_at: str
    audit_event_id: str


USD = r"^[0-9]+\.[0-9]{6}$"  # US dollars, to the millionth
UsageFeature = Literal["chat", "quiz", "exam", "recommendations", "topics"]  # "topics": revision 0016


class AdminUsageLatency(_Strict):
    avg: int = Field(ge=0)
    p95: int = Field(ge=0)
    max: int = Field(ge=0)


class AdminUsageFeature(_Strict):
    feature: UsageFeature
    calls: int = Field(ge=1)
    ok: int = Field(ge=0)
    errors: int = Field(ge=0)
    timeouts: int = Field(ge=0)
    latency_ms: AdminUsageLatency = Field(description="Measured by core-api around each call.")
    reported_calls: int = Field(ge=0, description="Calls with usage/1 values (model, prompt version, tokens).")
    input_tokens: int = Field(ge=0, description="Sum over reported calls.")
    output_tokens: int = Field(ge=0, description="Sum over reported calls.")
    cost_usd: str = Field(pattern=USD, description="Reported tokens of priced models times LLM_PRICES.")
    unpriced_calls: int = Field(ge=0, description="Reported calls whose model has no price in LLM_PRICES.")


class AdminUsageModel(_Strict):
    feature: UsageFeature
    model: str
    prompt_version: str
    calls: int = Field(ge=1)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    avg_latency_ms: int = Field(ge=0, description="As reported by the AI service.")
    cost_usd: str | None = Field(pattern=USD, description="Null when LLM_PRICES has no price for the model.")


class AdminUsagePrice(_Strict):
    model: str
    input_per_mtok: str = Field(description="USD per million input tokens.")
    output_per_mtok: str = Field(description="USD per million output tokens.")


class AdminUsageCost(_Strict):
    currency: Literal["USD"]
    prices: list[AdminUsagePrice] = Field(description="LLM_PRICES as configured.")
    total_usd: str = Field(pattern=USD, description="Sum over priced reported calls of the period.")
    unpriced_calls: int = Field(ge=0)
    unpriced_models: list[str] = Field(description="Reported models without a price; their cost is not included.")


class AdminUsage(_Strict):
    days: int = Field(ge=1, le=90)
    since: str
    recording: bool = Field(description="LLM_USAGE_ENABLED: calls are being recorded.")
    headers_accepted: bool = Field(description="usage/1 model and tokens are asked for and stored (with recording, decision 0006).")
    features: list[AdminUsageFeature]
    models: list[AdminUsageModel] = Field(description="Top 50 by calls; only calls with usage/1 values.")
    cost: AdminUsageCost = Field(description="Cost of the reported tokens (issue #68 point 6).")
