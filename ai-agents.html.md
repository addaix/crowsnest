# For AI agents

`crowsnest` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Skills

Skills are folders holding a `SKILL.md` (the [Agent Skills](https://agentskills.io) format): a description that tells an agent when to use it and a body with the procedure. Install one into your agent with `gh skill` (any host: `--agent claude-code`, `copilot`, `cursor`, `codex`, `gemini`), or use the copy bundled in the wheel.

### `crowsnest`

Be the one session that watches the user’s other Claude Code sessions. Use when the user asks what their sessions are doing, which session is waiting on them, whether anything finished or got stuck, what a particular session just said or was asked, to ask a live session a question, to watch their sessions and tell them when something needs them, or to notify them when a session finishes. Triggers on: ‘what are my sessions doing’, ‘is anything waiting on me’, ‘which sessions need me’, ‘did X finish’, ‘what is X doing’, ‘what did X say’, ‘was my question answered’, ‘what did X answer’, ‘repeat the answer’, ‘I asked earlier’, ‘ask X what it is doing’, ‘watch my sessions’, ‘tell me when X is done’, ‘which session did X’, ‘what happened in X’, ‘catch me up on my sessions’, ‘be my crowsnest’, ‘act as my lookout’. Answers with `crowsnest triage` (what needs the user) and `crowsnest questions --all-homes` (their questions and replies). Read-only: it never closes, kills, or writes into another session.

```bash
gh skill install addaix/crowsnest crowsnest --agent claude-code
```

Source: [`crowsnest/data/skills/crowsnest`](https://github.com/addaix/crowsnest/tree/HEAD/crowsnest/data/skills/crowsnest) (bundled with the pip package).

### `crowsnest-dispatch`

Hand a corpus of work to a Claude Code session instead of doing it yourself. Use when the watching (crowsnest) session is asked to start work somewhere, when a conversation about one project has run long enough to belong in that project’s own session, or when an existing session should be given the next thing to do. Also use in ANY session whose task spans several repositories or needs a long implementation: the user prefers one session per corpus and a small current context. Triggers on: ‘start a session in X to do Y’, ‘get someone working on this’, ‘have X do the next issue’, ‘spin up a session for’, ‘tell the parser session to’, ‘hand this off’, ‘who should do this’, ‘take this over to that repo’. Covers naming, scoping (cwd and add-dirs), the model, the brief, spawning, subscribing to the finish, recording it. Also the token burn (‘token burn’, ‘burn the allowance’): see references/token-burn.md.

```bash
gh skill install addaix/crowsnest crowsnest-dispatch --agent claude-code
```

Source: [`crowsnest/data/skills/crowsnest-dispatch`](https://github.com/addaix/crowsnest/tree/HEAD/crowsnest/data/skills/crowsnest-dispatch) (bundled with the pip package).

### `crowsnest-report`

Turn the session roster into one readable page, publish it where the user can open it on a phone, and act on the comments they leave on it. Use when the watching (crowsnest) session is asked for something readable, shareable or phone-friendly rather than a terminal roster, when the user wants a link to check on their sessions from elsewhere, or when a comment arrives on a published report. Triggers on: ‘give me a page’, ‘make me a dashboard’, ‘something I can read on my phone’, ‘send me a link’, ‘publish the status’, ‘share this with me’, ‘update the report’, plus any comment or reply notice on a report you published.

```bash
gh skill install addaix/crowsnest crowsnest-report --agent claude-code
```

Source: [`crowsnest/data/skills/crowsnest-report`](https://github.com/addaix/crowsnest/tree/HEAD/crowsnest/data/skills/crowsnest-report) (bundled with the pip package).

### `crowsnest-worker`

Answer a status request from the user’s watching (crowsnest) session, and keep this session’s ledger. Use whenever a cross-session message arrives asking what you are doing, what you were last asked, what you are blocked on, or for a status line — and whenever you finish a unit of work worth recording, when another session gives you an order, or before you report to another session. Triggers on: ‘status request from’, ‘reply in at most five lines’, ‘what are you working on’, ‘what do you need from the user’, ‘report to ’, ‘update your ledger’. Every session on this machine may be asked, so this skill is installed everywhere.

```bash
gh skill install addaix/crowsnest crowsnest-worker --agent claude-code
```

Source: [`crowsnest/data/skills/crowsnest-worker`](https://github.com/addaix/crowsnest/tree/HEAD/crowsnest/data/skills/crowsnest-worker) (bundled with the pip package).

The bundled skills are also on disk after `pip install crowsnest`, under the package’s `data/skills/` directory; link them into an agent without network access with `skill link-skills <that directory>`.

## Subagents

Subagents are Markdown files with a frontmatter (`name`, `description`, `tools`) and a system prompt as the body. Copy one into your project’s `.claude/agents/` (or your agent host’s equivalent) to delegate the task it describes.

### `crowsnest-scout`

Reads the user’s live Claude Code sessions with the `crowsnest` command in a fresh context and returns a short page: what is waiting on the user, what just finished, and what is working — never the raw command output. Invoke whenever the user asks what their sessions are doing, which need them, whether one finished, or what one was asked or said. Read-only: it never messages, kills, or writes into another session.

Source: [`crowsnest/data/agents/crowsnest-scout.md`](https://github.com/addaix/crowsnest/tree/HEAD/crowsnest/data/agents/crowsnest-scout.md); tools: `Bash`.

## Instruction files

Files agents read before working in this repository.

- [`.claude/CLAUDE.md`](https://github.com/addaix/crowsnest/tree/HEAD/.claude/CLAUDE.md): read by Claude Code

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://addaix.github.io/crowsnest/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`crowsnest.md`](https://addaix.github.io/crowsnest/crowsnest.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://addaix.github.io/crowsnest/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)
