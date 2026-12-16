# Normalized place rollout guardrail

This release is phase 1 only. New imports for a storage-version-1 notebook
always dual-write to normalized storage and its legacy notebook table. The
default remains `storage_version = 1`; do not set a notebook to version 2 as
part of this deployment.

Version 2 reads require both the notebook value `storage_version = 2` and the
explicit environment acknowledgement `HOJA_PLACE_READ_CUTOVER_READY=true`.
Without that acknowledgement the Web API returns a structured 503 and performs
no import writes. This prevents the existing name/address based actions from
silently operating on normalized cards before Task 14 migrates them to place
IDs.

Task 16 cutover checklist:

1. Deploy Task 14 place-ID actions and Task 13 generic place routes.
2. Apply the normalized schema and verify the v1 dual-write path.
3. Run Task 16 shadow comparisons and resolve mismatches for the notebook.
4. Set `HOJA_PLACE_READ_CUTOVER_READY=true`, then explicitly update the chosen
   notebook to `storage_version = 2`.
5. Monitor the structured unavailable responses and shadow metrics.

Rollback is immediate: set the notebook back to version 1 before removing the
readiness flag. A version-2 normalized schema failure returns a structured 503;
it never masquerades as an empty notebook.
