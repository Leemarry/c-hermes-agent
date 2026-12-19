# V2 Stage 1 Lead Acceptance Checklist

This checklist is the Lead gate for the multi tenant and independent Agent foundation.

## Scope

- Migration 0008_multitenant_independent_agents is additive and leaves 0001 through 0007 immutable.
- A default tenant is created and all existing rows are backfilled before tenant_id becomes required.
- Core reads and writes apply the current tenant in SQL.
- Agent mounts, assignments, channel accounts, chat sessions, and chat messages are tenant scoped.
- Agent requests fail closed when the tenant, assignment, delegation grant, or drawer ACL is missing.
- Secret material stays encrypted and is absent from API responses, logs, audit payloads, and HTML.
- Audit rows remain append only and retain tenant and delegation attribution.

## Required checks

- [ ] Alembic upgrade and downgrade smoke test on an isolated database.
- [ ] Cross tenant list, read, search, vector, model, channel, and audit isolation tests.
- [ ] Same Agent private and group entry points enforce their separate drawer scopes.
- [ ] Removed assignment or revoked delegation fails immediately.
- [ ] API responses redact keys, tokens, credentials, and OAuth values.
- [ ] Backend ruff and pytest pass on the server.
- [ ] Production compose remains unchanged until all gates pass.

## Handoff

Backend-B owns migration and backend implementation in the server worktree.
Frontend-B owns the user flow and browser regression coverage in its server worktree.
Lead reviews the diffs, runs the full server gates, and only then merges into lead.
