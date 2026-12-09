# 0.2.0-beta.9 — Autonomous exploration and execution budgets

## Highlights

- Configurable claim-to-completion budget: 720 seconds by default, with a derived 540-second advisory wrap-up threshold.
- Local-time anchors in native one-shot prompts and two once-per-execution reminders through the Hermes tool-result hook.
- Owner-authorized allowlist or denylist toolset selection, including individual built-in categories, registered plugin toolsets and enabled MCP services.
- Explicit MCP selection prevents the native scheduler from restoring excluded services.
- Existing local-only Cron registration, owner authorization, delivery fencing and bounded cadence grants remain in place. No Hermes Core changes are required.

## Upgrade

Existing configurations retain allowlist mode and their explicit tool selections. The default execution budget changes from 300 to 720 seconds. Unknown or unavailable toolset names now fail validation; use registered names and verify the configuration before enabling inference.

Optional profile settings under `plugins.entries.initiative.settings.inference`:

```yaml
run_timeout_seconds: 720
# soft_timeout_seconds: 540  # derived when omitted
toolset_mode: allowlist
enabled_toolsets: []
disabled_toolsets: []
```

Denylist mode is an explicit owner opt-in and inherits the configured main-agent platform toolsets plus enabled MCP services, subject to exclusions. Review every inherited capability. General-purpose execution, browser, delegation and external MCP tools are not a process sandbox; external capabilities require host-side isolation or least-privilege credentials if strict enforcement is required.

The hard deadline invalidates late delivery candidates; it does not forcibly terminate a model request or tool. Reminders require a string tool result to arrive. No change to production settings is made by this release.

See [Configuration](configuration.md) for the full configuration and permission model.

## Acceptance

Verified against a compatible Hermes source checkout (66f987f4137fd0ebab35ffc42fa26773601956d1) on Windows:

- 237 unit tests passed, no failures or skips.
- Native persistence, Cron registration/checker lifecycle, simulated delivery and replay fencing passed.
- Native plugin loading/unloading, owner-only management and configuration validation passed.
- Native tool-result transformation with a bound Cron execution, simulated elapsed-time thresholds, multimodal passthrough and scheduler MCP resolution passed.

The integration scripts use disposable profiles and simulated elapsed time/transport. A real 10–12-minute provider run and live delivery have not been verified.

```sh
python -m unittest discover -s tests
python tests/native_acceptance.py
python tests/native_budget_acceptance.py
python tests/native_plugin_acceptance.py
```

Use the compatible Hermes Python environment and put the Hermes source and plugin repository on PYTHONPATH.
