# mcp-anyclient

Your MCP server works in Claude, then breaks in Cursor or ChatGPT, and the
error doesn't say why. mcp-anyclient checks the server against the known limits
of each AI app and tells you, app by app, what will break, what happens there,
how to fix it, and where that limit is written down.

```
$ mcp-anyclient examples/tools-with-problems.json --server-name google_workspace_admin \
    --apps claude-desktop,chatgpt,cursor,vscode,codex
mcp-anyclient 0.1.0 (app limits last checked 2026-12-26)
server:  examples/tools-with-problems.json (saved tool list)
name:    "google_workspace_admin" (from --server-name)
tools:   3 tools, tools/list 0.8 KB (estimated)
note:    Read from a saved file, so start-up time, sign-in and server
         capabilities were not checked unless the file includes them.

  Claude Desktop / claude.ai  BREAKS  (1 finding)
  ChatGPT                     WORKS, WITH PROBLEMS  (2 findings)
  Cursor                      BREAKS  (2 findings)
  VS Code (Copilot)           ok
  Codex CLI                   WORKS, WITH PROBLEMS  (1 finding)

[BREAKS] Claude Desktop / claude.ai - Argument name the Claude API refuses
  (CD-PROPKEY)
    list_messages: argument '$filter', '$top'
  What happens: Every message fails with "400 ... Property keys should match
    pattern '^[a-zA-Z0-9_.-]{1,64}$'" while the server is connected, because
    all tools go with every request. Seen on Claude Desktop 1.18286.2 (Jul
    2026).
  Fix: Rename the argument (for example $filter to filter, StartTime< to
    start_time_before) and map it back on the server.
  Source: G-AI issue #4: Claude Desktop 1.18286.2 fails every request with 400
    (issue, 2026-07-08) https://github.com/JanGoebel/G-AI/issues/4
  Source: twilio-labs/mcp issue #53: one bad argument name breaks every
    message (issue, 2026-02-08) https://github.com/twilio-labs/mcp/issues/53

[BREAKS] Cursor - Server name + tool name over 60 characters  (CURSOR-NAME-60)
    create_pull_request_review_comment_reply: 22 + 40 = 62 characters
  What happens: Cursor counts the server name you gave in mcp.json plus the
    tool name, and tools over 60 characters in total are dropped.
  Fix: Shorten the tool names, or give the server a shorter key in
  ...
```

Exit code is `1` when something breaks, so it drops into CI.

## Why

Every AI app reads your tool list a little differently, and most of the rules
aren't in any spec:

- **Cursor** drops a tool when the server's name in `mcp.json` plus the tool
  name is over 60 characters. So the same server works or breaks depending on
  what the user named it.
- **Claude Desktop** fails every message, for every server, when one tool has an
  argument named like `$filter` or `StartTime<`.
- **ChatGPT** won't set up an app whose `tools/list` is over 3 MB, and asks the
  user to confirm every call to a tool that has no `readOnlyHint`.
- **VS Code** refuses the chat request once more than 128 tools are on.
- **Gemini CLI** renames tools to `mcp_<server>_<tool>` and cuts the middle out
  of anything over 63 characters, so two tools can end up with the same name.
- **Codex** gives a server 10 seconds to start and shrinks big schemas until
  required fields go missing.

These come from vendor docs, staff replies on vendor forums, GitHub issues and
measured tests. Each rule in mcp-anyclient carries its source and date, so you
can check it yourself and see when it was last confirmed.

## What it checks

It looks at your tools the way each app does: names (with the server name the
app adds), argument names, schema shapes, sizes, tool counts, annotations,
start-up time, the `listChanged` capability, server instructions and whether
the server signs users in with OAuth.

Apps covered: Claude Code, Claude Desktop and claude.ai, the Claude API, ChatGPT,
Cursor, VS Code with Copilot, Gemini CLI, Codex CLI and the OpenAI API.

Severity:

- **breaks**: the app refuses the server or the tool, or every request fails.
- **risk**: broke on a named version or in one public report, not confirmed on
  current builds.
- **degrades**: it works, but the model sees something wrong (cut descriptions,
  lost enum values, rounded numbers).
- **note**: worth knowing; nothing fails.

## Install

It isn't on PyPI yet, so install it from GitHub:

```
pipx install git+https://github.com/mahabub407/mcp-anyclient
```

or `pip install git+https://github.com/mahabub407/mcp-anyclient`.

Pure Python standard library, no dependencies, Python 3.9+. Or run it from a clone:

```
PYTHONPATH=src python -m mcp_anyclient --help
```

## Use

Check a local server by starting it (put the command after `--`):

```
mcp-anyclient --server-name github -- node build/index.js
mcp-anyclient --server-name time -- uvx mcp-server-time
```

Check a remote Streamable HTTP server:

```
mcp-anyclient --url http://localhost:8000/mcp
mcp-anyclient --url https://mcp.example.com/mcp --header "Authorization: Bearer $TOKEN"
```

Check every server in an app's config, using the names in that config:

```
mcp-anyclient --config ~/.cursor/mcp.json
mcp-anyclient --config ~/.claude.json
mcp-anyclient --config .vscode/mcp.json --only github
mcp-anyclient --config ~/.codex/config.toml     # Python 3.11+
```

For Claude Code, `--config` checks both top-level `mcpServers` and each
`projects.<folder>.mcpServers` section. Review the commands in all projects
before running them. `--only github` selects every server named `github`,
even if several projects use that name. Reports show the project separately
(`server.project` in JSON), so the folder never counts toward name limits.
Names in `projects.<folder>.disabledMcpServers` are skipped with a message
for that project only. Local project servers start in the project folder
if it exists, otherwise in the directory you ran the command from. An
explicit `cwd` takes precedence; relative paths resolve from the project folder.

Check a saved `tools/list` answer, or save one for CI:

```
mcp-anyclient tools.json --server-name github
mcp-anyclient --save tools.json -- node build/index.js
```

With `--config mcp.json --save tools.json`, the file keeps every server's
name and project. Run `mcp-anyclient tools.json` to check each one separately
without starting the servers again.

Useful options:

- `--server-name NAME`: the name users give your server in their config. Cursor,
  Claude Code and Gemini CLI count it in every tool name, so pass the one your
  README tells people to use. When a name is too long, the report says how long
  it can be.
- `--apps cursor,chatgpt`: only these apps.
- `--fail-on risk`: also fail on risks (choices: breaks, risk, degrades, note, never).
- `--format json` or `--format markdown`.
- `--list-rules`: every limit on file, with its sources.

It never calls a tool. It sends `initialize`, `notifications/initialized` and
`tools/list` (every page), and for HTTP servers, when you pass a token, one more
`initialize` without the token to see whether the server asks for OAuth.

## In GitHub Actions

```yaml
- uses: mahabub407/mcp-anyclient@main
  with:
    command: node build/index.js
    server-name: github
    apps: claude-code,cursor,chatgpt,vscode
```

Inputs: `tools-file`, `command`, `url`, `config` (one of these), `server-name`,
`apps`, `fail-on`. The findings also go to the job summary.

## The limits on file

Last checked 2026-12-26. The list lives in
[`src/mcp_anyclient/rules.json`](src/mcp_anyclient/rules.json); `--list-rules`
prints it.

| App | Limit | Severity | Source |
|---|---|---|---|
| Claude Code | Full tool name over 128 characters | breaks | [docs, 2026-12-26](https://code.claude.com/docs/en/errors) |
| Claude Code | Argument name the Claude API refuses | breaks | [docs, 2026-12-26](https://code.claude.com/docs/en/errors), [issue, 2026-07-08](https://github.com/JanGoebel/G-AI/issues/4), [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Claude Code | inputSchema with no root "type" | risk | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Claude Code | Two tool names that differ only by punctuation | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Claude Code | Tool declares outputSchema | note | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Claude Code | Integer argument that can go past 2^53 | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Claude Code | Server takes over 30 seconds to start | breaks | [docs, 2026-12-26](https://code.claude.com/docs/en/mcp) |
| Claude Desktop / claude.ai | Argument name the Claude API refuses | breaks | [issue, 2026-07-08](https://github.com/JanGoebel/G-AI/issues/4), [issue, 2026-02-08](https://github.com/twilio-labs/mcp/issues/53) |
| Claude Desktop / claude.ai | outputSchema uses $ref/$defs, $schema, type null or const | note | [issue, 2025-12-08](https://github.com/modelcontextprotocol/mcpb/issues/174), [report, 2026-06-10](https://dev.to/martinhavel/your-mcp-server-passes-every-test-and-claude-still-rejects-the-tool-2oaa) |
| Claude API (direct tools) | Tool name the Claude API refuses | breaks | [docs, 2026-12-26](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools) |
| Claude API (direct tools) | Argument name the Claude API refuses | breaks | [issue, 2026-12-24](https://github.com/can1357/oh-my-pi/issues/24290), [issue, 2026-02-08](https://github.com/twilio-labs/mcp/issues/53) |
| Claude API (direct tools) | oneOf / anyOf / allOf at the root of inputSchema | breaks | [issue, 2026-05-31](https://github.com/anthropics/claude-code/issues/64113) |
| ChatGPT | tools/list over 3 MB | breaks | [issue, 2026-12-06](https://github.com/plannotator/talkto/issues/6) |
| ChatGPT | tools/list between about 1.8 MB and 3 MB | risk | [report, 2026-10-19](https://community.openai.com/t/chatgpt-mcp-setup-fails-with-full-output-schemas-but-works-when-shortened/1407766) |
| ChatGPT | Tool without readOnlyHint | degrades | [docs, 2026-12-26](https://developers.openai.com/api/docs/guides/developer-mode) |
| ChatGPT | Tool missing openWorldHint or destructiveHint | note | [report, 2026-04-17](https://community.openai.com/t/mcp-submission-blocked-each-mcp-tool-must-set-readonlyhint-openworldhint-destructivehint-despite-correct-server-config/1379193) |
| ChatGPT | Server signs users in with OAuth | risk | [report, 2026-09-25](https://community.openai.com/t/custom-mcp-connector-oauth-token-never-forwarded-401s-dont-trigger-re-auth-and-the-tool-list-is-frozen-per-publish/1400778) |
| ChatGPT | Server says its tool list can change | note | [report, 2026-09-25](https://community.openai.com/t/custom-mcp-connector-oauth-token-never-forwarded-401s-dont-trigger-re-auth-and-the-tool-list-is-frozen-per-publish/1400778) |
| ChatGPT | Server instructions over 512 characters | note | [docs, 2026-12-26](https://developers.openai.com/api/docs/guides/developer-mode) |
| Cursor | Server name + tool name over 60 characters | breaks | [staff, 2026-03-07](https://forum.cursor.com/t/google-gws-cli-tool-names-too-long/153918) |
| Cursor | Tool name with a dot shows a "will be filtered" warning | note | [staff, 2026-06-08](https://forum.cursor.com/t/mcp-tools-with-dots-in-names-show-will-be-filtered-warning-but-are-actually-callable-and-work-correctly/162723) |
| Cursor | Tool description over 6,500 characters | degrades | [staff, 2025-12-27](https://forum.cursor.com/t/notion-mcp-tools-descriptions-incomplete-truncated-in-cursor-causing-function-malfunctions/147465) |
| VS Code (Copilot) | More than 128 tools | breaks | [docs, 2026-12-26](https://code.visualstudio.com/docs/copilot/chat/chat-tools) |
| VS Code (Copilot) | Over 100 tools leaves little room under VS Code's 128 | degrades | [docs, 2026-12-26](https://code.visualstudio.com/docs/copilot/chat/chat-tools) |
| Gemini CLI | Name cut to fit Gemini's 64-character limit | degrades | [source, 2026-12-23](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/mcp-tool.ts) |
| Gemini CLI | Two tools end up with the same Gemini name | breaks | [source, 2026-12-23](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/mcp-tool.ts) |
| Gemini CLI | Server name over 64 characters or with unusual characters | risk | [docs, 2026-12-26](https://docs.cloud.google.com/mcp/known-issues) |
| Codex CLI | Server takes over 10 seconds to start | breaks | [docs, 2026-12-26](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| Codex CLI | More than 2,048 tools on one server | breaks | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | inputSchema of 14 KB or more | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | Root oneOf/anyOf next to "properties" | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | enum inside anyOf/oneOf in a schema over 5 KB | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | prefixItems tuple in inputSchema | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | Integer argument that can go past 2^53 | degrades | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| Codex CLI | Server says its tool list can change | note | [measured, 2026-10-10](https://m3.sineframe.com/blog/claude-code-vs-codex-mcp) |
| OpenAI API (function tools) | Tool name over 64 characters or with dots | breaks | [report, 2025-12-10](https://community.openai.com/t/clarifying-tool-name-rules-for-mcp-and-openai-apis/1365988) |

Where a limit has no public source, it isn't here. For example Cursor's current
tool count limit: staff say there is a per-model cap but give no number, so
mcp-anyclient doesn't guess one.

## How it compares

- [MCPJam inspector](https://github.com/MCPJam/inspector) lets you try your
  server in different client setups and see how it behaves. It isn't a list of
  each app's limits. mcp-anyclient is the other half: no model calls, just the
  rules, each with its source, so you know which limit you hit and why.
- [mcp-portability-lint](https://github.com/senor14/mcp-portability-lint)
  checks schema keywords for the Claude API and Gemini, with citations.
- [canimcp](https://github.com/princejain756/canimcp) checks Claude Code and
  Codex quirks from a measured corpus.
- [mcp-client-lint](https://github.com/udugebidiq751-tech/mcp-client-lint) and
  [pactox](https://github.com/jrsimog/pactox) lint schemas against provider
  profiles.

What mcp-anyclient adds: ChatGPT's limits (none of the above cover ChatGPT),
name checks that use the server name your users actually type, live checks of
the running server (wire size, start-up time, capabilities, OAuth), one verdict
per app, and a source and date on every rule.

## Tested how

- Every rule has a test that trips it and a test just inside its limit.
- The Gemini CLI renaming is a line-by-line port of `generateValidName`, tested
  against the expected values in gemini-cli's own test file.
- Live tests start real servers built with the official **Python SDK** (stdio,
  and Streamable HTTP with both SSE and JSON answers, with and without OAuth)
  and the official **TypeScript SDK**, serving tool lists that trip the rules:
  over 3 MB, 130 tools, a 10.5-second start, `$filter` arguments, dotted names
  and more.
- The official reference servers (`server-everything`, `server-filesystem`,
  `server-memory`, `mcp-server-time`, `mcp-server-fetch`, `mcp-server-git`) are
  checked on every CI run and must come back with no breaking findings, so the
  rules don't cry wolf.
- CI runs on Linux, macOS and Windows, Python 3.9 and 3.13.

Run the tests:

```
python -m pytest
# with the real-server tests too:
pip install mcp uvicorn
ANYCLIENT_NETWORK=1 SDK_DIR=/path/with/node_modules python -m pytest
```

## Keeping it current

Apps change their limits often. When you hit a limit that isn't here, or one
that has gone away, open an issue or a pull request with the source (docs page,
vendor reply, issue or a reproducible test). Rules without a source aren't
added.

## License

MIT
