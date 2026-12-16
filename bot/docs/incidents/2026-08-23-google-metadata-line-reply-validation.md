# Google Metadata and LINE Reply Validation — 2026-08-23

## Outcome

Google Places Gemini summaries now survive the Google Maps crawler handoff and appear in the copyable LINE restaurant text. One-to-one URL jobs now produce a meaningful fallback for empty processing results. Partial restaurant results no longer attach an empty action Flex that LINE could reject.

The production Gunicorn service was restarted after the fixes were merged. Rating-only review warnings now trigger at Google rating 3.0 or below instead of 4.3 or below. Explicit bad-review evidence remains an independent warning signal.

Group-chat `silent_group=True` remains unchanged and is tested as a separate dimension. No verification message was sent to LINE.

## Root causes

1. `GeoManager` returned `google_gemini_summary`, source, and disclosure, but `PostManager.getGmapPost()` reconstructed a small `google_meta` dictionary and discarded those fields.
2. `_run_url_message_job()` converted empty outcomes into `"None"`, an empty string, or `"處理完成"` instead of a useful private fallback.
3. `_build_restaurant_success_message()` always added an action Flex, even when map, detail, phone, and website actions were all absent.

## Production changes

- Preserve the complete `GeoManager` result as `seed_info["google_meta"]`.
- Add a stable private no-data message with concrete recovery instructions.
- Omit the action Flex when it contains no actions; still send the available text result.
- Retain timeout, unexpected-exception, missing-IG-content, missing-Gemini-summary, label-provider, and group-silence behavior.

## TDD evidence

### RED

- Metadata seed test failed because Gemini, rating-count, and opening-hours fields were absent.
- End-to-end Google Maps test failed because `google_gemini_summary_source` was empty at the final restaurant result.
- Private empty-result tests failed with `"None"`, `""`, and `"處理完成"`.
- Partial-result test failed because two messages were built and the second was an empty Flex.
- Smoke-script tests failed because the read-only checker did not yet exist.

### GREEN

- Google metadata focused tests: 9 passed.
- Private asynchronous fallback tests: 8 passed.
- Database-derived IG, restaurant rendering, and map-button tests: 12 passed.
- Database IG crawl-failure reply tests: 8 passed in the complete database-derived test file.
- Read-only smoke-script unit tests: 2 passed.
- Final focused regression: 37 passed.
- Final complete suite on merged `develop` after the warning-threshold change: 130 passed.
- Python compilation: exit 0.
- `git diff --check`: exit 0.

The complete suite reports 8,471 existing deprecation warnings from LINE SDK v2 compatibility models and Werkzeug. There were zero test failures.

## Database-derived Instagram validation

The database contained 1,687 Instagram rows across tables with a `post_url` column. Deterministic fixtures use one Reel and one standard post without storing user IDs, table names, or notebook context.

The read-only live smoke selected four database Instagram Reel URLs:

- Checked: 4
- Caption/content returned: 4
- Documented fallback: 0
- Unhandled error: 0
- Returned text lengths: 843, 491, 262, and 66 characters

The smoke script uses `SELECT` only, sets the PostgreSQL session read-only, never instantiates `LineBotApi`, and never writes restaurant data.

## Final LINE-boundary validation

The real supplied Google Maps link was fetched through the updated crawler without sending LINE messages:

- Gemini summary source: `review`
- Gemini summary length: 82 characters
- Final SDK payload count: 2
- Payload types: `text`, `flex`
- Copyable text length: 197 characters
- Action count: 3
- AI-summary section present: yes
- Rating-only warning for this 4.2 restaurant: no
- LINE network calls: 0

## Production deployment verification

- Deployed warning-threshold commit: `d234c6a`
- Service: `hoja_recorder.service`
- Restarted: 2026-08-23 20:28:03 UTC
- Main PID after restart: 3414946
- Gunicorn workers booted successfully: 2
- systemd restart count after deployment: 0
- Local webhook listener responded on `127.0.0.1:8000` (GET returned the expected 405 because the webhook route accepts POST)
- Real supplied Maps link produced a LINE `TextSendMessage` and `FlexSendMessage`, included the Gemini summary, and did not build a warning for rating 4.2.

Database-derived IG fixtures also verify that the fake LINE boundary receives non-empty serialized Text and Flex JSON containing store name, post summary, Google AI summary, and actions.

## Fallback matrix

| Scenario | One-to-one behavior | Verified |
|---|---|---|
| Google has Gemini summary | Include `🤖 AI 總結` | Yes |
| Google has no Gemini summary | Send restaurant result; omit only AI section | Yes |
| Restaurant has text but no actions | Send Text only; do not build empty Flex | Yes |
| Label provider times out | Send restaurant result with fallback label | Yes |
| IG crawler returns no caption | Send recovery message requesting text, store/address, or screenshot | Yes |
| Processor returns `None`, empty string, or empty dict | Send stable no-data recovery message | Yes |
| Processor times out | Send timeout message | Yes |
| Processor raises another exception | Send generic failure message | Yes |
| Group returns `silent_group=True` | Remain silent | Yes; intentionally unchanged |

## Limitations and unchanged behavior

- Application tests prove a meaningful LINE SDK payload is created and submitted to the fake API boundary. They cannot guarantee delivery if LINE itself is unavailable or rejects a network request.
- Instagram live availability is external and time-dependent; deterministic tests do not depend on live Instagram.
- Explicit bad-review evidence can still trigger a warning above rating 3.0; the new 3.0 threshold applies to rating-only warnings.
