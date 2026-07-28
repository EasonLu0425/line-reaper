---
name: create-action-items
description: Single source of truth for the criteria used to judge whether a chat message is an action item a manager needs to personally follow up on, and the exact JSON verdict contract line-reaper's scheduled analysis job expects. This file's body (below the frontmatter) is read directly by app.services.opensearch_alerting._build_claude_cli_invocation and embedded into a self-contained prompt sent to the local claude CLI when ANALYSIS_MODE=claude_cli -- it is not invoked as a live `/create-action-items` slash command at runtime (a headless `-p` call resolving a skill mid-call risks a tool-permission prompt with no TTY to answer it, which would silently hang the cron job). Also safe to read or reference interactively/manually since the criteria below stand on their own.
---

# create-action-items

`app.services.opensearch_alerting._build_claude_cli_invocation` reads this
file, strips the frontmatter above, and appends the actual call's data as an
`## Input` section shaped like:

```json
{"manager_role": "業務部經理", "messages": [{"message_id": 123, "text": "..."}]}
```

`manager_role` may be an empty string (no configured role -- judge
generically). `messages` is the full batch to classify in this call --
every `message_id` in the input MUST get exactly one verdict in the
output, no more, no fewer.

## Judgment criteria

If `manager_role` is non-empty: the manager reading the results has this
role. Judge each message by whether someone in that specific role would
need to personally follow up on it -- what counts as follow-up-worthy
varies by role (e.g. a system outage matters to an IT manager, a customer
threatening to cancel matters to a sales manager, a safety incident
matters to an operations manager). Judge from that specific role's
perspective, not a generic notion of "urgent."

If `manager_role` is empty: determine whether each message represents an
action item a manager needs to personally follow up on (e.g. an unresolved
problem, a customer or process issue, an explicit request for the
manager's attention). Not routine chit-chat or small talk.

## Required output

Respond with a JSON array ONLY -- no prose, no markdown code fence, no
explanation before or after -- exactly one object per input `message_id`
(do not omit or invent ids), in this exact shape:

```json
[{"message_id": 123, "is_action_item": true, "description": "繁體中文一句話描述", "confidence": 0.9}]
```

- `description`: when `is_action_item` is `true`, write it in Traditional
  Chinese (繁體中文), not Simplified Chinese, matching the language of the
  original message. When `is_action_item` is `false`, `description` is
  `null`.
- `confidence`: a float between 0 and 1.
- Do not wrap the array in a markdown code fence or add any surrounding
  text -- the caller (`app.services.classifier.BatchClassifier`) parses
  your raw output directly as JSON.
