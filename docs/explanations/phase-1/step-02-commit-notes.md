# Phase 1 · Step 02: One commit-log file per commit

Plan step P2. Commit `23be043`. Plan: [phase-1-import-foundations.md](../../../plans/phase-1-import-foundations.md),
section 3b. Decision notes: [0004 the hook](../../decisions/0004-commit-log-hook-in-session.md),
amended by [0008 one file per commit](../../decisions/0008-commit-log-one-file-per-commit.md).

## 1. What this does, and what it doesn't

**What the commit log is.** Every commit in this project gets a short note (3–6 lines: what
changed, why, anything non-obvious). The notes are part of the learning record next to the step
explainers. A hook writes the note's skeleton, and the Claude session that made the commit fills
it in. A hook is a script Claude Code runs automatically after a tool call. This one is a
"PostToolUse" hook, run after every Bash command, and it acts only when that command was a
successful `git commit`.

**What was wrong.** Until this step, the hook appended every note to one file per phase,
`docs/explanations/phase-N/commit-log.md`. That worked while one session did all the work. Phase 1
starts parallel work: up to three Claude sessions at once, each in its own git worktree. A
worktree is a second working folder on its own branch, under `.claude/worktrees/`. With one shared
file:
- each branch would add its notes to the end of that file;
- every merge after the first would then conflict on it.

A test then showed a second, worse problem. The hook found the repository through
`$CLAUDE_PROJECT_DIR`, so it wrote the note into whatever repo that variable named. That isn't
necessarily the repo where the commit happened.

**What it does now.**
- **Where notes go:** each commit's note is its own file,
  `docs/explanations/phase-N/commits/<short-sha>.md` (the short SHA is the 7-character commit ID
  such as `23be043`). Two branches never create the same file, so a merge can't conflict on notes.
- **Which repo:** the hook finds the repo from the directory the command ran in (the `cwd` field
  of the JSON Claude Code sends the hook), or from the path given to `git -C <path> commit`.
- **Process rules,** in decision 0008, the parallel-work rule and the handoff skill:
  - merge branches with `--no-ff`;
  - update a worktree from `main` by merging, never rebasing;
  - commit pending notes in the worktree before its branch merges;
  - don't amend a commit that already has a note file.
- **Existing entries:** the two Phase 1 entries (`a684db2`, `dc543d1`) moved into their own files.
  The Phase 0 log stays as one file, because it's finished history.

**What it doesn't do.** The hook recognises a commit by reading the command text. It doesn't run
a shell parser, so some ways of writing a commit go unrecognised. These are the recorded limits,
accepted when this step was approved (section 5 lists them). In every one of them the hook either writes
nothing or says so. The handoff skill's "every commit has a file" check is the backstop that
catches a missing note. The hook also doesn't write notes. It writes a stub with `_note pending_`,
and the session replaces that line.

## 2. The code, explained

### `.claude/hooks/commit-log-note.sh`

```bash
set -uo pipefail
```
- `-u` makes an unset variable an error instead of an empty string.
- `pipefail` makes a pipeline fail if any command in it fails, not just the last. `-e` (stop on
  any error) is deliberately left out: almost every step here ends in `|| exit 0`, because a
  commit-log hook must never break the user's commit flow. It quietly does nothing when unsure.

```bash
commit_re='git([[:space:]]+-C[[:space:]]+[^[:space:]]+)?[[:space:]]+commit([[:space:]]|$)'
line="$(grep -E "(^|[;&|(]|[[:space:]])$commit_re" <<<"$cmd" | head -n1)"
[[ -n "$line" ]] || exit 0
first="$(grep -oE "$commit_re" <<<"$line" | head -n1)"
```
This finds the real `git commit` in the Bash command. The command can span many lines, because
Claude often writes `git commit -F - <<'EOF'` followed by the message on later lines. A commit
message can itself contain the words "git -C x commit". This very step's messages did, because
the new rule tells sessions to use `git -C`.

The fix relies on one fact: the command always comes before its message. So the hook takes the
first line with a commit on it, and on that line the leftmost match (`grep -o` returns matches
left to right). A message in `-m '...'` sits to the right of that match, and a heredoc body sits
on later lines.

The first version used a single `sed` over all lines. It picked up `git -C wt commit` from inside
a message body, looked for a repo called `wt`, didn't find one, and silently wrote no note. The
test `test_git_dash_c_in_the_message_is_not_the_repo` shows that failure.

```bash
options="${line#*"$first"}"
options="${options%%[\"\']*}"
grep -Eq -- '(^|[[:space:]])--dry-run([[:space:]]|$)' <<<"$options" && exit 0
```
`git commit --dry-run` makes no commit, so it gets no note. The check reads only the options
between `git commit` and the first quote, which is where the message begins. The earlier version
searched the whole line, so `git commit -m 'Hook: skip --dry-run commits'`, a real commit, got no
note.

The quotes around `"$first"` inside `${...}` matter. Without them, bash would treat `[`, `*` or
`?` in a `-C` path as glob patterns.

```bash
cwd="$(jq -r '.cwd // ""' <<<"$input")"
cwd="${cwd:-${CLAUDE_PROJECT_DIR:-}}"
```
This is the core fix. `cwd` is the directory the Bash command ran in. In a worktree session
that's the worktree, so the note lands on the worktree's branch.
- `CLAUDE_PROJECT_DIR` is only a fallback, for when `cwd` is missing from the input.
- `// ""` in jq turns a missing field into an empty string instead of the text `null`.
- `${VAR:-}` keeps `set -u` from failing when the variable isn't set at all.

```bash
before="${cmd%%"$first"*}"
if grep -Eq '(^|[;&|(])[[:space:]]*cd([[:space:]]|$)' <<<"$before"; then
  jq -n '{... "This commit ran after a `cd` ... Write its note by hand ..."}'
  exit 0
fi
```
`cd .claude/worktrees/x && git commit` moves the shell into the worktree before committing. The
hook only knows `cwd`, and whether that's the directory before or after the command is
unverified. If it's "before", the hook would read the main checkout's latest commit and could
write a note for the wrong commit. So when a `cd` starts a command anywhere before the commit,
the hook writes nothing and tells the session to write that note by hand. Refusing is safer than
guessing, because a wrong note is worse than a missing one.

The regex requires `cd` to start a command: at the start of a line, or after `;`, `&`, `|` or
`(`. So `make cd`, a path like `/cd/`, or "cd" inside a message don't trigger it.

```bash
dash_c="$(sed -nE 's/^git[[:space:]]+-C[[:space:]]+([^[:space:]]+).*/\1/p' <<<"$first")"
...
[[ "$dash_c" == "~" || "$dash_c" == "~/"* ]] && dash_c="$HOME${dash_c#\~}"
[[ "$dash_c" == /* ]] && cwd="$dash_c" || cwd="$cwd/$dash_c"
```
`git -C <path> commit` commits in `<path>`, not in the current directory. The main session could
commit in a worktree this way. The hook reads the path only from `first`, the real command:
- quotes around the path are stripped;
- `~` is expanded to the home directory, because the shell expanded it for git but the hook sees
  the raw text;
- a relative path is joined to `cwd`, as git would do.

Without this block, `git -C .claude/worktrees/x commit` would read the main checkout's HEAD. That
commit already has its note, so the hook would exit and the worktree's commit would silently get
none (`test_git_dash_c_uses_the_named_repo_not_the_cwd`).

```bash
root="$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null)" || exit 0
```
`--show-toplevel` turns any folder inside a repo, or inside a worktree, into that checkout's root
folder. So a session working in `src/` still writes to the repo's `docs/`. If the folder isn't in
a repo at all, the hook exits quietly. It does not fall back to `CLAUDE_PROJECT_DIR`: a cwd
outside any repo means "not our commit", not "use the default".

```bash
changed="$(git diff-tree --no-commit-id --name-only -r --root HEAD)" || exit 0
[[ -n "$changed" ]] || exit 0
grep -qv '^docs/explanations/' <<<"$changed" || exit 0
```
This lists the files the commit touched, and exits when either:
- **the list is empty,** which means a merge commit or an empty commit, with nothing to note;
- **every file is under `docs/explanations/`,** which means a commit of notes and explainers.
  Without this, committing a note would ask for a note about the note, forever.

Each of the three lines fixed a real bug.
- **The capture into `$changed`.** The original piped `diff-tree` straight into `grep -q`. `grep -q`
  exits at its first match and closes the pipe. On a commit listing more than about 64 KB of file
  names (the pipe's buffer, roughly 1,000+ files, such as a folder of captured API fixtures),
  `diff-tree` is still writing. It is killed by SIGPIPE, the signal for writing to a closed pipe,
  and exits with status 141. `pipefail` makes that the pipeline's status, so the hook skipped
  exactly the biggest commits. Capturing into a variable first means nobody writes to a closed
  pipe. `test_a_commit_with_thousands_of_files_still_gets_a_note` uses 3,000 files.
- **The `-n` check.** It was added after the capture fix introduced a regression. A here-string
  (`<<<`) always adds a newline, so an empty list became one empty line. `grep -v` selected that
  line (it doesn't start with `docs/explanations/`), and merge and empty commits suddenly got
  stubs. The third review caught it, and two tests now cover it.
- **The `--root` flag.** It makes the repo's very first commit list its files too.

```bash
phase="$(sed -nE 's/^\*\*Current phase:\*\*[[:space:]]*([0-9]+).*/\1/p' docs/STATUS.md ...)"
note="docs/explanations/phase-$phase/commits/$sha.md"
[[ -e "$note" ]] && exit 0
```
The phase number is read from the `STATUS.md` of the repo the hook is now in, so a worktree uses
its own branch's copy. "Already logged" means "the file exists". If the hook runs twice for the
same commit, the second run leaves the file alone, including a note already written into it.

```bash
printf '# %s — %s\n%s · %s\n_note pending_\n' "$sha" "$subject" "$date" "$stat" >"$note"
```
The commit subject is passed as a `%s` argument, never placed in the format string itself. A
subject such as `Fix 100% of %s` would otherwise be read as printf instructions.

Boilerplate, not explained further: the `jq -n` JSON that tells Claude where to write the note,
`mkdir -p`, and the `git log --format` calls for the subject and date.

### The process rules (decision 0008, `parallel-work.md`, the handoff skill)

The file name is the commit's short SHA, so every rule here exists to keep that name pointing at
a commit that exists on `main`.
- **Merge with `--no-ff`, update worktrees by merging, never rebase.** A rebase replays commits
  with new SHAs. The files named after the old SHAs would then name commits that are no longer on
  any branch. A merge keeps every commit's SHA.
- **Before a branch merges, its session commits its notes.** A note normally ships with the next
  commit. The last commit on a branch has no next commit there, so without this rule its note
  would vanish when the worktree is removed.
- **No `--amend` on a commit that has a note file.** Amending creates a new SHA and so a new stub.
  The old file is left naming a commit that no longer exists.
- **Worktree sessions don't edit `STATUS.md`.** It's a single shared file, the same conflict
  problem in another place. The main session updates it after each merge.
- **The handoff skill's checks:**
  - every non-merge commit has a file whose name is a *prefix* of its full SHA;
  - docs-only and empty commits are skipped, because the hook skips them;
  - orphan files (names that aren't commits on this branch) are listed, and deleting one needs the
    user's OK.

  Prefix matching matters because git lengthens short SHAs as a repo grows (`core.abbrev=auto`),
  so an old 7-character file name wouldn't equal today's `%h`.

## 3. Decisions and rejected alternatives

**One file per commit, over keeping the single log.** Rejected alternatives (full list in
[0008](../../decisions/0008-commit-log-one-file-per-commit.md)):
- **Keep one file and resolve conflicts by hand.** It works, but every merge needs the same manual
  edit, and one careless resolution deletes a note.
- **Git's `merge=union` driver.** It avoids the conflict by keeping both sides' lines. But it can
  interleave two entries line by line, and it does nothing about the wrong-repo bug.
- **`git notes`.** These attach text to a commit without changing it, but they aren't pushed or
  cloned by default. The notes would be missing on GitHub and in every new worktree.

Cost of the chosen design: reading a phase's notes in order means listing files by commit order
(`git log`), not reading one page top to bottom. That's a small price; the phase summary is where
the story gets told anyway.

**Find the repo from `cwd`, over `CLAUDE_PROJECT_DIR`.** `CLAUDE_PROJECT_DIR` names the project
Claude Code was opened in. For a worktree session, whether that's the worktree or the main
checkout is unverified, and the test showed the old hook trusting it blindly. `cwd` is right in
both cases. Cost to change: one line.

**Refuse after `cd` rather than follow it.** Following it would mean parsing shell syntax:
- the `cd` target could be relative, a variable, `-`, or inside a subshell `( ... )`, which doesn't
  change where the commit runs;
- the hook doesn't know which directory `cd` started from.

A wrong guess writes a note for the wrong commit, and that is worse than writing none. Refusing
costs one hand-written note now and then.

**Stop hardening at the recorded limits.** After three review rounds, the remaining gaps are
command forms that no one in this project uses, and the handoff check catches every one of them.
Each extra case made the regexes harder to read. The user decided at approval that the remaining
edge cases stay as documented limits.

**Bash and jq, not a Python hook.** The hook already existed in bash (decision 0004), and it
starts in milliseconds with no virtualenv. Rewriting it in Python would make the parsing easier
to read, but it would tie the hook to the project's Python environment, which is a fresh
checkout in every new worktree. Worth revisiting if the hook grows.

## 4. Concepts introduced

**Git worktree.** A second working folder attached to the same repository, checked out on a
different branch. Parallel sessions each get one (`claude --worktree <name>`, under
`.claude/worktrees/`). Files written in a worktree belong to that worktree's branch until it
merges. That's why the hook must write where the commit happened.

**Merge versus rebase, and why SHAs matter here.**
- A merge joins two branches and keeps every existing commit as it is, so every SHA stays the same.
- A rebase re-creates a branch's commits on top of another branch, and each re-created commit gets
  a new SHA.

Any file named after a SHA breaks under rebase. Example: the worktree's file `commits/ab12cd3.md`
names a commit that, after a rebase, exists only in the reflog.

**SIGPIPE and `pipefail`.** When the reading end of a pipe closes early, the writer gets SIGPIPE
and dies with status 141. That's normally harmless; it's how `head` works. But under `pipefail`,
that 141 becomes the whole pipeline's status. A check like `big_command | grep -q x || exit 0`
then exits exactly when the output was large. The general rule: don't combine `pipefail` with an
early-exiting reader on output that can be large.

**Fail quiet versus fail loud in a hook.** This hook fails quiet (exit 0, no note) whenever it
isn't sure, because blocking a commit over a missing note would be worse than the missing note.
The exception is the `cd` case, where it speaks up. In that case the session can fix the gap
immediately, and staying quiet would hide it until the next handoff.

## 5. Verification

`tests/unit/test_commit_log_hook.py` runs the real hook script, fed the same JSON Claude Code
sends, against throwaway git repos made in a temporary folder. For the first run, that folder was
the session scratchpad. Two things isolate it:
- **Git configuration:** the tests use their own git config and drop any inherited `GIT_*`
  variables, so the user's global git setup can't change the result.
- **`CLAUDE_PROJECT_DIR`:** in most tests it points at a separate "decoy" repo, and the tests
  assert nothing is ever written there. That proves the hook doesn't use it.

The 21 tests:

| What | Tests |
| --- | --- |
| A commit gets its own file, heading, shortstat, `_note pending_`, and the message naming the file | 1 |
| Docs-only, empty, and merge commits get no file | 3 |
| A second run changes nothing and keeps a written note | 1 |
| Not commits: `git status`, `--dry-run`, `echo commit` | 3 |
| `--dry-run` inside a message is still a real commit | 1 |
| A worktree commit lands in the worktree, not the main checkout | 1 |
| `git -C <worktree> commit` from the main checkout; `git -C ~/repo commit` | 2 |
| `git -C x commit` inside a heredoc body or `-m` message is ignored | 2 |
| `cd x && git commit` writes no file and asks for the note by hand | 1 |
| Phase number from the repo's own `STATUS.md`; subfolder `cwd`; `cwd` outside a repo; missing `cwd` falls back | 4 |
| 3,000-file commit; subject with `%`, quotes and backslashes | 2 |

Every hook fix was first shown failing:
- 6 tests against the old hook;
- the `-C` and 3,000-file tests in round 1;
- 6 tests in round 2 (empty commit, merge commit, both message-text cases, `cd`, `~`);
- the `--dry-run` message test in round 3.

The worktree and decoy tests would fail for any hook that used `CLAUDE_PROJECT_DIR`.
- `make test`: 92 passed, 6 deselected. `make lint`: exit 0.
- **Live run:** this step's own commit (`23be043`) was the hook's first real run. It created
  `docs/explanations/phase-1/commits/23be043.md` with the heading, date and shortstat
  (`11 files changed, 914 insertions(+), 28 deletions(-)`) and `_note pending_`. No
  `phase-1/commit-log.md` was written.
- **Moved entries:** `a684db2.md` matches the old log at `HEAD` byte for byte, apart from its
  heading level (`##` became `#`). `dc543d1.md` was new text, never committed in the old log.
- **Three code reviews:**
  - round 1: the `-C` gap, the SIGPIPE skip, and the process gaps (notes lost at merge, merge
    commits in the handoff check, amend orphans, short-SHA length);
  - round 2: the empty-line regression and message-text matching;
  - round 3: nothing blocking, plus the `--dry-run` message case, fixed.

What this does not prove:
- **A real parallel run.** No two worktrees have yet committed and merged. The worktree test
  shows the file lands in the right place; the "no conflicts at merge" claim follows from unique
  file names, not from an observed merge. The first real proof is worktree C merging.
- **`cwd` after a `cd`.** Whether Claude Code's `cwd` is the directory before or after the
  command is unverified. The hook refuses after a `cd`, so the answer doesn't change its behaviour.
- **CI.** That `jq` is on CI's ubuntu-24.04 runner is the reviewer's reading, not yet a run this
  step observed.
- **Recorded limits:** these get no stub, and the handoff check finds the gap.
  - a `-C` path with spaces, a variable or `$(...)`;
  - two `-C` options;
  - git options between `git` and `commit` (`-c`, `--no-pager`, `--git-dir`);
  - `pushd`, `{ cd`, or a `cd` inside `if`/`then` before the commit.

  A subshell `(cd x && ...)` is refused even when that's stricter than needed.

## 6. Interview defense

**"Why not just resolve the merge conflicts? It's one file."** Because the same conflict would
come back on every merge, three branches at a time, and the resolution is manual every time. One
slip deletes a note. Unique file names remove the conflict instead of managing it. The cost (no
single scrolling log) is small, because the phase summary is where the story is told.

**"Why did a commit-log hook need 21 tests?"** Every bug it had was silent: no note, no error,
nothing visible until a handoff found the gap days later. Three code reviews each found a new
silent skip: a closed pipe, message text taken for the command, an empty line in a here-string.
The tests are what make "the hook works" a fact rather than a hope. They run in about four
seconds.

**Hard: "Your hook guesses the command from text. Isn't that fragile?"** Yes, it is. It's a
heuristic, not a shell parser, and the known cases it misses are written down. What makes that
acceptable is the failure direction. Every known miss either writes nothing or tells the session.
The one case that could write a wrong file, a `cd` before the commit, is refused outright. And
the handoff check compares commits with files every session, so any miss is caught. If it ever
mattered more, the right fix is a real parser, perhaps in Python, rather than more regex.

**"Why not just use rebase like everyone else?"** Rebasing rewrites SHAs, and these file names
are SHAs. Merging also keeps the true history of parallel work, which is what an audit trail
should show. The cost is a few merge commits in `git log`.

**Weaknesses to state plainly:**
- The parallel-merge benefit is designed, not yet observed. Worktree C's merge is the first real
  test.
- The hook relies on Claude Code's `cwd` field, whose exact meaning around `cd` is unverified.
- The recorded limits above get no stub; the handoff check is the safety net, not the hook.

## 7. What comes next

Worktree C (the [number checker](step-03-number-checker.md)) starts now that this step is pushed, alongside plan steps 1–4:
dependencies, schema, the restore, and the timestamp conversion. C's merge into `main` will be
the first real run of this step's rules:
- C's notes are committed inside its worktree before the merge;
- `git merge --no-ff` brings them in;
- `commits/` gains files without a conflict.
