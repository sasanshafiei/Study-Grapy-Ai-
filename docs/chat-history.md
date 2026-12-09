# Chat history and feedback (revision 0014)

Every verified chat answer is stored with its question in the caller's conversation, so students can read their
earlier conversations, rate answers, and follow-up questions keep their context across core-api processes and
restarts. Code: `services/core-api/app/chat/sessions.py`; routes: `app/routers/chat.py`; shapes:
[`contracts/core-api.v1.openapi.json`](../contracts/core-api.v1.openapi.json).

## Endpoints

| Endpoint | Body / query | Returns |
| --- | --- | --- |
| `POST /api/v1/courses/{course_id}/chat` | `{"question", "scope"}` and optionally `"session_id"` | SSE as before; the `done` event also carries `session_id` and `feedback: null`, and its `id` is the stored answer's id |
| `GET /api/v1/courses/{course_id}/chat/sessions` | `?limit=1..100` (default 50) | `{items: [{id, title, message_count, created_at, updated_at}]}`, newest first |
| `GET /api/v1/courses/{course_id}/chat/sessions/{session_id}/messages` | `?limit=1..500` (default 200) | `{session_id, items: [message]}`, oldest first; a message has the `done` event's fields plus `feedback` |
| `PUT /api/v1/courses/{course_id}/chat/messages/{message_id}/feedback` | `{"rating": "up" \| "down" \| null}` | `{message_id, feedback}`; `null` clears |

`title` is the conversation's first question, cut to 80 characters. A question message has `citations: []`,
`grounded: null`, `topic_ids: []` and `feedback: null`. Every response carries `Cache-Control: no-store`.

## Which conversation a question joins

- With `session_id`: that conversation, which must be the caller's own in this course (otherwise 404
  `chat_session_not_found`, checked before the stream opens). A malformed id is 422 `invalid_session_id`.
- Without it: the caller's most recent conversation in this course if it was active within
  `CHAT_HISTORY_TTL_SECONDS` (default 1800), otherwise a new conversation. Existing clients that send only
  `{question, scope}` keep working unchanged.

## What is stored, and when

Only after the answer passed verification: the question, the verified text, the public citations exactly as
delivered, `grounded`, `used_web` (always `false` while Lane B is not built), `scope` and `topic_ids`. Question and
answer are written in one transaction that re-checks course access. A failed, rejected or timed-out request stores
nothing. With `CHAT_HISTORY_EXCHANGES=N` (1 to 3; PROPOSED chat/1 `history`, off by default) the last N stored
exchanges of the conversation are sent to the AI service with the next question (each turn cut to 2000 characters).

## Privacy

- Only the owner of a conversation lists, reads, continues or rates it. Another student, the course's professor and
  admins get an empty list or 404; there is no professor or admin view of conversations.
- Access is re-checked from the database on every call: a student who left the course (enrolment removed) cannot
  read or continue its conversations.
- Conversations and messages are deleted with their user or course (`ON DELETE CASCADE`), and a conversation
  idle for `CHAT_HISTORY_RETENTION_DAYS` (180; decision 0005, R5) is deleted with its messages by the analytics
  maintenance tick (`app/retention_expiry.py`). Deleting conversations on request is a database operation for now.
