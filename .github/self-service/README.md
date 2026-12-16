# Self-service bot

Every automatic answer in issues and discussions comes from one workflow,
[`self-service.yml`](../workflows/self-service.yml). It runs the rules in
[`rules/`](rules) one after another, so each new issue or comment starts one
run instead of one per notice.

| Rule | What it does |
| --- | --- |
| `unsupported-mac.js` | Closes new issues about Macs older than anything BridgePatcher supports |
| `golden-gate.js` | Explains that macOS 27 and newer can't run on Intel/T2 Macs |
| `known-issues.js` | Answers everything listed in [`known-issues.json`](known-issues.json) |
| `issue-title.js` | Asks for a descriptive title |
| `ask-for-versions.js`, `ask-for-mac-model.js`, `ask-for-hackintosh-specs.js` | Ask for missing details and remove the request once they're added |
| `old-alpha.js` | Asks people on alpha 18 or older to update first |
| `applekeystore-timeout.js`, `safari-cryptex-panic.js` | Notices for the AppleKeyStore timeout and the Safari 27.2 panic (checks in `.github/scripts`) |
| `where.js` | Answers `/where <something>` and "where can I find ...?" questions |

The T2 status bot runs as a second job in the same workflow.

## Adding a known issue or question

Add an entry to `known-issues.json`. No workflow change is needed.

```json
{
  "id": "short-unique-id",
  "title": "What the issue is (for maintainers)",
  "match": { "all": [
    { "regex": "sks\\s+timeout" },
    { "version_below": "4.0.0.2003000", "if_unknown": false }
  ]},
  "reply": ["Hi @{login}, ...", "", "Please update: {latest}"],
  "labels": ["fixed-in-newer-version"]
}
```

Conditions (they can be nested):

- `{"regex": "...", "flags": "i", "in": "text"}`: `in` is `text` (the comment, or the
  whole post for a new issue/discussion), `post`, `title` or `body`. Flags default to `i`.
- `{"version_in": ["4.0.0.17002", ...]}`: a mentioned version is one of these.
- `{"version_below": "4.0.0.18003", "if_unknown": true}`: the patcher version the
  person mentions is older; `if_unknown` decides what happens when none is mentioned.
- `{"all": [...]}`, `{"any": [...]}`, `{"not": {...}}`.

Optional fields:

| Field | Default | Meaning |
| --- | --- | --- |
| `events` | all | e.g. `["issues.opened", "issue_comment.created"]` |
| `issues`, `discussions` | `true` | Where the entry applies |
| `comments` | `"anyone"` | `"author"`: only the thread author's comments, `"none"`: only the post |
| `skip_maintainers` | `true` | Ignore posts and comments by owners, members and collaborators |
| `skip_labels` | `["bot-ignore"]` | Threads with these labels are left alone |
| `once` | `"thread"` | `"person"`: answer each person once per thread |
| `marker` | `<!-- known-issue:ID -->` | Hidden marker that stops the bot from answering twice |
| `labels`, `label_style` | none | Labels to add (issues only), e.g. `{"color": "D93F0B", "description": "..."}` |
| `close` | `false` | Close the issue as "not planned" |
| `version_found`, `version_missing` | empty | Text for `{version_text}` (`{version}` works inside `version_found`) |

Placeholders in `reply`: `{login}` (who triggered it), `{author}` (thread author),
`{version}`, `{version_text}`, `{releases}`, `{latest}`, `{repo}`.

## `/where`

Anyone can comment `/where <something>` in an issue or discussion, for example
`/where verbose`, `/where auto updates` or `/where build_efi`. The answer lists
the window, tab and section, the description shown in the app, and a link to
the source line. Questions like "where can I find the boot picker option?" or
"Wo finde ich die Update-Einstellungen?" are answered on their own when a
setting or button matches clearly.

The index comes from [`self_service_index.py`](../scripts/self_service_index.py),
which reads the GUI code with `ast` on every run. New settings in the Settings,
OpenCore or macOS Configuration windows show up by themselves. A new window
needs one line in `SCREENS` there, saying how to get to it.

