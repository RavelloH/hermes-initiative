# Configuration

Initiative is disabled by default. The normal Agent can use
`initiative_manage` in its bound private messaging conversation to read or
update the configuration and start or stop inference. The tool cannot
change the destination to an arbitrary conversation. The independent Cron
Agent has no tools by default; the user may explicitly approve narrow search,
named plugin toolsets or configured MCP services, and optionally bounded pacing autonomy. Direct operator edits to the local profile config remain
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
          enabled_toolsets: [] # e.g. [xumu_stickers, search, recalloom]
          cadence_autonomy: false
          # Optional owner-authorized range overrides (omitted fields use defaults):
          # cadence_limits:
          #   high: [1, 6]
          #   max_daily: [1, 6]
          # Optional operator-only gate (omit this mapping to disable):
          # gate_hook:
          #   script: /absolute/trusted/contact_gate.py
          #   timeout_seconds: 5
          #   on_error: allow
          #   defer_delay_minutes: 20
          #   max_defers: 2
          max_daily: 4
          min_gap_minutes: 90
          # Optional legacy programmatic suppression; omit/null for Agent judgment.
          # unanswered_weights: [1, 0.6, 0.25, 0]
          defer_on_blocked: true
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
| unanswered_weights | Optional legacy probability per consecutive unanswered contact; final weight must be 0. Omit or set null to let the Agent decide |
| defer_on_blocked | Default true: preserve pending opportunities blocked by activity, cooldown, minimum gap or missed ticks where feasible |
| utc_offset_minutes | Fixed offset from UTC; no automatic daylight-saving adjustment |
| start / end | Active window, minutes after midnight |
| low / high | Minimum and maximum daily sampled opportunities, not guaranteed messages |
| gap | Minimum gap between sampled opportunities, in minutes |
| cooldown_minutes | Minimum time since recorded conversation activity, 0–1440 |
| prompt | Editable contact preferences, up to 8192 UTF-8 bytes |
| binding | Exact same-profile private route; optional thread_id |
| enabled_toolsets | Explicit approved plugin toolsets, search or named enabled MCP services; empty by default |
| cadence_autonomy | Opt in to the separate, bounded Cron pacing tool; false by default |
| cadence_limits | Optional owner-authorized per-field ranges, within the autonomous ceilings below |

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
`search` is accepted only when the Hermes toolset contains exactly
`web_search` and no nested bundles. Broad groups such as `web`, `browser`,
`terminal`, `file`, and management tools remain blocked.

An explicitly configured, enabled MCP server may be named as `recalloom`
or `mcp-recalloom`; both normalize to `mcp-recalloom`. Multiple explicitly
named servers can be selected, but no other MCP servers are implicitly
added. `no_mcp` is inserted for nonempty lists without an MCP selection
and removed when an explicit MCP is selected. Empty lists still grant no
tools. Disabled, unknown prefixed or ambiguous MCP names are rejected.

A toolset is a real permission grant, not a sandbox: audit all tools and
server-side write capabilities of each approved plugin or MCP server. The prompt states the
actual delivery platform (not the recipient's IDs) so channel-aware tools
can prepare the correct media. Native Cron still runs locally; Initiative
validates and delivers the final response. Actual provider tool support
and platform-specific media behavior require live acceptance.

### External gate hook (operator only)

Configure `inference.gate_hook` directly in the profile's local YAML. It
is intentionally not readable or editable through Initiative's management
or autonomous pacing tools. The optional mapping accepts:

| Field | Default | Meaning |
| --- | --- | --- |
| script | Required | Absolute canonical path to an existing regular file; symlinks and junctions are rejected |
| timeout_seconds | 5 | Integer, 1–30 seconds |
| on_error | allow | allow or deny on invalid path/output, timeout or nonzero exit |
| defer_delay_minutes | 20 | Minimum delay, 1–1440 minutes |
| max_defers | 2 | Maximum replacements per original opportunity, 0–10 |

The hook is invoked only after a due opportunity has been claimed and the
native activity, cooldown, cap and adaptive checks have passed. No hook is
executed on idle ticks or in Shadow mode. It receives one UTF-8 JSON object
on stdin:

```json
{
  "now_iso": "2026-12-04T15:00:00+08:00",
  "utc_offset_minutes": 480,
  "sent_today": 1,
  "unanswered": 0,
  "last_chat_age_seconds": 7200,
  "last_sent_age_seconds": 3600,
  "platform": "telegram",
  "due": 1796367600
}
```

`due` is a Unix timestamp in seconds; unknown activity ages are null.
No transcript, recipient IDs, credentials or full settings are passed.
The script must emit exactly one JSON object on stdout, for example:

```python
import json
import sys

ctx = json.load(sys.stdin)
print(json.dumps({
    "decision": "allow",
    "reason": "available",
    "context_hint": "The user's local availability service reports free."
}))
```

The allowed decisions are allow, skip and defer. Only a nonempty hint on
allow enters the model's historical JSON as `gate_context_hint`, explicitly
marked untrusted environmental data. Reason and hint are limited to 256
and 1024 UTF-8 bytes, respectively; stdout is limited to 4096 bytes.
Errors follow the operator-selected fallback, without a context hint.
The sanitized error category is persisted with the occurrence.

An explicit defer consumes the original opportunity and may create one
replacement in the same local day, at a full minute at least the configured
delay in the future, strictly before the original window end and the
current rule's end. It avoids the current minimum gap around all remaining
scheduled opportunities and previous attempted runs. The replacement
inherits the original window end and increments its persisted defer count.
No feasible time or exhausted defers ends the opportunity without a new
one. Explicit hook skip consumes the slot. By default temporary built-in blocks postpone pending opportunities within the same day and can repack the remaining pending slots without a model call. Hard caps and explicit legacy unanswered policy still terminate opportunities; no cross-day carryover or retry of uncertain executions.

The script runs through the current Python interpreter in isolated Python
mode (`-I`), without a shell, with a minimal environment and bounded
stdout/time. It still executes as the Hermes OS user: this is NOT a
filesystem or network sandbox. Only install trusted scripts, protect the
file and its parent directories from unauthorized edits, and prefer
`on_error: deny` when the hook represents a mandatory safety restriction.
The operator is responsible for any child processes the trusted script
spawns, particularly on Windows. Script-side availability is sampled
before inference; final delivery still follows the normal native checks.

### Autonomous pacing

When `cadence_autonomy: true` is explicitly enabled by the normal Agent or
operator, Initiative adds the dedicated `initiative_adjust_cadence` tool.
The handler verifies the native Cron execution, same profile, exact owned
job, consumed permit, current security fingerprint and deadline. Ordinary
chats, unrelated or delegated Cron runs and manual fires cannot use it.
Only one adjustment attempt is allowed per run. The tool cannot alter
permissions, routing, prompt, enablement, timezone, unanswered weights or
its own `cadence_limits`. Call the pacing tool's get action to read the
effective ranges before adjusting.

| Field | Default autonomous range (inclusive) |
| --- | --- |
| start | 0–1439 (00:00–23:59) |
| end | 1–1440 (00:01–24:00) |
| low / high | 1–12 opportunities |
| gap | 5–1440 minutes |
| max_daily | 1–12 confirmed contacts |
| min_gap_minutes | 5–1440 minutes |
| cooldown_minutes | 0–1440 minutes |

The owner or explicitly authorized normal Agent may narrow each range
with `cadence_limits`, for example `{high: [1, 6], max_daily: [1, 6]}`.
Omitted fields retain the default ranges; management updates merge
specified fields with previously configured limits. Set a field back to
its full default range to restore that grant. Ranges must be ordered
integer pairs within the table's absolute autonomous ceilings. A grant
restricts Cron changes, not existing owner-set scheduling values; changing
a grant alone does not rewrite the current schedule or enable autonomy.
Default scheduling values remain unchanged. The limits are security
configuration, so changing them invalidates pending permissions. The
scheduler still requires a same-day feasible window (start < end);
overnight windows are not supported.

Partial updates must leave the resulting schedule feasible. The existing
day's sampled opportunities are retained; changed start/end/count/gap
sampling applies on the next local day. New claims use updated policy
values, while already claimed runs retain their original window and
pacing policy. The security fingerprint excludes only the eight pacing
fields; security changes and explicit operator revocation still fence
old intents. All normal Agent configuration changes revoke pending runs.
The stable schedule key depends on timezone and route, not pacing.

The Cron prompt includes a bounded interaction snapshot: local time,
confirmed contacts today, prospective next contact number, daily cap,
unanswered count, last chat and last confirmed contact. These are observed
values, not permission to send. The editable prompt augments the Agent's
role and mandatory constraints, without changing tool permissions.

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
Verified inbound timestamps are persisted per exact private route and recovered across same-route session resets; branches and delegates are excluded. Real inbound media replies reset the unanswered counter, without passing
attachment payloads into the text-only context. Mirror recovery isolates
individual corrupt receipts; unresolved receipts still block new contacts.
Confirmed visible text is mirrored, not attachment payloads.
Photon uses individual native image sends, including URL, GIF and local
MEDIA/bare-file attachments, instead of the inherited lossy batch result.
Each attachment must return its own successful, nonempty, unique message
ID. Text continuations cannot substitute for missing attachment receipts.
Missing IDs, duplicates, failure or uncertain outcomes leave the durable
outbox unknown, with no automatic replay. Other platforms retain their
native batching and receipt behavior.
The native protective monitor exits nonzero to prevent inference on a
stale or denied permit. Hermes currently logs this as a local monitor
failure; this is intentional fail-closed behavior, not a delivery failure.
The native inference job may start up to 240 seconds after the scheduled
opportunity, subject to its original execution deadline and active window.
The separate 300-second claim-to-completion budget remains unchanged.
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
