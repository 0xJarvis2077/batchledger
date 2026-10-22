"""An explicit callable registry; step data never names import paths or code."""

from collections.abc import Callable, Mapping
from types import MappingProxyType

from batchledger.codec import parse_json
from batchledger.errors import ValidationError
from batchledger.pipeline.plan import PipelinePlan, Step
from batchledger.pipeline.validation import identifier, json_object


Handler = Callable[[dict, dict[str, dict]], dict]


class HandlerRegistry:
    """Freeze the allowed kinds and isolate handler arguments from saved state."""

    def __init__(self, handlers: Mapping[str, Handler]):
        if not isinstance(handlers, Mapping) or not handlers:
            raise ValidationError(
                "handlers must be a nonempty mapping of explicit callables"
            )
        copied = {}
        for kind, handler in handlers.items():
            identifier(kind, "handler kind")
            if not callable(handler):
                raise ValidationError("registered handlers must be callable")
            copied[kind] = handler
        self._handlers = MappingProxyType(copied)

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def validate(self, plan: PipelinePlan) -> None:
        if any(step.kind not in self._handlers for step in plan.steps):
            raise ValidationError(
                "plan uses a handler kind outside this worker's registry"
            )

    def invoke(self, step: Step, inputs: dict[str, dict]) -> dict:
        try:
            handler = self._handlers[step.kind]
        except KeyError as exc:
            raise ValidationError("handler kind is not registered") from exc
        arguments = parse_json(json_object(inputs, "step inputs", max_bytes=1_048_576))
        result = handler(step.config, arguments)
        return parse_json(json_object(result, "handler result"))
