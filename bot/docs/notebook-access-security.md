# Notebook access rules (2026-11-25)

Web and Recorder share `src/notebook_access.py`. Private notebook access requires
ownership. Collaborative notebook access requires an explicit membership row.
An empty member list denies all users. Lists and reads use the same predicate;
hidden notebooks are excluded. Browser-supplied group/notebook IDs never grant
membership. Explicit invalid/missing targets are rejected; omitted selections
alone may default to the caller's own notebook.

A signed LINE group event may act within notebooks owned by that exact group.
This is internal authority and must never be derived from browser parameters.
Web changes to group context require a successful live LINE member lookup.

Membership grants have four allowed sources: `share_link`, `bot_join`,
`group_notebook_set`, and `member_joined`. The latter three grant only the relevant
notebook, not every notebook or past notebooks. `memberJoined` uses signed event
member IDs. Group setup enumerates all roster pages if supported; otherwise it
revalidates previously observed members and existing group-notebook members
individually against LINE. Historical membership alone is not sufficient. Failure does
not make the notebook public. Unobserved members on accounts without roster API
access must use a valid share link; do not infer membership from URLs. Ordinary
messages record group-member evidence but do not enroll users in notebooks.

Existing valid notebook memberships persist, including after group departure;
automatic revocation is outside this change. Member departure marks group roster
evidence inactive, preventing its reuse during future setup. The migration does
not delete legacy grants whose provenance cannot be reconstructed.

## Enforcement and verification

- Both notebook lists filter ownership/membership before serializing results.
- Reads, mutations, polls, copying, export and token creation authorize targets.
- Copying checks source and destination independently.
- CSV capability URLs require a valid signature/expiry and recheck the issuing
  user's current notebook membership on every download.
- Recorder revalidates current selections, old switch buttons, legacy table
  lookup, asynchronous imports, carousel/multiselect actions and cached rerolls.
- Every event in a valid LINE webhook batch is processed. Invalid signatures
  are rejected before handling/auditing events or replying.
- Private Web responses use `Cache-Control: private, no-store` and `Vary: Cookie`.
- Newly inserted memberships record reason/group in `hoja_notebook_access_audit`.
  Denials are logged without notebook contents or share tokens.

Before starting updated workers, run with the service's DB environment:

```sh
PYTHONPATH=src python3 scripts/migrate_notebook_access.py --install
```

The migration installs two additive tables, ensures legacy membership/hidden/current
tables exist, and reports legacy selections
that would now be denied. Audit output contains IDs, not notebook content/tokens.
Keep it private. It does not delete or repair those selections automatically.

Security regression tests are in the Web repository at
`tests/test_notebook_access_security.py`, using isolated PostgreSQL TEMP tables.
Card/import pipeline unit tests stub authorization separately; the security
regressions exercise real SQL and verify denials happen before any import.
