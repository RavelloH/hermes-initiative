# 0.2.0-beta.8 — Agent-centric Initiative

## Changes

- Persist verified inbound activity across session resets; support explicitly linked private channels.
- Auto route new configurations to the last active eligible channel. Existing fixed routes remain fixed.
- Use a profile-wide daily plan, postponing temporary blocks where feasible instead of spending an opportunity. Model silence is a completed decision.
- Let the Agent decide whether to contact by default; retain explicit legacy unanswered weights for compatibility.
- Minimize behavioral instructions and include bounded verified contact history with exact receipt deduplication.
- Add owner pauses, separately granted autonomous pauses, daily diagnostics, audited recovery and bounded native artifact cleanup.
- Verify route, configuration, activity, permit and receipt identity before external delivery; never replay an uncertain send.

## Upgrade

Use a compatible single-profile Hermes runtime. Stop the Initiative checker and ensure no model execution or delivery is in progress before changing plugin code. Back up the plugin revision, configuration, Initiative database files using SQLite backup, and owned Cron metadata. Do not remove the existing Outbox, native execution links or audit records. Restart/reload the Gateway after upgrading so that the bridge uses the new code, then run `hermes initiative doctor` and `hermes initiative inference-status`. Reinstall the checker only if it was previously enabled and you intend to resume.

Existing configurations and explicit tool/delivery grants are preserved. To opt into the new routing and decision defaults, set `delivery_mode: auto` and `unanswered_weights: null` explicitly. Auto mode uses only linked, established private routes; it does not authorize every chat in the profile. Leave delivery disabled if it was previously disabled. No model pause grant is added implicitly. A unique existing daily plan is adopted in place; ambiguous same-day legacy plans fail closed.

Use the slash-command pairing procedure in [Configuration](configuration.md) to authorize additional channels. Confirm that the intended user and exact private session own each route. Keep the configured time zone unchanged during upgrade; changing it near midnight is not covered by this release's acceptance checks.

## Rollback

Stop/remove the checker and prevent further delivery before reverting. Do not blindly restore an older Outbox or execution ledger over new records: that may discard confirmations and replay fences. Beta.7 does not understand beta.8 channel, pause, recovery or profile schedule semantics. If any new inference or delivery occurred, reconcile current durable records and native jobs first; use an operator-reviewed rollback rather than automatic downgrade. An untouched pre-upgrade snapshot is suitable for rollback only when no execution or delivery took place after it was made.

## Acceptance

Run the full unit suite and the separate offline native integration script with the installed Hermes Python runtime:

```sh
python -m unittest discover -s tests
python tests/native_acceptance.py
```

The second command requires the repository on PYTHONPATH (e.g. PYTHONPATH=.:<Hermes source path>) and a compatible Hermes installation. Run it in a disposable offline environment. It creates a fresh isolated HERMES_HOME; native persistence, Cron registration and checker lifecycle are real. The external transport is simulated; it neither calls a provider model nor sends a platform message. Existing tests additionally cover native Photon response rendering with a simulated transport, partial/missing/duplicate receipts, configuration races, pairing authorization and no replay.

Verified during preparation: 223 regression tests, offline native acceptance, and a SQLite backup of an existing beta.7 production ledger migrated without changing its eight plans, 29 occurrences, eight execution links, five outbox records or one historical recovery audit. Both SQLite integrity checks passed.

Not yet verified: real provider inference and live Photon/Telegram sends on this beta, real cross-channel pairing over messaging transports, extended production soak, time-zone changes near midnight, and rollback after actual sends. A host subprocess ResourceWarning was observed during a passing runtime test; its origin has not been conclusively established. Do not treat offline acceptance as proof of live delivery.
