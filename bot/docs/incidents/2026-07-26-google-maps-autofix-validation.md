# Google Maps Autofix Validation - 2026-07-26

## Summary

- Target: `https://maps.app.goo.gl/jJ1xd5dVQMtb7LoYA?g_st=il`
- Restaurant: 有有1969
- Initial outcome: LINE returned a failure message.
- Final outcome: the link completes without a permission error or traceback and produces a `差評警告` from the available Google bad-review text.
- Production services: `hoja_recorder.service` and `hoja-autofix-agent.service` are active.

## Initial Failure

At `2026-07-26 18:53:37 UTC`, the LINE request raised:

```text
PermissionError: [Errno 13] Permission denied:
'/tmp/hoja_super_bad_runs/10be70b3e3a2817b'
```

The LINE bot runs as `deployer`, while the shared parent directory was
`root:root` with mode `755`.

## Autofix Flow

The incident replay exposed three autofix infrastructure blockers before the
product repair could run:

1. Git rejected the root-run agent because the repository was not configured
   as a safe directory.
2. The systemd agent PATH did not contain a Codex executable.
3. The first available Codex binary was too old for the configured model, and
   the newer binary required pre-created `.agents/` and `.codex/` runtime
   directories for its workspace sandbox.

Infrastructure commits:

- `ec6e10b` - make a missing repair executable a recorded failure instead of
  crashing the agent.
- `bc14afe` - run the autofix service with a compatible Codex binary.
- `a043acf` - ignore Codex runtime directories.

## Repair Attempts

### Attempt 1

Autofix commit `5af2579` caught the directory `OSError` and prevented the LINE
request from crashing.

Independent acceptance testing rejected this as incomplete because it skipped
the deep-review pipeline. The observed fields were:

```text
super_bad_count: null
review_suspicion_score: null
captured_permission_error: true
```

### Attempt 2

The failed acceptance result was returned to the Codex repair agent. It added a
regression test that first failed because the default remained the shared
`/tmp/hoja_super_bad_runs` directory.

Commit `b2045e7` changed only the unconfigured default to:

```text
/tmp/hoja_super_bad_runs_<uid>
```

An explicit `HOJA_SUPER_BAD_RUNS_DIR` remains authoritative, and the defensive
`OSError` fallback remains in place.

## Verification

Supervisor test command:

```text
python3 -m pytest -q \
  tests/test_hoja_autofix_agent.py \
  test_group_commands.py \
  test_super_bad_warning.py \
  tests/test_google_low_reviews_pipeline.py \
  tests/test_my_geo_super_bad.py \
  tests/test_bad_super_rules.py
```

Result: `35 passed`.

Production-like validation ran the original link as `deployer` with the
service environment. The deep-review pipeline completed in 249.38 seconds:

```json
{
  "shop_name": "有有1969",
  "rating": "4.4",
  "bad_review_present": true,
  "super_bad_count": 0,
  "review_suspicion_score": 0,
  "permission_error_seen": false,
  "pipeline_failed_seen": false,
  "traceback_seen": false
}
```

LINE warning validation:

```json
{
  "warning_created": true,
  "warning_title": "差評警告",
  "mentions_google_bad_review": true,
  "traceback_seen": false
}
```

## Logs

Autofix diagnostics are retained locally under:

```text
.autofix_runs/1785092066-0d2e9e455e8652aa
.autofix_runs/1785092623-0d2e9e455e8652aa
.autofix_runs/1785092687-0d2e9e455e8652aa
.autofix_runs/1785092905-0d2e9e455e8652aa
```

The final scraper artifacts are under:

```text
/tmp/hoja_super_bad_runs_1000/10be70b3e3a2817b
```

## Residual Observation

The scraper executed successfully and created its database without permission
errors, but its converter reported `total_reviews: 0` for this run. The LINE
warning still appears because the Google Places response contains a concrete
bad review, matching the product rule that any available bad review must show
a warning. The zero-review scraper result is a separate data-quality issue and
was not treated as part of this permission incident.
