# Coaching reference

[Back to the quick start](../README.md#quick-start)

See also: [storage, capture, tags, and review scopes](reference.md) and [goals, stats, and operations](reference-operations.md).

## Finding past coaching and relationship context

Search feedback bodies without remembering which entry they belong to:

```sh
commscoach feedback search --query "lead with the ask"
commscoach feedback search --query "ask" --person jdoe --limit 5
commscoach --json feedback search --query "10%"
commscoach feedback search --person jdoe --since 2026-09-01   # browse, no query
```

Feedback search uses literal substring matching that ignores case and accents, including literal `%` and `_` characters. It returns the newest feedback first (creation time, then ID), with a default limit of 20. `--since`/`--until` bound when the feedback was written, and `--oldest-first` reverses the order before the limit. `--person` matches people linked to the feedback's entry, case-insensitively; an unknown handle is an error. Omit `--query` to browse every note matching the other filters; a given query must contain non-whitespace text. `--limit 0` returns an empty result. Human output shows feedback and entry IDs plus a preview; JSON returns the existing feedback objects.

Search previews show an excerpt around the first matching passage, including matches in headings or late in a long note. Ellipses mark omitted text; JSON always contains the full body.

Find broader advice in stored reviews with the same literal body matching:

```sh
commscoach review search --query "lead with the ask"
commscoach review search --query "ask" --person jdoe --limit 5
commscoach review search --query "conflict" --tag work --json
```

Review search returns newest-first results (creation time, then ID), with a default limit of 20 and matching excerpts in human output. `--scope`, `--person`, and `--tag` combine with AND and have the same meaning as `review list`: they filter the review's stored scope, not the people or tags on its covered entries. Reviews about a deleted person remain searchable by their preserved handle; a handle that names neither a person nor any stored review is an error. Empty queries are rejected, `--limit 0` returns an empty result, and JSON returns complete review objects.

Revisit the experiments that came from a review:

```sh
commscoach review show 1 --with-goals
```

`--with-goals` includes all goals linked to that review, with their details, status,
and recorded outcomes. Active goals appear first; within active and closed groups,
goals are newest-first by creation time, then ID. Human output shows `(no goals)`
when none are linked. JSON adds a `goals` array only when the flag is supplied.

Before a conversation, see someone's notes, recent interactions, and active goals together:

```sh
commscoach person prep jdoe
commscoach person prep jdoe --recent 3 --reviews 1
commscoach person prep jdoe --include-general-goals
commscoach person show jdoe --recent 5
commscoach person show jdoe --recent 5 --with-feedback
commscoach --json person show jdoe --recent 5
```

`person prep HANDLE` combines private notes, all active goals linked to that person,
five recent interactions with full feedback, and two person-scoped reviews. Human
output puts goals before the interactions and shows each goal's full detail beneath
its title, so your current experiments are easy to act on. Override the counts with
`--recent N` and `--reviews N`; either accepts zero.
Its JSON output is the same as `person show HANDLE --recent 5 --with-feedback --reviews 2`
with the corresponding limits. General goals are excluded by default, and human
output counts the ones left out with the command that shows them. Add
`--include-general-goals` to include active goals with no linked person alongside
this person's active goals, newest-first. Human output labels these goals
`(general)`; JSON includes them in `active_goals`. This includes goals detached
by deleting their person. Closed goals and goals linked to other people are excluded.
Goal details are already present in JSON, so its shape is unchanged.

`--recent N` adds the latest N interactions by occurrence time (falling back to creation time), plus all active goals linked to that person. General goals and goals linked to other people are excluded. `--recent 0` shows no interactions but still includes active goals. JSON adds `recent_entries` and `active_goals` arrays only when this option is supplied; plain `person show` retains its existing output.

Add `--with-feedback` alongside `--recent N` to include full coaching notes beneath each interaction, oldest-first, or `(no feedback)` when there are none. In JSON, this adds a `feedback` array to each item in `recent_entries`. Without the flag, the existing output is unchanged.

Add `--reviews N` to include the latest N reviews scoped to that person, with their full bodies, newest-first (creation time, then ID):

```sh
commscoach person show jdoe --recent 5 --with-feedback --reviews 2
commscoach person show jdoe --reviews 2
```

This option works independently of `--recent`. It includes person-scoped reviews, not general or tag reviews that happen to cover an interaction with that person. Human output shows `(no reviews)` when none match; JSON adds a `recent_reviews` array only when `--reviews` is supplied. `--reviews 0` returns an empty array, and negative limits are rejected. Renaming a person's handle carries their review history into this view as well.

`person self HANDLE` marks an existing person as you (the coached self), moving the self flag from any previous self profile; create one directly with `person add HANDLE --self`. Coaching context requires a self profile.

`person rm HANDLE` reports how many private notes will be deleted, entry links
removed, and goals and person-scoped reviews detached before asking for confirmation.
Entries, feedback, goals, and reviews remain; person-scoped reviews keep the handle
as history. Deleting your self profile also explains that coaching context needs a
new self profile. `--yes` continues to bypass confirmation.

For a shorter terminal view, use `person prep HANDLE --brief`. It shows opening
prose previews of private notes, goal details, feedback, and reviews, each at most
180 characters. It includes the five newest active goals and only the latest
feedback note per interaction, reporting when more goals or feedback notes exist.
Goal title rows are shortened too. Commands beneath the previews open the full
records; an all-goals command appears when goals are omitted. These commands
preserve an explicit `--db` path and the all-goals command preserves
`--include-general-goals`. This is a text preview, not an AI summary. Existing
interaction/review count options still apply. Full prep and JSON remain complete.
Every interaction has a copyable `entry show ID --with-feedback` command,
including interactions that have no feedback yet.

Find a person's handle with `person list --query "John"`. This filters names and
handles using literal substring matching that ignores case and accents, retaining self-first,
then handle-alphabetical order. `%`, `_`, and `!` are literal characters; blank
queries are rejected. An unmatched query returns an empty list.

Add `person list --with-activity` to show each person's last logged interaction,
interaction count, and active goal count. It combines with `--query` and retains
the usual ordering. Dates use occurrence time, falling back to creation time;
people with no interactions show `(none)` and zero. Counts include only goals
linked to that person and exclude done or dropped goals. With `--json`, the flag
adds an `activity` object containing `last_logged_interaction` (UTC timestamp or
`null`), `interaction_count`, and `active_goal_count`. Without the flag, output is
unchanged.

Read the evidence behind a review with `review show ID --with-entries`, optionally
combined with `--with-goals`. This shows the full current text and metadata of its
surviving linked entries, in the review's existing entry order. It is not a snapshot
of the text at review creation. Deleted entries are omitted; if none remain, the
view says so. Review JSON already includes complete linked entries and is unchanged.

## Correcting stored coaching

Feedback notes and review bodies hold AI-generated text, so they are the records most likely to be wrong or badly worded. Both are now editable in place instead of forcing you to delete the whole entry:

```sh
commscoach feedback edit 1 --body "Good directness, but soften the opener."
commscoach feedback edit 1 --body @fixed.md
commscoach feedback edit 1 --body                 # opens $EDITOR with the current body
commscoach --yes feedback rm 1

commscoach review edit 1 --body "Corrected summary"
commscoach review edit 1 --body                   # opens $EDITOR with the current body
commscoach --yes review rm 1
```

`--body` follows the usual body-source convention — literal text, `-` for stdin, or `@PATH` for a UTF-8 file. Passing the flag with no value opens `$VISUAL`/`$EDITOR` pre-filled with the current text. An edit updates `updated_at` and leaves `created_at` alone.

`feedback edit --goal-check GOAL_ID=VERDICT` (repeatable) replaces the note's [goal checks](reference-operations.md#goal-checks-and-progress-trails) and `--clear-goal-checks` removes them, alone or together with `--body`; the corrected text and verdicts are stored together or not at all.

`review edit` rewrites the body only. A review's scope and covered-entry list are its provenance — the record of what it was generated from — so correcting either means deleting the review and storing a new one.

`feedback rm` and `review rm` prompt for confirmation; `--yes` works before or after the command.

## Skill integration

The skill is included in this repository at [skills/commscoach/SKILL.md](../skills/commscoach/SKILL.md). Install or link the `skills/commscoach` directory into your harness's skill directory, keeping the entrypoint named `SKILL.md`. The skill and these docs are not part of the built wheel, so keep a checkout of the repository for them. The skill calls `commscoach` through `PATH`; install the CLI using the [quick-start instructions](../README.md#install-globally) before invoking it.

The skill only runs when you invoke it (`/commscoach 42`, `/commscoach review recent comms`, or `commscoach coach`): its frontmatter sets `disable-model-invocation: true`, so its description is not loaded into unrelated conversations and Claude never starts it on its own. While it runs, `allowed-tools: Bash(commscoach:*)` lets it call the CLI without a permission prompt for each command; anything else still asks.

```sh
ln -s "$PWD/skills/commscoach" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/commscoach"
```

Maintain the skill in this repository alongside the CLI. Existing local paths can be preserved with symlinks to the repository's `SKILL.md`, so they continue to read the same source without maintaining separate copies. Recreate those links if you move the checkout.

Invoke the skill with an entry ID for entry-specific coaching, ask for a recent communications review, ask to catch up on uncoached entries, or ask "how am I doing?" Entry coaching uses `commscoach context <id>` and stores feedback via `commscoach --json feedback add <id> -`, passing one `--goal-check GOAL_ID=VERDICT` for each goal its Goal check section judges, so each verdict joins that goal's [progress trail](reference-operations.md#goal-checks-and-progress-trails). Each goal in the context carries a `check_summary` of earlier verdicts, and each prior note its `goal_checks`, so the coach can speak to momentum without double-counting an entry. Reviews use `commscoach review context` to gather entries, prior syntheses, and active goals; after storing the review, the skill creates its next experiments as linked goals and closes achieved or irrelevant goals only when the reviewed entries support that judgment.

Reviews may propose zero to three new experiments. When existing goals already
cover the useful next steps, the skill names those goals without creating duplicates.
Goals lacking relevant evidence in the reviewed slice are reported as not assessed
and left unchanged. New relationship-specific goals link to both the review and
the person, making them available in that person's conversation prep; broader
habits remain general goals.

For reviews and stats, requests such as "last quarter" use the previous completed
calendar period and report its explicit dates. For example, on October 4, 2026,
last quarter means July 1 through September 30, rather than a rolling 12-week window.

Both context commands include your self profile's private notes as `self.notes` (`null` when unset). Use them for durable coaching preferences, and edit or clear them with the existing person commands:

```sh
commscoach person edit me --notes "Help me be direct without sounding abrupt. Prefer short examples."
commscoach person edit me --notes            # edit existing preferences in $EDITOR
commscoach person edit me --clear-notes
```

Replace `me` with your self profile's handle. These notes are included even when the self profile is not linked to the entry.

Entry coaching history includes only interactions strictly before the target entry's occurrence time, falling back to creation time for entries without an occurrence date. Interactions at the same instant count as earlier when they were logged first (lower id), so two date-only entries from the same day still see each other in order. The newest matching interactions are selected before applying `--history`, then returned oldest-first. Notes, feedback, active goals, and prior reviews remain current coaching context, not snapshots of what was known at the time.

Each person in entry context also has a `history_summary` with `limit`, `count`, `total_count`, and `truncated`. The total counts only eligible interactions before the target, so the coach can distinguish "three prior interactions exist" from "three of 27 were included." `--history 0` still reports these totals, and a person with no eligible history has `total_count: 0` and `truncated: false`.

Like review context, `context ENTRY_ID` accepts `--goal-limit N` (default 10).
Before applying the limit, goals for the entry's non-self participants come first,
then general goals, then other goals. Each group is newest-first by creation time,
then ID. Entries without non-self participants retain global newest-first ordering.
Goals remain globally eligible; the top-level `goal_summary` reports `limit`,
`count`, `total_count`, and `truncated`. `--goal-limit 0` returns no goals while
still reporting how many active goals exist. Increase the limit when you need a
complete goal assessment:

```sh
commscoach context 42 --goal-limit 20
```

The skill is [scope](reference.md#review-scopes)-aware. It derives the scope from how you ask — "how am I doing with @alice?" becomes `--person alice`, "how is my conflict tag trending?" becomes `--tag conflict`, "how did last quarter go?" becomes a `--since`/`--until` range — and passes the same axis flags to `review add` that it passed to `review context`, so the stored review records the slice it was generated from. It reports the stored scope back to you. A scope that matches nothing is reported as an answer rather than stored as an empty review.

### Rehearsing a conversation

Ask the skill to rehearse when you want to practice a difficult conversation rather than read a brief:

```text
/commscoach rehearse @jdoe "Ask for a raise"
```

The skill fetches `commscoach --json person prep jdoe --include-general-goals`, sets the scene in a few lines (who it will play, which goals it will watch for), and asks only for details it is missing. It then plays the other person one turn at a time and waits for your reply, reacting to what you actually say and pushing back where that person plausibly would. It is one plausible version of them, not a prediction. Coaching waits until you say "debrief" or the exchange reaches a natural close; the debrief quotes your own lines, says how you applied the relevant goals, offers one stronger line to try, and offers to replay the tricky moment. With no handle or little history, it works from the scenario you describe.

Rehearsal is read-only: it never logs the practice as an entry and never stores feedback, reviews, goals, or goal checks. A plain "prep me for my 1:1 with @jdoe" still produces a brief.

The skill also runs [`feedback edit` / `feedback rm` / `review edit` / `review rm`](#correcting-stored-coaching), but only when you explicitly ask it to change or remove a named record — never as cleanup inside another flow. Because it runs non-interactively it has to pass `--yes`, so it asks for confirmation in the conversation before either `rm`.

### Coaching from the terminal

`commscoach coach ENTRY_ID` opens Claude Code on `/commscoach ENTRY_ID`, so the coaching loop does not need a separate window; without an ID it picks the oldest entry still waiting for feedback (and says so), or reports that everything is coached. It needs the `claude` command on `PATH` and the skill installed as above. An explicit `--db` is passed along in the request so the skill reads the same journal. The command exits with Claude Code's exit code.

```sh
commscoach coach 42
commscoach coach                     # the oldest uncoached entry
commscoach coach 42 --print          # headless: print the coaching and exit
```

`--print` runs `claude -p` with only `Bash(commscoach:*)` allowed, so the skill can read context and store feedback but run nothing else. `COMMSCOACH_COACH_CMD` replaces the launcher: it is split like a shell command line, and a `{prompt}` word is replaced by the request (otherwise the request is appended, after `-p --allowedTools …` with `--print`).

After `log` on an interactive terminal with a launcher available, *Coach it now? [Y/n]* starts the same command for the new entry; any answer but yes (or Enter) skips it. `COMMSCOACH_COACH_PROMPT=0` turns the question off. It is never asked with `--json`, in a pipe, or when stdin is not a terminal.

The CLI brings each coaching note's *Try next time* items back later: in `log`, `person prep`, the home screen, and `recap`. It finds them under a Markdown heading containing "Try next time" (or "next time", "try this", "to practice"), so keep that heading when editing feedback by hand.
