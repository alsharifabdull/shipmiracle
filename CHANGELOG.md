# Changelog

All notable changes are listed here. The format follows Keep a Changelog; versions follow Semantic Versioning
(0.x until a stranger has installed and removed it on a clean macOS account).

## 0.1.4

- Only your own typed words approve a plan. Text that was relayed, quoted or pasted into the chat never counts as approval, and the standard text every project gets now says so.
- If a chat was started through the SDK (`CLAUDE_CODE_ENTRYPOINT=sdk-*`), your approval words are not taken, and the reply now names that reason instead of staying silent.
- New "helpers" hooks mode: it tracks the change in progress, shows reminders and keeps the Mac awake during long jobs, and nothing in it ever blocks a step. It is the sixth choice in Quick setup; the choice is only saved. To turn it on run `shipm switch hooks.dispatcher helpers`, `shipm switch gate.engine shadow` and `shipm sync --hooks helpers`; undo with `shipm sync --hooks off`. Its hook command carries `--helpers`, so a broken setting or install can never switch the old blocking scripts back on.
- The projects list now shows only registered projects. A project can have the role "helper"; a line such as "2 folders not added" tells you about folders it found but did not register.
  Worktrees are never projects, and `new-project` registers only the folder it just created.
- Setup says "off on purpose" for a guard you switched off yourself, instead of reporting it as a problem.
- The standard text no longer mentions a vault or a code you must type. It says: keep secrets in `.env` or the keychain, never print or commit one, and publishing, pushing to a public repo and deploying are your call.
- `shipm idea` writes are locked and atomic: several writers at once lose no idea; an unwritable lock folder gives a clear error.
- The awake guard's battery checkpoint stages tracked changes only and scans whole files for secrets (more token shapes, private-key blocks); a `pmset` call that hangs times out after 15 seconds.
- New `shipm cleanup`: a weekly cleanup of leftovers across all your registered projects. It is off until you turn it on with `shipm config set cleanup.enabled true`, and it only removes things that rebuild themselves or that nothing uses: build folders and caches (`build`, `dist`, DerivedData, caches) older than 7 days, Xcode test simulators left by finished runs, Docker leftovers nothing uses (dangling images and build cache; unused volumes are only listed for you to decide, and named volumes, running and stopped containers are never touched), and old git worktrees whose work is merged to main and pushed and which have no unsaved changes. It never touches uncommitted or unpushed work, anything in use, live databases, apps, documents, Photos, iCloud, OneDrive or `~/.claude`.
  `shipm cleanup` shows a preview and deletes nothing; `shipm cleanup --run` deletes (and refuses while cleanup is off); `shipm cleanup --last` shows the last report. On a Mac, `shipm cleanup schedule on` adds its own weekly LaunchAgent (Thursday 03:00 local time), and the daily job catches up if a week was missed; `shipm cleanup schedule off` removes it. Scheduled runs only preview until you also run `shipm config set cleanup.delete true`.
  Each run writes a report (`last.md` in the state folder) listing what was freed item by item and what was skipped and why. Deletions go to an audit log. To stop a run, create the file `cleanup.stop` in the config folder, or run `shipm cleanup schedule off`.
- Status panel: the step words shrink with the column so the widest label fits a narrow rail. From 0.5.6 the seven-dot timeline is always shown; with no change in progress it says "No change in progress".
  Also extension timer, rename and atomic-write fixes; performance budgets scale on slower CI runners.
- README and website: the safety gate, hard stops and the pre-push check are described as optional guards you can switch off; what is proven on Linux and WSL 2 is stated plainly; the Setup pictures show the current view.
- Release scan and tests: test runs no longer inherit the chat they run in (`CLAUDE_CODE_ENTRYPOINT`, `CLAUDECODE`); a closing "FAIL (N failed)" line is not counted as another failure;
  two fake passwords in a test are split so the scan finds no secret shape; a test that exercises private code no longer ships; the export refuses when its list files are missing instead of using built-in lists.

## 0.1.3

- The release scan now reads a clean copy of the checkout, so the tool's own bytecode can no longer be mistaken for a finding.
- Two tests no longer treat a tool that GitHub's Ubuntu runners ship (`gh`, `systemd-inhibit`, `notify-send`) as missing.
- When a test suite fails, the end-of-run summary lists its failing checks; the CI test jobs stop after 75 minutes.
- Status panel 0.5.3 to 0.5.5: a "Show chat" button when a chat is open, one card per folder, the Ask aside stays visible from 260 px width, and unused level code is removed.
- The engine folder is no longer listed as a project in the panel; `shipm config set projects.show_engine true` brings it back.
- The awake guard makes no network call by default; set `guard.network_probe` to `true` if you want `doctor` to report a network outage.
- Exported files no longer contain the name of a private folder.
- `shipm bg --help` is supported.
- CI: Python 3.9 is tested on ubuntu-24.04; setup-python is 7.1.0 and setup-node is 7.2.0. Three tests were adjusted for GitHub's runners.
- Website: sitemap, a favicon at the site root, links to Docs and the licence, real tab names, version-specific requirements, and the clone command on phones.

## 0.1.2

- CI now passes on GitHub's runners: shell script fixes (a session-start hint that ran a command by mistake, a few shellcheck findings).
- Tests no longer assume the developer's Mac: time zone, temp folder, git identity, account name and case-sensitive file systems are handled; timing limits are wider only when `CI=true`.
- The release scan runs on a clean checkout (no bytecode files are written before it).

## 0.1.1

- New positioning: shipm manages all your AI projects and keeps them organized.
- New light header picture in the README.
- The website source now lives in `website/`.
- The release check accepts the website fonts.

## 0.1.0

First public export.

- The `shipm` command line and the Claude Code hook dispatcher, agent definitions, project templates, the VS Code status panel
  and the standards documents.
- `shipm init` (guided, re-runnable setup) and `shipm uninstall` (manifest-driven removal).
- `shipm release-check` (secret, identifier, file-type, closure and version checks before an export).
- Supported systems are now written down: macOS first-class, Linux and Windows through WSL 2 experimental, native Windows refused with a "use WSL 2" message.
- CI runs the full suite on Ubuntu and macOS (Python 3.9 and 3.12) and a Windows job that only checks the refusal message.
- `bin/test-linux` runs the Python suites in a local Docker container (image pinned by digest, repo mounted read-only, no network).
- Linux and WSL2: the daily job as a systemd user timer (`bin/shipm-timer`); portable shell in the project templates (`date -r`, no `sed -i ''`).
- Release note for the maintainer: the CI workflow pins every action by full commit SHA (the version tag is in a comment on the line). To update one,
  look up the new tag's commit SHA and change both.
