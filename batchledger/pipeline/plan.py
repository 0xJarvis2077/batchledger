"""Immutable validated DAG definitions with stable, input-order execution."""

from dataclasses import dataclass
from typing import Any

from batchledger.codec import digest, parse_json
from batchledger.errors import ValidationError
from batchledger.pipeline.validation import closed_shape, identifier, json_object


@dataclass(frozen=True)
class Step:
    id: str
    kind: str
    depends_on: tuple[str, ...]
    config_json: str

    @property
    def config(self) -> dict:
        return parse_json(self.config_json)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "depends_on": list(self.depends_on),
            "config": self.config,
        }


@dataclass(frozen=True)
class PipelinePlan:
    """A closed version-one plan; frozen JSON prevents caller mutation after enqueue."""

    steps: tuple[Step, ...]
    version: int = 1

    @classmethod
    def from_dict(cls, value: Any) -> "PipelinePlan":
        json_object(value, "plan", max_bytes=1_048_576)
        closed_shape(value, {"version", "steps"}, {"version", "steps"}, "plan")
        if type(value["version"]) is not int or value["version"] != 1:
            raise ValidationError("plan version must be 1")
        raw_steps = value["steps"]
        if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= 128:
            raise ValidationError("plan requires between 1 and 128 steps")
        steps = []
        seen: set[str] = set()
        for raw in raw_steps:
            if not isinstance(raw, dict):
                raise ValidationError("each step must be an object")
            closed_shape(
                raw, {"id", "kind", "depends_on", "config"}, {"id", "kind"}, "step"
            )
            step_id = identifier(raw["id"], "step id")
            kind = identifier(raw["kind"], "step kind")
            if step_id in seen:
                raise ValidationError("plan contains duplicate step ids")
            seen.add(step_id)
            dependencies = raw.get("depends_on", [])
            if not isinstance(dependencies, list) or len(dependencies) > 128:
                raise ValidationError("depends_on must be a bounded list")
            for dependency in dependencies:
                identifier(dependency, "dependency id")
            if len(set(dependencies)) != len(dependencies):
                raise ValidationError("step dependencies must be unique")
            encoded = json_object(
                raw.get("config", {}), "step config", max_bytes=65_536
            )
            steps.append(Step(step_id, kind, tuple(dependencies), encoded))
        for step in steps:
            if set(step.depends_on) - seen:
                raise ValidationError("plan references an unknown dependency")
        if sum(len(step.depends_on) for step in steps) > 4096:
            raise ValidationError("plan exceeds dependency edge limit")
        result = cls(tuple(steps))
        result.ordered_steps()
        return result

    @property
    def identity(self) -> str:
        return digest(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "steps": [step.to_dict() for step in self.steps],
        }

    def ordered_steps(self) -> tuple[Step, ...]:
        """Use deterministic topological order, preserving declaration order for ties."""
        complete: set[str] = set()
        remaining = list(self.steps)
        ordered = []
        while remaining:
            ready = next(
                (step for step in remaining if set(step.depends_on) <= complete), None
            )
            if ready is None:
                raise ValidationError("plan contains a dependency cycle")
            ordered.append(ready)
            complete.add(ready.id)
            remaining.remove(ready)
        return tuple(ordered)

    def step(self, step_id: str) -> Step:
        for step in self.steps:
            if step.id == step_id:
                return step
        raise ValidationError("checkpoint refers to an unknown step")
