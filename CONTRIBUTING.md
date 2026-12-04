# Contributing

Five people in one semester. These rules keep us from stepping on each other.

## Branches & PRs

- `main` is protected. Nobody pushes to it directly.
- One branch per task: `ce1/document-upload`, `ai1/hybrid-retrieval`, etc.
- Keep PRs small (aim under ~400 lines) with **one reviewer**.
- A PR must pass CI (lint, type-check, tests, build) before merge.

## Ownership

You own your directories (see the table in the README). Don't merge into
someone else's directory without their review.

## The CE ↔ AI boundary

- `contracts/ai-service.openapi.yaml` is the source of truth for how the two
  teams talk. **Changing it needs sign-off from one CE and one AI member**, and
  a heads-up in the team channel before it merges.
- The CE side builds against the mock `ai-service`. The AI side replaces mock
  handlers one at a time, keeping the same shapes.

## Database

- All schema changes go through CE-1's migrations. Don't edit tables by hand.
- No AI component gets table privileges.
- Mastery, recommendations and learning analytics (AI-2): no direct reads or writes of core
  PostgreSQL tables. Core-api owns authorization, database access, event construction, validation
  and persistence, and sends AI-2 what it needs over approved internal contracts; AI-2 keeps its
  own SQLite state ([decision 0002](docs/decisions/0002-mastery-signoff.md), D2; joint sign-off
  pending). AI-2 may write
  CE-side integration adapters in scoped PRs that CE-1 reviews.
- Indexing and retrieval (AI-1, proposed): access only through the restricted routines
  `commit_index_generation` and `retrieve_index_chunks`, with separate `studygraph_ai_indexer` and
  `studygraph_ai_retriever` identities ([ai-indexing-integration.md §8](docs/ai-indexing-integration.md),
  [database-security.md](docs/database-security.md)), pending AI-1 and CE-1 approval of that profile.
- Migrations, database privileges, integrity constraints and destructive operations stay with CE-1.

## Commits

Write a short imperative subject line: `Add document upload endpoint`.
Reference the task if you track them.
