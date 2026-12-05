"""Recent verified chat exchanges, so a follow-up question can be understood (PROPOSED chat/1 `history`).

docs/ai1-contract-proposals.md item 2. Off by default (CHAT_HISTORY_EXCHANGES=0): the published chat/1 request
is sent unchanged. When on, core-api keeps, per (user, course), the last few exchanges it answered itself: the
student's question and the answer text core-api verified and delivered. Nothing a client sends is ever replayed
as history, and nothing is stored when a request failed.

Isolation. The key is (user id, course id): one student's turns are never sent with another student's question,
and a course's turns never reach another course. Reading happens only inside run_chat after course access was
re-checked, so a student who lost access cannot use what was kept.

Retention. In process memory only (never in the database, never logged): at most `exchanges` per key, each turn
cut to MAX_TURN_CHARS, gone after `ttl_seconds` without a new question, at most `max_keys` keys (least recently
used dropped first). Lost on restart; with several core-api processes a follow-up may reach a process without
the earlier turns and is then answered as a single question. Both degrade to today's behaviour, never to wrong
data.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable

MAX_TURN_CHARS = 2000  # the proposal's maxLength per turn
MAX_EXCHANGES = 3  # the proposal's maxItems is 6 turns


class ConversationMemory:
    def __init__(
        self,
        exchanges: int,
        ttl_seconds: float,
        max_keys: int = 5000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0 <= exchanges <= MAX_EXCHANGES:
            raise ValueError(f"exchanges must be 0..{MAX_EXCHANGES}")
        self.exchanges = exchanges
        self.ttl = ttl_seconds
        self.max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._items: OrderedDict[tuple[uuid.UUID, uuid.UUID], tuple[float, deque]] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.exchanges > 0

    def recent(self, user_id: uuid.UUID, course_id: uuid.UUID) -> list[dict]:
        """The kept turns of this user in this course, oldest first, as chat/1 `history` items."""
        if not self.enabled:
            return []
        key = (user_id, course_id)
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return []
            if self._clock() - entry[0] > self.ttl:
                del self._items[key]
                return []
            exchanges = list(entry[1])
        turns: list[dict] = []
        for question, answer in exchanges:
            turns.append({"role": "user", "text": question[:MAX_TURN_CHARS]})
            turns.append({"role": "assistant", "text": answer[:MAX_TURN_CHARS]})
        return turns

    def record(self, user_id: uuid.UUID, course_id: uuid.UUID, question: str, answer: str) -> None:
        """Keep one verified exchange (call only after the answer was verified)."""
        if not self.enabled or not question.strip() or not answer.strip():
            return
        key = (user_id, course_id)
        now = self._clock()
        with self._lock:
            entry = self._items.pop(key, None)
            kept = entry[1] if entry is not None and now - entry[0] <= self.ttl else deque(maxlen=self.exchanges)
            kept.append((question[:MAX_TURN_CHARS], answer[:MAX_TURN_CHARS]))
            self._items[key] = (now, kept)
            while len(self._items) > self.max_keys:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)
