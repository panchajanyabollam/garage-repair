"""Queue abstraction. Redis Streams locally, SQS in AWS (added with the workers that need it).

Delivery is at-least-once: a message is acked only after its handler returns. Handlers must be
idempotent (Phase 2 adds `processed_messages` dedupe).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Message:
    id: str
    queue: str
    body: dict[str, Any]


class Queue(Protocol):
    async def send(self, queue: str, body: dict[str, Any]) -> str: ...
    async def receive(self, queue: str, block_ms: int) -> list[Message]: ...
    async def ack(self, message: Message) -> None: ...
    async def close(self) -> None: ...


@dataclass
class MemoryQueue:
    """In-process queue for tests and fakes."""

    _queues: dict[str, asyncio.Queue[Message]] = field(default_factory=dict)
    _counter: int = 0
    acked: list[str] = field(default_factory=list)

    def _q(self, name: str) -> asyncio.Queue[Message]:
        return self._queues.setdefault(name, asyncio.Queue())

    async def send(self, queue: str, body: dict[str, Any]) -> str:
        self._counter += 1
        msg = Message(id=str(self._counter), queue=queue, body=body)
        await self._q(queue).put(msg)
        return msg.id

    async def receive(self, queue: str, block_ms: int) -> list[Message]:
        q = self._q(queue)
        if not q.empty():  # don't race a ready item against the timeout
            return [q.get_nowait()]
        try:
            return [await asyncio.wait_for(q.get(), timeout=block_ms / 1000)]
        except TimeoutError:
            return []

    async def ack(self, message: Message) -> None:
        self.acked.append(message.id)

    async def close(self) -> None:
        return None


class RedisStreamsQueue:
    """One stream per queue (`q:<name>`), one consumer group per queue (`workers`)."""

    GROUP = "workers"
    MAX_BLOCK_MS = 20_000
    # Must exceed the XREADGROUP block time, or blocking reads hit a client-side read timeout.
    SOCKET_TIMEOUT_S = 30.0

    def __init__(self, url: str, consumer: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, decode_responses=True, socket_timeout=self.SOCKET_TIMEOUT_S)
        self._consumer = consumer
        self._groups: set[str] = set()

    @staticmethod
    def _stream(queue: str) -> str:
        return f"q:{queue}"

    async def _ensure_group(self, queue: str) -> None:
        if queue in self._groups:
            return
        from redis.exceptions import ResponseError

        try:
            await self._redis.xgroup_create(self._stream(queue), self.GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._groups.add(queue)

    async def send(self, queue: str, body: dict[str, Any]) -> str:
        return str(await self._redis.xadd(self._stream(queue), {"body": json.dumps(body)}))

    async def receive(self, queue: str, block_ms: int) -> list[Message]:
        await self._ensure_group(queue)
        block = min(block_ms, self.MAX_BLOCK_MS)
        resp: Any = await self._redis.xreadgroup(
            self.GROUP, self._consumer, {self._stream(queue): ">"}, count=10, block=block
        )
        out: list[Message] = []
        for _stream, entries in resp or []:
            for msg_id, fields in entries:
                out.append(Message(id=msg_id, queue=queue, body=json.loads(fields["body"])))
        return out

    async def ack(self, message: Message) -> None:
        await self._redis.xack(self._stream(message.queue), self.GROUP, message.id)

    async def close(self) -> None:
        await self._redis.aclose()
