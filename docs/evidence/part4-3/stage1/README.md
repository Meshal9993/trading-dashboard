# Part 4.3 Stage 1 evidence

Local offline verification on December 3, 2026. All prices and provider replies
in the new tests are constructed fixtures; no live AI response was obtained.

- [backend-tests.txt](backend-tests.txt): actual full-suite output from
  `backend/.venv/bin/python -m pytest backend/tests -q`: **303 passed in 9.93s**.
- [preservation-check.json](preservation-check.json): matched protected branch
  heads, report.md fingerprint and saved database files before/after the suite.

The 80 new checks cover frozen snapshots, provider injection/configuration,
strict validation, audit persistence, revisions, replay cutoffs, timeouts,
freshness and unchanged trading records. Real-provider configuration is
hard-disabled and its zero-request behavior is tested. No dependencies were
installed and no commits or pushes were created. Existing simulator tests place
orders only in disposable databases; Stage 1 decision requests create none.

See [expected and observed results](../../../verification.md#part-43-stage-1--frozen-decision-api).
