# ADR 0001: a connector's hourly limit queues instead of refusing, and only the owner raises it

Status: accepted, 2026-12-02. Issue: [#288](https://github.com/thorwhalen/crowsnest/issues/288).

## Context

A connector (claude.ai's, through hatchway's confined gate) queues messages for the owner's sessions with `crowsnest intent put tell SESSION --source claude-ai --max-per-hour N`. The gate pins both flags, so the connector cannot change them. Until now `put` refused a message once N from that source had been queued in the last hour.

The limit is a blast-radius control. The connector's conversation may have read text other people wrote, so a message may be a prompt injection. The limit bounds how many messages such a conversation can push into live sessions in an hour, while the other controls do the real work: the person's yes before each call, the note under every delivered message saying it authorises nothing, the courier's screen that can hold a message for a tap, and each session's own permission rules.

In voice use the owner decides quickly, and a conversation that asks a session a question and waits for the answer needs several messages in a few minutes. A low N is reached in ordinary use. The refusal then loses a message the owner has already said yes to, and the voice model has to explain the failure and remember to retry. The owner asked for three things: a higher limit (10 by default), one they can change securely from the phone, and never failing a dispatch: past the limit, a message waits its turn.

## Decision

1. **The limit queues; the courier enforces it.** `put` records the source's limit on the intent (`rate: {per_hour: N}`, 1 to 120) and accepts the message. The courier is the store's one consumer. Each tick it releases at most N of a source's messages in any rolling hour, oldest first by `at`. N is the owner's limit when one is set, otherwise the **smallest** rate the source's waiting messages carry, never above the default of 10 (`DFLT_LIMIT`), so a document can only lower it and an old or higher pin cannot raise it. Every message from a limited source is held to it, whether or not it carries a rate. The page's own source (`console`) is never limited: the owner's own channel stays open whatever happens to the others. A message that has to wait stays `queued`, and its status line gives its place in the queue (`waiting for the hourly limit (10 an hour from claude-ai): 2 ahead of it; room from about 18:05 UTC`). A later message never overtakes an earlier one. The release times are kept in the courier's own state, not in a document. A message is screened, held or delivered when its turn comes, exactly as before.
2. **The queue is bounded.** `put` refuses only when the source already has 3 × N messages waiting, or when the source queued 120 (`MAX_LIMIT`) in the last hour, whatever its limit. The second bound never binds under this courier (no limit is higher), and it keeps a courier that predates this change, which releases everything, to 120 an hour. The refusal names the queue (`waiting for the hourly limit`), and the canary reads it, like a waiting canary, as `busy`.
3. **The owner's limit overrides the pinned one, and it is asymmetric.** `crowsnest intent limit SOURCE N` writes a `kind: limit` document:
   - a lower N, or 0 (pause: nothing is released and everything waits), applies at the next tick;
   - a higher N is held for the page's Approve, through the same card and checks as a held message, and only an `approve` document of source `console` applies it. A raise is judged against the owner's limit, or else against the smallest rate a message carries, never the largest. Only one raise per source waits at a time: a further one from a sender is refused until the first is decided or withdrawn, while the owner's own request (from a shell, no source) replaces whatever waits. A later change supersedes a waiting raise, so a stale card can never undo a pause; a sender's change never supersedes the owner's own request.

   The approval covers the value as well as the words: the digest includes the `limit` field, and the courier applies a limit only if its words are exactly the text built from that value. Each limit document is applied at most once (its id is kept in state). The courier keeps the applied limit in its own state. Every change is logged as an event (`limit`) and pushed. N is between 0 and 120 (`MAX_LIMIT`).
4. **The default is 10**, pinned in the connector's gate profile (hatchway `claude-ai.toml`, and a machine's private profile that replaces that rule) and capped by the courier's `DFLT_LIMIT`. A higher pin takes effect only through the owner's raise. An owner's limit, once set, wins until it is changed again.

## Security argument

| Question | Answer |
|---|---|
| Can the connector raise its own limit? | No. Its gate pins `--source` and `--max-per-hour`, so no argument from the connector changes them. Its `message_limit` tool can lower or pause at once, but a raise only creates a card, and only one card per source at a time. An `approve` document whose source is not `console` is refused (tested). |
| Can a message to a session (from a peer or from the connector) raise it? | A session that runs `crowsnest intent limit X 50` on such a message only creates a card. The owner sees "set claude-ai's hourly message limit to 50" on their own page and can Decline it. A session that queues a message with a higher `--max-per-hour` widens nothing (the smallest rate decides) and cannot turn a raise into a lowering. Nothing raises the limit without that tap (each case is tested). |
| Where can the limit be raised from? | Only from the crowsnest page, behind the owner's login: a tap on the card. That works from the phone. It is the same yes, on the same surface, that already releases a held message. |
| Is it audited? | Each request is a document in the store, kept with its answer. Each applied change is an `event: limit` line in the event log and a push. The applied value and when it was set are in the courier's state. |
| Does queueing raise the delivery rate? | No. At most N messages a source sends are released in any hour, exactly as before. During a deploy in the wrong order (a server `put` before the courier), the second bound in `put` keeps it to 120 an hour. |
| What does queueing add? | Delayed delivery. A conversation could load up to 3 × N messages that go out over three hours. These stay visible (`held_intents` does not list them, but `intent status` and the page's console log do), can be withdrawn while they wait, are screened when they are released, and stop at once on a pause (`limit SOURCE 0`, which holds every message from that source, rated or not), which needs no tap. A waiting raise can be withdrawn by whoever asked. |
| What is not defended? | A process with write access to the store on the owner's machines (the courier's mirror, or the server's store) can write a `console` approval for a raise it created, as it already could for any held message (it cannot replay an applied one or change the value of one shown). That process has the owner's shell, which already reaches past every control here. The defended boundary is the connector and sessions acting through the tools they are given. |

## Alternatives considered

- **A separate GitHub repository as the queue**, polled every minute or pinged by an Actions workflow or a webhook. Rejected: the console store already is an outbox with exactly one consumer, so FIFO there is a sort, not a new system. Adding GitHub would add a write surface for the connector, latency, Actions minutes, and a second place where messages could get lost or duplicated.
- **A queue inside the connector's MCP server.** Rejected: the server holds no state and no secrets by design, since every call is one confined `ssh` to a gate. A queue there would need storage and a scheduler beside a component that is meant to be stateless.
- **Batching several instructions into one message** while the limit stays low. Kept only as the voice model's own choice. With the queue, nothing fails, so batching is no longer needed to avoid losses, and it makes a question to a session that answers back impossible.
- **Raising N in the profile and nothing else.** Rejected as the only change: it keeps a hard failure at whatever N is chosen, and a change would need a profile edit by someone with the server's shell.

## Toward a high limit: what would make it safe

The owner wants the limit much higher, or replaced by other protections. Research ([References](#references) below) supports four points.

1. **A detector is not a boundary.** "In security, 99% filtering is a failing grade" [2]. Adaptive attacks get past published injection detectors more than 90% of the time, and past prompting defences such as spotlighting 95–99% of the time. Stacking detectors does not fix this [12]. Meta presents its own Prompt Guard as "an additional layer" [10]. Spacing out the letters got 449 of 450 attacks past Prompt Guard 1 [11]. Guarantees come from system design, not from the model [5][6]: here, the person's yes, the tap, and each session's permission rules.
2. **A screen still pays for itself against opportunistic attacks** [12], if it has the right shape. That shape is a fresh, stateless model call with a fixed system prompt, no tools and no history, whose output is one label from a fixed set. This is the quarantined-LLM shape [1][6][7]. A rule in a long-running session's instructions has the opposite shape: it shares its context with the text it is meant to judge.
3. **The screen may only tighten.** It answers `hold` (a tap) or `refuse`, never "allow past another gate". The sender never sees the verdict or a score, because an attacker searches against that feedback [12]. Text is normalised before it is screened [11] and marked as data [8]. The courier already has this seam: `tick(screen=...)` and `[courier] owner_screen`, whose default is a regular-expression screen that holds destructive commands, secrets, encoded payloads, look-alike letters and instructions to ignore instructions. A model screen is a second implementation behind the same seam. Run on the subscription's headless `claude`, it adds no metered cost.
4. **A flat hourly limit is a blunt damage control** [13]. The threat it answers is a fan-out or a rapid series of messages from one conversation. Better limits answer that threat directly: a burst limit (about 3 a minute), a per-target limit (a new target session, or many messages to one, is held for a tap), and a high hourly ceiling kept as a backstop. Each holds the message rather than dropping it.

Recommendation: build the model screen and the burst and per-target limits behind the existing seams, as separate changes. (#290: the burst limit came first, `[courier] burst_per_minute`, since it holds nothing for a tap and so also covers a courier with `owner_screen = false`.) (#435: the per-session rule came next, behind a `limiter=` seam on `courier.tick` that runs its rules before the hourly limit and the burst. It makes a message wait rather than holding it for a tap, so it too covers `owner_screen = false`: at most K messages to one session in W minutes, and at most N new sessions a minute. Holding a new session's first message for a tap, where one can be tapped, is left for later. The same change closed two of this ADR's review notes: a release whose message sends nothing gives its room back, and a tick reads the intents folder once.) Then raise the default as far as the owner wants, with `intent limit`, which needs no code change. The queue built here stays the mechanism behind every limit.

Two rounds of independent adversarial review found, in the first draft, that a document's own rate could widen the cap or make a raise look like a lowering, that a pause skipped unrated messages, that the approval did not cover the value applied, that raises could flood the owner with cards, and that the deploy order mattered; and, in the fixes, that unrated messages escaped the floor, that the owner's page could be paused by a shell, that the hourly bound capped a raise at 30, and that a tap said a refused limit applied. Each is fixed above and has a test (`tests/test_courier_rate.py`).

## Consequences

- `put --max-per-hour` no longer refuses at the limit; callers that read the refusal must read the queue line instead. The only one is the canary, which is updated.
- The courier must run the new code before the gate's `put` does, or the limit stops being enforced for one deploy: update the machine that runs the courier first.
- Intents are now handled in the order they were queued (`at`, then id) rather than by id alone.

## References

1. Willison S. The Dual LLM pattern for building AI assistants that can resist prompt injection. 2023. [simonwillison.net](https://simonwillison.net/2023/Apr/25/dual-llm-pattern/)
2. Willison S. Prompt injection: what's the worst that can happen? 2023. [simonwillison.net](https://simonwillison.net/2023/May/2/prompt-injection-explained/)
3. Willison S. You can't solve AI security problems with more AI. 2022. [simonwillison.net](https://simonwillison.net/2022/Sep/17/prompt-injection-more-ai/)
4. Willison S. The lethal trifecta for AI agents. 2025. [simonwillison.net](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/)
5. Debenedetti E, et al. Defeating Prompt Injections by Design (CaMeL). arXiv:2503.18813. 2025. [arXiv](https://arxiv.org/abs/2503.18813)
6. Beurer-Kellner L, et al. Design Patterns for Securing LLM Agents against Prompt Injections. arXiv:2506.08837. 2025. [arXiv](https://arxiv.org/abs/2506.08837)
7. Willison S. Design Patterns for Securing LLM Agents against Prompt Injections (review). 2025. [simonwillison.net](https://simonwillison.net/2025/Jun/13/prompt-injection-design-patterns/)
8. Hines K, et al. Defending Against Indirect Prompt Injection Attacks With Spotlighting. arXiv:2403.14720. 2024. [arXiv](https://arxiv.org/abs/2403.14720)
9. Inan H, et al. Llama Guard: LLM-based Input-Output Safeguard for Human-AI Conversations. arXiv:2312.06674. 2023. [arXiv](https://arxiv.org/abs/2312.06674)
10. Meta. Llama-Prompt-Guard-2-86M model card. 2025. [Hugging Face](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M)
11. Robust Intelligence / Cisco. Bypassing Meta's LLaMA Classifier: A Simple Jailbreak. 2024. [Cisco blog](https://blogs.cisco.com/security/bypassing-metas-llama-classifier-a-simple-jailbreak)
12. Nasr M, Carlini N, Tramèr F, et al. The Attacker Moves Second: Stronger Adaptive Attacks Bypass Defenses Against LLM Jailbreaks and Prompt Injections. arXiv:2510.09023. 2025. [arXiv](https://arxiv.org/abs/2510.09023)
13. OWASP. LLM06:2025 Excessive Agency. [genai.owasp.org](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)
