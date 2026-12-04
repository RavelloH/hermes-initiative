# Configuration

Initiative is disabled by default. The normal Agent can use
`initiative_manage` in its bound private messaging conversation to read or
update the configuration and start or stop inference. The tool cannot
change the destination to an arbitrary conversation. The independent Cron
Agent has no tools by default; the user may explicitly approve named plugin
toolsets for response preparation. Direct operator edits to the local profile config remain
supported.

## Manual settings

Merge into the active profile's `config.yaml`, preserving other plugins.

```yaml
plugins:
  enabled: [initiative]
  entries:
    initiative:
      settings:
        inference:
          enabled: false
          delivery_enabled: false
          enabled_toolsets: [] # e.g. [xumu_stickers, no_mcp]
          max_daily: 4
          min_gap_minutes: 90
          unanswered_weights: [1, 0.6, 0.25, 0]
          utc_offset_minutes: 480
          start: 540
          end: 1410
          low: 2
          high: 4
          gap: 90
          cooldown_minutes: 15
          prompt: "Keep conversations natural and relevant to our recent chats."
          binding:
            source: telegram
            chat_id: "EXACT_PRIVATE_CHAT_ID"
            user_id: "EXACT_USER_ID"
            session_key: "EXACT_SESSION_KEY"
```

Set `enabled: true` and run `hermes initiative inference-install` to
explicitly enable local inference. The Agent's `start` action handles
these steps for the user. Delivery is off by default. To test experimental
live delivery, explicitly request it in your established private chat or
set delivery_enabled: true, then start the checker on a compatible Gateway.
Do not enable live delivery on an unvalidated runtime or production account.

| Setting | Meaning |
| --- | --- |
| enabled | Opt-in to inference |
| delivery_enabled | Explicit opt-in to experimental proactive delivery |
| max_daily | Maximum confirmed contacts per local day (1–24) |
| min_gap_minutes | Minimum interval between confirmed contacts |
| unanswered_weights | Probability per consecutive unanswered contact; final weight must be 0 |
| utc_offset_minutes | Fixed offset from UTC; no automatic daylight-saving adjustment |
| start / end | Active window, minutes after midnight |
| low / high | Minimum and maximum daily sampled opportunities, not guaranteed messages |
| gap | Minimum gap between sampled opportunities, in minutes |
| cooldown_minutes | Minimum time since recorded conversation activity, 0–1440 |
| prompt | Editable contact preferences, up to 8192 UTF-8 bytes |
| binding | Exact same-profile private route; optional thread_id |
| enabled_toolsets | Explicit user-approved plugin toolsets; empty by default, no_mcp automatically added to nonempty lists |

### Switching channels

Stop Initiative in its current bound chat, then ask the Agent in an established
private chat on the new platform to `rebind`. Rebinding preserves the preferences
but leaves inference stopped until explicitly started. `unbind` in the current
bound chat stops and clears the route (stored as `binding: unbound`). Old pending
intents are revoked. Already-started network sends cannot be recalled. This
assumes a single user owns the Hermes profile; do not allow untrusted users to
configure a shared profile.

### Optional tools

For a response-preparation plugin such as `xumu-stickers`, set
`enabled_toolsets: [xumu_stickers, no_mcp]` or ask the normal Agent to do so.
`no_mcp` prevents native Cron from implicitly loading every enabled MCP server;
it is not a callable tool. Only explicitly named, trusted plugin toolsets are
supported; broad built-in bundles, direct messaging, management and MCP
server toolsets are refused. A toolset is a real permission grant, not a
sandbox: audit the tools in every approved plugin. The prompt states the
actual delivery platform (not the recipient's IDs) so channel-aware tools
can prepare the correct media. Native Cron still runs locally; Initiative
validates and delivers the final response. Actual provider tool support
and platform-specific media behavior require live acceptance.

The editable prompt augments the Agent's configured role and mandatory
execution constraints. It does not change tool permissions. Changes to
scheduling fields can create a new day's schedule; prompt-only and cooldown
changes do not resample it. Unconsumed tasks are revoked when the management
tool changes settings. The guard also checks the configuration fingerprint.

The runtime uses conservative session recency and native admission activity.
When delivery is enabled it additionally counts confirmed receipts and compares
against the latest visible platform user row in the bounded transcript.
Unresolved sending/unknown or unmirrored deliveries stop additional contacts.
Separate approval-prompt tracking and complete platform-specific receipt and
retry semantics are not yet validated. The bridge refuses multiplexed profiles
and relay/non-native adapters. A stop fences unclaimed delivery intents; a
network send already started cannot be recalled. Unknown delivery is not replayed
by Initiative. The per-call text path avoids Gateway retry/ledger recovery;
platform SDK and media retry behavior still needs real-platform acceptance.
Normal Gateway chat metadata is recognized; unknown metadata is excluded.
Real inbound media replies reset the unanswered counter, without passing
attachment payloads into the text-only context. Mirror recovery isolates
individual corrupt receipts; unresolved receipts still block new contacts.
Confirmed visible text is mirrored, not attachment payloads.
The native protective monitor exits nonzero to prevent inference on a
stale or denied permit. Hermes currently logs this as a local monitor
failure; this is intentional fail-closed behavior, not a delivery failure.
Delivery can wait for the next Gateway housekeeping tick (up to roughly
60 seconds). A candidate that exceeds its execution deadline or active
window is discarded.

Shadow uses the same scheduling fields, optionally a binding; otherwise
it simulates activity. It never performs inference.

## Administration

`hermes initiative inference-remove` removes the checker and fences pending
unconsumed execution permits. Disable the YAML setting too before uninstall.
Running inference is not forcibly cancelled.

After removing the checker, `hermes initiative inference-prune` explicitly
removes old (>7 days), disabled, uniquely confirmed owned local jobs,
including their native output files. It retains Initiative statistics.
Do not operate on the same Cron jobs concurrently during cleanup.
Unknown executions and orphan scripts require manual review.

`/initiative inference-status` and the status actions report aggregate
statistics. Missing provider usage is reported as unknown, not zero.
