# Changelog

All notable changes are listed here. The format follows Keep a Changelog; versions follow Semantic Versioning
(0.x until a stranger has installed and removed it on a clean macOS account).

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
