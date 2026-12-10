<div align="center">

# Hermes Initiative

**Don't just respond. Take the initiative.**

Give your Hermes Agent the initiative to reach out — naturally, thoughtfully,
and on your terms.

![Status](https://img.shields.io/badge/status-beta-orange)
![License](https://img.shields.io/badge/license-MIT-blue)
![Release](https://img.shields.io/github/v/release/RavelloH/hermes-initiative?include_prereleases)
![Hermes Agent](https://img.shields.io/badge/Hermes-Agent-555555)

</div>

> [!NOTE]
> **Beta:** live delivery is opt-in. Use a compatible single-profile Hermes Gateway
> and an established private chat. Actual platform and model behavior may vary.

## Make it personal

Tell your Agent how you want it to reach out. It manages Initiative for you.

> “Check in with me two or three times a day, after lunch. Keep it casual,
> and don't interrupt me when we're already chatting.”

> “Talk to me less often this week, and don't ask about work.”

> “Stop proactive conversations for now.”

**Your Agent, your preferences.** Set the frequency, hours, conversation
style and topics in natural language, without manually editing schedules.

- **Natural timing** — Randomized opportunities within your preferred hours; temporarily blocked opportunities are postponed when feasible.
- **Context-aware** — Recent conversation and activity inform the Agent; unanswered contacts are advisory by default.
- **Still your Hermes** — The independent Agent inherits its configured role and memory.
- **Lightweight** — No inference before a scheduled opportunity; no full main-chat context reload.
- **In your control** — Pause, adjust or inspect the feature whenever you like.

## Install

Requires Hermes Agent with compatible persistence and Gateway APIs.
Start with Hermes v0.23.6 or another version that passes the compatibility check.

```sh
hermes plugins install RavelloH/hermes-initiative --enable
hermes initiative doctor
```

Enable the `initiative` toolset for your messaging Agent if it is not already
available, then reload the Gateway if necessary. For Docker, run the same
commands inside the Hermes container.

If you install manually, clone this repository into
`<HERMES_HOME>/plugins/initiative` and run
`hermes plugins enable initiative`.

In a private messaging conversation, ask the Agent to configure Initiative.
It can save your preferences and start or stop local inference for that
conversation. No manual chat-ID entry is required for this path.

> “Enable Initiative with actual proactive messages in this chat. Start with
> two opportunities a day, between noon and 10 PM.”

To pause, say “Stop proactive conversations.” Auto delivery can use the
last active eligible private route among explicitly linked channels;
existing fixed configurations retain their destination. Use the direct
`/initiative link`, `join`, and `confirm` flow to link private channels. See
[Configuration](docs/configuration.md) for details.
You can explicitly approve individual built-in or plugin toolsets and named MCP
services, or opt into main-agent toolset inheritance with exclusions. The default
is still an empty explicit allowlist. The configurable execution budget defaults
to 12 minutes with a nine-minute advisory wrap-up line. These permissions are
not a process sandbox; see [Configuration](docs/configuration.md) for boundaries.
Optional pacing autonomy with owner-configurable limits lets Initiative adapt future contact frequency
without changing its security permissions. Operators may also configure a
trusted external Python gate for availability checks, bounded deferrals,
and short environmental context; Agents cannot configure the gate.

**Nothing runs automatically on installation.** Enabling Inference Mode
may consume model quota. Delivery remains off unless explicitly enabled.
The experimental delivery path requires a single-profile Gateway and a
previously established, authorized private conversation.

## Modes

| Mode | What it does |
| --- | --- |
| Shadow | Simulates contact opportunities without model calls |
| Inference | Runs an independent Agent and records local results and usage |
| Live delivery (beta) | Reuses the running Gateway, native response rendering and confirmed assistant history; explicit opt-in only |

## Manage

Ask your Agent to change your preferences, or use the commands below.

```sh
hermes initiative doctor
hermes initiative status
hermes initiative inference-status
hermes initiative inference-remove
```

For an operator-managed Shadow Mode, set `shadow.enabled: true` under
`plugins.entries.initiative.settings` and run
`hermes initiative shadow-install`. Stop it with
`hermes initiative shadow-remove`.

For manual Inference configuration, see [Configuration](docs/configuration.md).
For beta.7 upgrades, see [beta.8 upgrade and acceptance notes](docs/upgrade-beta8.md).

To uninstall, stop both checkers and disable their settings before removing
the plugin. Already-running inference may finish.

---

<div align="center">

Built for Hermes Agent.

</div>

## License

Released under the [MIT License](LICENSE).
