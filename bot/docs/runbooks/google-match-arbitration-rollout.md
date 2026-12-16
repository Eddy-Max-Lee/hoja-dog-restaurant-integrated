# Google match arbitration rollout

The deterministic matcher is always active. The LLM is called only when the highest score is below the high threshold and the first/second score gap is below the clear-margin threshold.

## Configuration

```text
GOOGLE_MATCH_HIGH_THRESHOLD=0.72
GOOGLE_MATCH_CLEAR_MARGIN=0.18
AI_REQUEST_TIMEOUT_SECONDS=10
GOOGLE_MATCH_LLM_MODE=off|shadow|active
```

- `off`: select the deterministic top candidate for ambiguous cases.
- `shadow`: call and record arbitration, but still select the deterministic top candidate.
- `active`: apply a valid candidate decision; `none` returns the Instagram-only result; invalid output or provider failure selects the deterministic top candidate.

Every arbitration request is bounded to five candidates and one no-retry API call with a maximum 12-second timeout.

## Deploy and verify

```bash
systemctl restart hoja_recorder.service
systemctl is-active hoja_recorder.service
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/
journalctl -u hoja_recorder.service -n 100 --no-pager
```

Run the incident Reel in `off` first. It must select the Dapinglin Place through deterministic core-name evidence without an arbitration call. Then use `shadow` for ambiguous fixtures and inspect `_arbitration` metadata and latency. Change to `active` only after candidate, `none`, timeout, and invalid-output fixtures pass.

## Roll back Stage 3

Set `GOOGLE_MATCH_LLM_MODE=off` and restart the service. This disables external arbitration immediately while retaining deterministic relative ranking, safe LINE delivery, the deep-crawl kill switch, and the numeric rating schema.
