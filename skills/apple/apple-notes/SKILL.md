---
name: apple-notes
description: "Manage Apple Notes via memo CLI: create, search, edit."
version: 1.0.1
author: Haneka Agent
license: MIT
platforms: [macos]
metadata:
  hermes:
    tags: [Notes, Apple, macOS, note-taking]
    related_skills: [obsidian]
prerequisites:
  commands: [memo]
---

# Apple Notes

Use `memo` to manage Apple Notes directly from the terminal. Notes sync across all Apple devices via iCloud.

## Prerequisites

- **macOS** with Notes.app
- Install: `brew tap antoniorodr/memo && brew install antoniorodr/memo/memo`
- Grant Automation access to Notes.app when prompted (System Settings → Privacy → Automation)

## When to Use

- User asks to create, view, or search Apple Notes
- Saving information to Notes.app for cross-device access
- Organizing notes into folders
- Exporting notes to Markdown/HTML

## When NOT to Use

- Obsidian vault management → use the `obsidian` skill
- Bear Notes → separate app (not supported here)
- Quick agent-only notes → use the `memory` tool instead

## Quick Reference

### View Notes

```bash
memo notes                        # List all notes
memo notes -f "Folder Name"       # Filter by folder
memo notes -s "query"             # Search notes (fuzzy)
```

### Create Notes

```bash
memo notes -a                     # Add a note (opens your $EDITOR)
memo notes -a -f "Folder Name"    # Add a note into a specific folder
```

`-a`/`--add` is a bare flag — it opens your `$EDITOR` to compose the note; it does
not take a title argument. Use `-f/--folder` to target a folder. Set `$EDITOR`
first (e.g. `export EDITOR=vim`).

`-a` is editor-driven and cannot be scripted — for non-interactive/agent writes use the osascript write recipe under "Write a note" below (works even when memo is installed).

### Edit Notes

```bash
memo notes -e                     # Interactive selection to edit
```

### Delete Notes

```bash
memo notes -d                     # Interactive selection to delete
```

### Move Notes

```bash
memo notes -m                     # Move note to folder (interactive)
```

### Export Notes

```bash
memo notes -ex                    # Export to HTML/Markdown
```

## Limitations

- Cannot edit notes containing images or attachments
- Interactive prompts require terminal access (use pty=true if needed)
- macOS only — requires Notes.app

## Fallback: osascript when `memo` is not installed

`memo: command not found` means the CLI is absent — do NOT install it just to read a note; drive Notes.app directly via AppleScript (needs Automation permission for the calling process). AppleScript is also the preferred write path for agents even when memo is installed, since `memo -a`/`-e`/`-d` are all interactive.

```bash
# Search by title — one keyword per whose-clause, name only (see pitfalls: a warm
# whole-store body scan measures ~2-4s, NOT a timeout; name-only is still fastest).
osascript <<'EOF'
tell application "Notes"
set out to ""
repeat with kw in {"KEYWORD1", "KEYWORD2"}
repeat with n in (every note whose name contains kw)
set out to out & kw & " | " & (name of n) & linefeed
end repeat
end repeat
return out
end tell
EOF

# Read full text of one note:
osascript -e 'tell application "Notes"
return plaintext of (first note whose name is "EXACT TITLE")
end tell'
```

Pitfalls:
- `(name of container of n)` raises error -1700 (class cntr won't coerce) — cast dates with `(x as text)` and skip folder names, or fetch `container` separately.
- `body`/`plaintext` are HTML/plain renderings; search terms must match the rendered text, not attachments. If `plaintext` is only a title plus U+FFFC (object replacement character), read `body` and attachment names: rich link previews can hide the only content in an HTML `href`. Read the direct link in the browser if needed; avoid sending private share URLs to third-party recovery services.
- Whole-store `whose ... body contains ...` (or several `or` clauses in one `whose`) times out on large libraries — filter on `name` only, one keyword per query, and give osascript commands a generous timeout (300s+ for body scans). Measured 2026-11-19 (store ~1085 notes, n=6): warm simple queries (count, name-contains) median ~163ms — NOT slow; the first query after app launch/cold start ~1.3s. So "slow even for simple queries" only applies to cold start and body scans; keep 300s+ timeouts for body scans, 60s suffices for warm name queries. Evidence: haneka-home/rotation-v2/growth/reports/evidence-20261119-notes-latency.json (DES-20261119-W1). UPDATE 2026-12-06 (HAI-Bench v0.3 re-measure, store 979 notes/22MB): warm single-clause `whose body contains` full-store scan measured 1.6–2.5s (NOT timeout); time grows ~20ms per match (object access per hit). "Body scans time out" only reproduced historically under cold start/multi-clause/sync contention — do not blanket-assume body scans are unusable warm; still prefer name-only for interactive use. A prebuilt SQLite FTS5 (trigram) index over exported plaintext gives 1–2ms ranked queries at 100% recall vs body-scan ground truth: see haneka-home/tools/notes-fts/notes_fts.py (full rebuild ≈70s).
- A note that merely quotes the target's title (e.g. a task-instruction note) matches `name contains` and may return first — fetch with `name starts with "EXACT PREFIX"` or `name is`, and confirm the returned title before trusting the content.
- Writing via osascript works reliably — see "Write a note" below; do not install memo just to write.
- A trailing verification expression (`count of characters of (plaintext of n)`) in the same tell block that just modified the note can fail with -1728 after the write already landed — never treat that error as a failed write; confirm by reading the plaintext tail back in a separate call. Right after creating a note, `plaintext of n` can throw -1728 even in a separate call — read back with `body of n` instead.
- Always parenthesize whose-clauses: `set n to (first note whose name is "X")` then read properties from `n`; unparenthesized `get plaintext of first note ... whose ...` misbinds the filter to the property and throws -1728.
- `first note whose ...` THROWS -1719 (invalid index) when nothing matches — an `if n is not nothing` guard never executes. For maybe-exists lookups (rename-or-create patterns) use `set xs to (every note whose name starts with "X")` and branch on `(count of xs) > 0`.
- After a bulk `delete` loop, an immediate recount in the NEXT osascript call can still show deleted notes (stale read while Notes processes deletions) — don't re-delete on that reading; recount once more (or compare total delta) before trusting 'still exists'. `delete` moves notes to 最近删除 (recoverable ~30 days).

### Write a note (agent path — works with or without memo)

Build the body as HTML (one `<div>` per line, empty line = `<div><br></div>`, escape `&`/`<`/`>`), save it to a file, then:

For a long Markdown document, do NOT hand-convert — run `scripts/md_to_notes_html.py in.md out.html` (handles headings, pipe tables → bordered `<table>`, bold/inline-code, lists, hr, fenced code → `<pre>`, blockquotes; escapes `&`/`<`/`>`). Notes renders the tables fine. Then:

```bash
osascript <<'EOF'
set theBody to read POSIX file "/path/body.html" as «class utf8»
tell application "Notes"
	set n to make new note with properties {name:"TITLE", body:theBody}
	return name of n
end tell
EOF
```

To place into a named folder, create it at app level first — `if not (exists folder "X") then make new folder with properties {name:"X"}` must NOT sit inside a `tell folder "X"` block (the folder does not exist yet) — then `make new note at folder "X"`. Verify by reading back (`count of characters of (plaintext of n)` plus head/tail; use `body of n` if plaintext throws -1728 right after creation). For long documents, also spot-check that key section headings survived: read once and test `if t contains kw` per keyword in an AppleScript repeat loop — catches silent mid-body truncation that head/tail alone miss. **Verify table-bearing docs via `body` (HTML), never `plaintext`**: Notes' plaintext rendering drops table cell text, so table keywords falsely MISS and the char count looks truncated — read `body of n` and keyword-test that instead; plaintext checks are only valid for prose content. Notes may normalize supplied HTML into nested `<b>`, `<span>` and font tags, so an exact combined heading string can stop being contiguous even when the text is present; verify several stable text fragments separately and inspect the body tail, rather than comparing serialized HTML. Notes repeats the title as the body's first line, and CJK plaintext char count is far below the source UTF-8 byte count — both are normal, not truncation.

### Append to an existing note (agent path)

Build the HTML the same way, then concatenate onto the body — and verify in a SEPARATE osascript call: a trailing `count of characters of (plaintext of n)` inside the same tell block that just rewrote the body can raise -1728 even though the write already succeeded, so the error alone does not mean the append failed.

```bash
osascript <<'EOF'
set theAppend to read POSIX file "/path/append.html" as «class utf8»
tell application "Notes"
	set n to (first note whose name is "EXACT TITLE")
	set body of n to (body of n) & theAppend
end tell
EOF
# verify separately by reading the tail back:
osascript -e 'tell application "Notes"
set t to plaintext of (first note whose name is "EXACT TITLE")
return text ((length of t) - 400) thru (length of t) of t
end tell'
```

## Folder classification and filing

Before saving a new note or task result, classify its subject and file it in the most specific **existing** Notes folder. Do not treat `小马互动` as the default folder, and do not create a new folder merely because the fit is unclear. If no existing folder is a reasonable semantic match, use `小马互动` as the fallback.

Workflow:
1. Read the live folder list directly from Notes.app so empty categories are visible: `osascript -e 'tell application "Notes" to get name of every folder'`. Use note listings (e.g. `memo notes`) to inspect contents, not as the sole folder inventory. Folder names can change, so the live list is authoritative; do not assume the examples below still exist.
2. Match by the material's subject, preferring a specific category over a generic one. Examples from the current filing system: agent architecture/engineering → `agent 技术栈`; API integrations → `api`; Avatar inspections → `Avatar结构巡检`; AI office tools → `Ai 办公`; AI intelligence/news → `AI情报`; AI monetization research → `AI赚钱调研`; local-model work → `本地大模型`; local apps → `本地应用`; frontier/trend research → `前沿研究雷达`; approvals → `审批单`; tools → `工具`; ideas → `点子`; seed-chain observations → `种子现行链路观测`; US-stock portfolio material → `美股持仓`; personal-life material → `personal`. Use `Research` for research that has no more specific research folder.
3. If more than one folder plausibly fits, inspect the candidate folder names and a few recent note titles; choose the closest topic match. Do not pick a folder solely because it is the first/default result.
4. If nothing fits, confirm `小马互动` exists in the live folder list and use it. If it is missing, do not silently create a category; report the mismatch and ask how to proceed.
5. Write into the selected folder, then read back the note and confirm both its content and containing folder. To verify the folder, fetch the container separately (`set c to container of n`, then `name of c as text`); do not use `name of container of n` inline. A successful write call alone is not verification.

For a task that continues an existing note, obey the established same-note append convention rather than creating a duplicate. Keep that note's current folder unless the user asks to reorganize it; if it is clearly misfiled, mention that instead of silently moving it.

## Rules

1. Prefer Apple Notes when user wants cross-device sync (iPhone/iPad/Mac)
2. Use the `memory` tool for agent-internal notes that don't need to sync
3. Use the `obsidian` skill for Markdown-native knowledge management
4. Memos double as task instructions and execution logs: when told 「执行/调研备忘录 X」 (the user's message may just be 「调研 <note title>」), locate the note by exact title, read its full plaintext as the spec (the note body IS the task spec, including any embedded sub-topics), execute it, then append a dated results section to the SAME note (user's standing convention — see "Append to an existing note").
5. User standing instruction: when task material or context is unclear, search Apple Notes (name-contains queries) before guessing or asking — the user keeps reference material there.
6. User standing filing instruction: every new note must go to its best-matching existing folder; use `小马互动` only when no appropriate folder exists.
