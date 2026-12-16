# Instagram/Google reliability deployment validation — 2026-08-27

## Deployment

- Stage 1 commit: `2effcda` — safe LINE URI boundaries, primary-message-first delivery, explicit deep-review opt-in.
- Stage 2 commit: `f1a2eae` — nullable numeric Google ratings and transactional schema migration.
- Stage 3 commit: `5265958` — relative candidate ranking and hybrid arbitration.
- Arbitration key selection fix: `13f8dd7` — select the configured key before the single API call.

Effective non-secret configuration:

```text
HOJA_SUPER_BAD_ENABLED=0
GOOGLE_MATCH_LLM_MODE=active
GOOGLE_MATCH_LLM_API_KEY_SOURCE=backup
GOOGLE_MATCH_HIGH_THRESHOLD=0.72
GOOGLE_MATCH_CLEAR_MARGIN=0.18
AI_REQUEST_TIMEOUT_SECONDS=10
```

The service was active after every off, shadow, and active restart. The local HTTP listener returned 405 for `GET /`, confirming Gunicorn accepted requests while the endpoint correctly rejected that method.

## Database migration

- Preflight found 9 legacy text columns.
- 14 stored values were convertible; 1 invalid `u_test` value was converted to `NULL`.
- Apply completed in one transaction.
- Postflight found 31 `google_rating` columns, all `double precision`, and zero remaining text columns.

## Automated verification

- Before Stage 3: 167 tests passed.
- After Stage 3 and key-priority regression: 168 tests passed.
- Active-mode focused deployment suite: 20 tests passed, covering deterministic selection, candidate arbitration, `none`, invalid output, provider timeout, and no-candidate source-only response.

## Live provider validation

- The generic Google key returned `INVALID_ARGUMENT`; the Maps-specific key returned HTTP 200. The application now prefers the Maps-specific key.
- The primary Hugging Face key returned HTTP 402 due to depleted monthly credits.
- The configured backup key returned a valid `C2` decision in one 3.951-second call during shadow validation.
- A clearly conflicting candidate set returned `none` in one 2.449-second call during active validation.

## Incident Reel validation

URL: `https://www.instagram.com/reel/DcdQbJICErW/`

- Instagram crawl and AI extraction returned source name `味譚韓式烤肉吃到飽` and the source address.
- Google selected `味譚韓式烤肉吃到飽_大坪林店 KOREAN BBQ BUFFET RESTAURANT`.
- Selected Place ID: `ChIJ60cGfbMBaDQRsfUlRoSJtus`.
- Match source: `deterministic_single_candidate`; arbitration calls: 0.
- Google rating persisted as numeric `4.3` and the Maps URI is an absolute HTTPS URL.
- LINE delivered two independent pushes in order: primary text, then optional Flex.
- The restaurant row was persisted in the user's active notebook with `detail_json.google_match.status=selected`.

## Rollback

- Arbitration-only rollback: set `GOOGLE_MATCH_LLM_MODE=off` and restart `hoja_recorder.service`.
- Stage 2 schema rollback requires the exact nine tables recorded by preflight and the `--reverse --tables` migration command.
- Stage 1 remains independently controllable with `HOJA_SUPER_BAD_ENABLED=0`.
