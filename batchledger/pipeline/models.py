"""Immutable public snapshots of queue state and lease credentials."""

from dataclasses import dataclass

from batchledger.codec import parse_json
from batchledger.pipeline.plan import PipelinePlan


@dataclass(frozen=True)
class Job:
    id: str
    state: str
    plan: PipelinePlan
    attempts: int
    max_attempts: int
    generation: int
    available_at: float
    created_at: float
    updated_at: float
    result_json: str | None
    last_error: str | None

    @property
    def result(self) -> dict | None:
        return None if self.result_json is None else parse_json(self.result_json)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "plan": self.plan.to_dict(),
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "generation": self.generation,
            "available_at": self.available_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "result": self.result,
            "last_error": self.last_error,
        }


@dataclass(frozen=True)
class Lease:
    job_id: str
    worker: str
    token: str
    generation: int
    expires_at: float
    attempt: int
    plan: PipelinePlan


@dataclass(frozen=True)
class Event:
    id: int
    job_id: str
    kind: str
    at: float
    details_json: str

    @property
    def details(self) -> dict:
        return parse_json(self.details_json)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "kind": self.kind,
            "at": self.at,
            "details": self.details,
        }
