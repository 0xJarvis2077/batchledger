"""Execute registered DAG nodes with durable checkpoints and fenced publication."""

from collections.abc import Callable, Mapping

from batchledger.errors import LeaseError, ValidationError
from batchledger.pipeline.handlers import Handler, HandlerRegistry
from batchledger.pipeline.models import Job
from batchledger.pipeline.queue import JobQueue


class Runner:
    """At-least-once computation with at-most-one accepted checkpoint per node.

    The caller supplies handlers that publish immutable artifacts. No transaction
    spans a handler call. An expired worker may produce an unreferenced artifact,
    but cannot checkpoint or publish the final job result. Heartbeats occur between
    steps; a single long-running step must fit the configured lease duration.
    """

    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[str, Handler] | HandlerRegistry,
        *,
        clock: Callable[[], float] | None = None,
    ):
        self.queue = queue
        self.handlers = (
            handlers
            if isinstance(handlers, HandlerRegistry)
            else HandlerRegistry(handlers)
        )
        self.clock = clock or queue.clock

    def run_once(self, worker: str, *, lease_seconds: float = 60) -> Job | None:
        """Claim at most one ready job; return its resulting persisted snapshot."""
        lease = self.queue.claim(worker, now=self.clock(), lease_seconds=lease_seconds)
        if lease is None:
            return None
        try:
            self.handlers.validate(lease.plan)
            outputs = self.queue.checkpoints(lease.job_id)
            for step in lease.plan.ordered_steps():
                lease = self.queue.heartbeat(
                    lease, now=self.clock(), lease_seconds=lease_seconds
                )
                if step.id in outputs:
                    continue
                inputs = {
                    dependency: outputs[dependency] for dependency in step.depends_on
                }
                result = self.handlers.invoke(step, inputs)
                self.queue.checkpoint(lease, step.id, result, now=self.clock())
                outputs[step.id] = result
            return self.queue.complete(lease, {"steps": outputs}, now=self.clock())
        except LeaseError:
            return self.queue.get(lease.job_id)
        except Exception as exc:
            # This worker boundary records handler failures; interrupts deliberately
            # propagate so lease expiry, not a false completion, drives recovery.
            error = f"{type(exc).__name__}: {exc}"[:2000]
            try:
                return self.queue.fail(
                    lease,
                    error,
                    now=self.clock(),
                    retryable=not isinstance(exc, ValidationError),
                )
            except LeaseError:
                return self.queue.get(lease.job_id)
