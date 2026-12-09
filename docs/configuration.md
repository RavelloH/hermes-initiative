# Configuration

Initiative is disabled by default. The normal Agent can use
`initiative_manage` in its bound private messaging conversation to read or
update the configuration and start or stop inference. The tool cannot
change the destination to an arbitrary conversation. The independent Cron
Agent has no tools by default; the owner may explicitly approve individual toolsets or
configured MCP services, or opt in to main-agent toolset inheritance with exclusions.
Bounded pacing autonomy remains a separate opt-in. Direct operator edits to the local profile config remain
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
          delivery_mode: auto
          context_scope: linked_channels
          run_timeout_seconds: 720
          # soft_timeout_seconds: 540 # omit to derive from the hard timeout
          toolset_mode: allowlist
          enabled_toolsets: [] # e.g. [xumu_stickers, search, recalloom]
          disabled_toolsets: [] # additional exclusions in denylist mode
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
| defer_on_blocked | Default true: preserve pending opportunities blocked by activity, cooldown, minimum gap, temporary pause, unavailable runtime/channel, or safe pre-registration failures where feasible |
| pause_until | Optional owner-set UTC Unix seconds; 0 clears. Temporarily suppresses new decisions and delivery, without changing long-term schedule or enablement. |
| utc_offset_minutes | Fixed offset from UTC; no automatic daylight-saving adjustment |
| start / end | Active window, minutes after midnight |
| low / high | Minimum and maximum daily sampled opportunities, not guaranteed messages |
| gap | Minimum gap between sampled opportunities, in minutes |
| cooldown_minutes | Minimum time since recorded conversation activity, 0–1440 |
| prompt | Editable contact preferences, up to 8192 UTF-8 bytes |
| binding | Primary exact same-profile private route and management owner; optional thread_id |
| delivery_mode | auto selects the latest verified inbound route with a recent Gateway availability proof; fixed targets the primary binding. Existing configs without this field stay fixed. |
| linked_channels | Operator-only explicit list of additional exact private routes belonging to the same person; empty by default |
| context_scope | linked_channels (default) or channel (target history only); never arbitrary profile conversations |
| run_timeout_seconds | Claim-to-completion deadline in seconds, integer 60–3600; default 720 |
| soft_timeout_seconds | Advisory wrap-up time in seconds, integer 30 to hard timeout minus 1; default min(540, round(run_timeout_seconds × 0.75)) |
| toolset_mode | allowlist (default) or owner-authorized denylist |
| enabled_toolsets | Explicit approved individual built-in or registered plugin toolsets and enabled MCP services in allowlist mode; empty by default |
| disabled_toolsets | Additional excluded toolset or MCP names in denylist mode; empty by default |
| cadence_autonomy | Opt in to the separate, bounded Cron pacing tool; false by default |
| cadence_limits | Optional owner-authorized per-field ranges, within the autonomous ceilings below |

### Switching and linking channels

New configurations created through management default to `auto`.
Existing single-route configurations without `delivery_mode` remain fixed.
To link a second established private conversation belonging to the same
person, use direct Hermes slash commands:

1. In the primary private chat, run `/initiative link`.
2. In the new private chat, run the returned `/initiative join CODE`.
3. In the original primary chat, run the confirmation command returned in
   the new chat: `/initiative confirm CODE`.

The two codes are independent, single-use, and expire after ten minutes
from the original invitation. Only the primary owner may approve a link.
The candidate must already have a real, exact private Hermes session.
Configuration changes invalidate invitations; `/initiative cancel-link`
cancels the active invitation. Do not share pairing codes with other people
or paste them into model prompts. The normal Agent can explain these steps
but cannot perform the pairing through its management tool.

Use `/initiative channels` in the primary chat to list opaque channel IDs.
`/initiative unlink ID` removes a secondary. `/initiative primary ID` promotes
a linked route to primary (management owner and fixed delivery destination)
while retaining the former primary as a secondary. These changes revoke
pending runs and preserve the current enablement and schedule. A stopped
Initiative does not authorize an unrelated chat to rebind. Operators may
still edit the exact private bindings directly:

```yaml
delivery_mode: auto
context_scope: linked_channels
binding:
  source: photon
  chat_id: "EXACT_PRIMARY_CHAT_ID"
  user_id: "EXACT_PRIMARY_USER_ID"
  session_key: "EXACT_PRIMARY_SESSION_KEY"
linked_channels:
  - source: telegram
    chat_id: "EXACT_SECONDARY_CHAT_ID"
    user_id: "EXACT_SECONDARY_USER_ID"
    session_key: "EXACT_SECONDARY_SESSION_KEY"
```

Linking does not grant secondary management privileges. There is no automatic
identity matching by username or platform. All linked conversations must
belong to the same person. Unresolved delivery anywhere in the profile
blocks further contact instead of permitting cross-channel replay.

The scheduler uses a profile-scoped daily identity independent of primary
or delivery route. On upgrade, a unique existing daily plan is adopted in
place, preserving native run identities and the sampled budget. If several
legacy plans exist for the same local day, scheduling fails closed for that
day instead of resampling; the next day can use a new profile plan.
New days use the stable profile schedule key. Changes to the primary or
delivery mode do not create another daily budget.

Before inference, auto mode ranks exact authorized routes by verified inbound
user timestamps, with Gateway route proofs no older than 120 seconds when
live delivery is enabled. No eligible route means no inference. The target
and group revision are frozen for that run. Changes on any linked route
invalidate execution or delivery. The Gateway revalidates ownership,
admissibility and adapter identity before sending. No post-generation
channel switch or replay is permitted. An unreadable linked route defers
the group rather than silently treating that route as inactive.

Set `context_scope: channel` for target-only history; linked activity still
controls the shared cooldown, contact counts and stale checks. History is
bounded, chronological and follows same-route reset ancestry, not arbitrary
forks or unrelated private chats.

Only the primary owner may unbind, and only after removing all secondaries.
Unbind stops and clears the route; it relinquishes the binding. This assumes
one owner per Hermes profile. Already-started network sends cannot be recalled.

### Optional tools

For a response-preparation plugin such as `xumu-stickers`, set
`enabled_toolsets: [xumu_stickers, no_mcp]` or ask the normal Agent to do so.
`search` is accepted only when the Hermes toolset contains exactly
`web_search` and no nested bundles. Individual built-in categories such as `web`,
`browser`, `terminal`, `file`, `skills` and `memory` may now be
explicitly approved. Unknown toolsets, full platform bundles, direct
messaging, Cron management and Initiative management are rejected, including
known aliases/bundles exposing prohibited tools. The separate bounded
cadence tool remains available only with its existing owner opt-in.

An explicitly configured, enabled MCP server may be named as `recalloom`
or `mcp-recalloom`; both normalize to `mcp-recalloom`. Multiple explicitly
named servers can be selected, but no other MCP servers are implicitly
added. `no_mcp` is inserted for nonempty lists without an MCP selection
and removed when an explicit MCP is selected. Empty lists still grant no
tools. Disabled, unknown prefixed or ambiguous MCP names are rejected.

For wider autonomous exploration, explicitly opt into inheritance:

```yaml
toolset_mode: denylist
disabled_toolsets: [mobile_device, mcp-example]
```

Denylist mode uses Hermes' platform toolset resolver for the primary bound
channel when configured, otherwise CLI, plus globally enabled MCP services.
It excludes built-in prohibited names, unsafe aliases, owner exclusions
and global `agent.disabled_toolsets`. Exclusions can use bare MCP names or
`mcp-<name>`. All retained MCP names are explicitly materialized; when none
remain, the stored native job includes `no_mcp` so the scheduler cannot
implicitly restore them. A platform's full composite is never handed
directly to the native job. `enabled_toolsets` is retained but not used in
denylist mode; switching back restores explicit selection. The existing
default is allowlist, not denylist.

A toolset is a real permission grant, not a sandbox: audit all tools and
server-side write capabilities of each approved plugin or MCP server.
In particular, a general terminal, browser, delegated agent or external
MCP service can have independent network, file, credential or messaging
access. Prompt restrictions and toolset filtering do not constitute
process isolation and cannot guarantee that arbitrary code or external
services will never bypass delivery or alter schedules/configuration.
Exclude these capabilities or enforce isolation and least privilege at
the host/server level if that guarantee is required. The prompt states the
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
The stable schedule key is profile-scoped; each existing legacy day retains its original key to preserve execution identities.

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
The separate claim-to-completion budget defaults to 720 seconds, with
a 540-second advisory wrap-up line. The native prompt includes the local
start, soft deadline and hard deadline. A profile-local, read-only tool
result hook provides at most one advisory warning per execution/tier
(soft threshold and 90 seconds remaining); non-Initiative and multimodal
results are unchanged. No warning is guaranteed if no string tool result
arrives, and a deadline does not forcibly kill a running model or tool.
The existing delivery fence discards stale output; it is not a native
execution cancellation mechanism.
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


### Daily opportunity accounting and temporary pauses

The sampled daily budget is a target for decision opportunities, not a
guarantee of external messages. The checker postpones temporary pre-inference
blocks without invoking the model; it can repack pending slots to preserve the
maximum feasible number inside the same active window. No missed budget rolls
over to tomorrow. If a registration may already exist, it is never
automatically retried. Explicit policy skips, model silence and completed
local decisions are recorded separately.

To pause temporarily, configure `pause_until` as an absolute UTC Unix timestamp
in seconds, or 0 to clear. Expiry automatically restores eligibility without
changing the long-term cadence or granting permission. A normal Agent may
set this only on the owner's request. Autonomous pauses use the separately authorized grant described below.

`hermes initiative inference-status` (or the equivalent management tool)
reports today's planned, pending and claimed opportunities, locally completed
decisions, consumed execution permits, policy skips, terminal incomplete
opportunities, postponement count, next due time and recent delivery states.
A consumed permit is not proof that a model call completed. Cached channel
activity and candidate platform are reported separately; they are not a live
Gateway authorization. No status query calls a model.

### Recent proactive context

Up to 10 confirmed contacts and 4096 UTF-8 bytes of verified receipt text
are included separately from the 40-message/8192-byte chat projection.
Unconfirmed sends and raw generated attachment paths are not included.
An exact route + receipt message ID removes a duplicate from chat history;
matching text alone never removes a message. Media-only contacts are marked
without exposing attachment payloads. The field `user_contact_after` denotes
observed subsequent user interaction, not a semantic reply to that message.

### Operator-only delivery recovery

An unresolved delivery blocks new contacts across all routes. Inspect
`hermes initiative inference-status` for the exact run ID and state. Stop
and remove the Initiative checker before recovery; the run deadline must
have expired by at least 120 seconds, and no pending bridge intent may
remain. Recovery never resends a response.

```sh
hermes initiative inference-remove
hermes initiative inference-recover --run RUN_ID --resolution close --reason "Unable to verify delivery; do not replay"
hermes initiative inference-recover --run RUN_ID --resolution confirmed --confirmed-at UNIX_SECONDS --reason "Verified actual delivery"
hermes initiative inference-recover --run RUN_ID --resolution retain-confirmed --reason "Verified receipt, history mirror no longer possible"
```

Choose exactly one resolution for the unresolved run. `confirmed` is an
operator attestation of an unknown send and requires its observed delivery
time, not the recovery time. It counts toward pacing but creates no fabricated
platform receipt or chat history. `close` releases an unknown delivery without
asserting it was not delivered. `retain-confirmed` keeps a genuine receipt
and its original confirmation time without claiming its history was mirrored.
A still-sending record is not eligible for these commands. Recovery is
audited and terminal; it cannot rearm a run. Reinstall the checker explicitly
if desired. Do not resolve records you have not actually reviewed.

### Artifact retention

`auto_prune` defaults to true and `artifact_retention_days` defaults to 7
(1–365 days). The checker runs bounded maintenance at most once every 24
hours, verifying completed native jobs, terminal delivery, persisted usage
records and exact guard ownership before removing native job outputs and
unreferenced monitor scripts. Uncertain jobs, pending sends and unresolved
receipts are retained. Execution identities, usage, recovery audits and
outbox records remain durable. Diagnostic database compaction is deliberately
not part of this cleanup.

### Autonomous temporary pause

The operator or owner can explicitly grant `autonomous_pause_max_minutes`
(0–1440, default 0/disabled) together with `cadence_autonomy: true`.
The authorized Initiative Cron can use `initiative_adjust_cadence` with
`action: pause` and `changes: {minutes: N}` once per run. This affects future
opportunities only, never shortens or modifies the owner's `pause_until`,
and expires automatically. Revoking the grant invalidates the stored
autonomous pause. Long-term cadence is unchanged.

A native execution that has conclusively failed before consuming its model
permit can be replaced within the same active window. The original execution
identity remains terminal; a new pending opportunity is scheduled only when
the exact disabled, completed one-shot job and unchanged security configuration
are verified. Ambiguous native executions and consumed permits are never retried.


## Offline development acceptance

With a compatible Hermes source tree on PYTHONPATH and its Python environment,
run from the plugin repository:

```sh
python -m unittest discover -s tests
python tests/native_acceptance.py
python tests/native_budget_acceptance.py
python tests/native_plugin_acceptance.py
```

The budget acceptance installs into a disposable profile, tests real plugin
discovery, native job registration, the native tool-result transform entry
point, bound Cron execution identity, explicit MCP selection and the stale
delivery fence. It simulates elapsed time with fixture ledger timestamps,
not a live provider run. None of these scripts sends real messages.
