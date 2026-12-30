# Token Economy, Memory, and Safety

## Discussion Profiles

- **Economy:** one rotating member drafts, the next reviews via `<stance>`, others join only on disagreement or risks.
- **Balance (default):** independent Round 1 drafts → compact `<stance>` cross-critique + Discussion Board → autostop on clean consensus while preserving minority risks.
- **Deep:** full multi-round debates with `@mention` handoffs.

## Local Memory (SQLite FTS5)

- Every discussion and board decision is indexed locally in SQLite FTS5.
- Press **`Ctrl+K`** (or `Cmd+K`) to search across rooms, messages, and project files.
- Personal rules (stack, code style, constraints) live in **Settings → Memory** and are injected into the cached prefix.

## Two-Level Permissions & Safe Rollback

- **Level 1 (Read-only):** default for all new rooms.
- **Level 2 (Read & Edit):** strictly **one** designated executor may edit files. Every write turn records a shadow-git snapshot, and selective rollback **never clobbers** files you edited manually after the round.
