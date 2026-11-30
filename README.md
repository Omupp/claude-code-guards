<div align="center">

# claude-code-guards

**Guardrails for Claude Code, each one written after the incident it prevents**

Two hooks and two command-line tools that stop the mistakes a written rule in `CLAUDE.md` did not stop:<br>
printing secrets, sweeping stray files into a commit, waiting forever, and running out of memory.

[![test](https://github.com/Omupp/claude-code-guards/actions/workflows/test.yml/badge.svg)](https://github.com/Omupp/claude-code-guards/actions/workflows/test.yml) [![Claude Code](https://img.shields.io/badge/Claude%20Code-hooks-D97757?logo=anthropic&logoColor=white)](https://code.claude.com/docs/en/hooks) [![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![Dependencies](https://img.shields.io/badge/dependencies-none-2EA44F)](#install) [![License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[Install](#install) ・ [Configuration](#configuration) ・ [Why each rule exists](#why-each-rule-exists) ・ [日本語](README.ja.md)

</div>

> [!NOTE]
> These are guardrails against honest mistakes, not a sandbox. The hooks fail open: when the input cannot be read or a check breaks, the tool call proceeds.

```text
Claude runs      until curl -sf http://localhost:8080/health; do sleep 2; done

The hook denies  This wait loop has no upper bound and can spin forever. Always cap it,
                 e.g. timeout 300 bash -c 'until ...; do sleep 2; done' (a counter works too).

Claude retries   timeout 300 bash -c 'until curl -sf http://localhost:8080/health; do sleep 2; done'
```

The denial carries the fix, so Claude retries with the safe form in the same turn.

## Table of contents

- [Overview](#overview)
- [What is inside](#what-is-inside)
- [Why each rule exists](#why-each-rule-exists)
- [Install](#install)
- [Configuration](#configuration)
- [Command-line tools](#command-line-tools)
- [How it works](#how-it-works)
- [Tests](#tests)
- [Directory layout](#directory-layout)
- [License](#license)

## Overview

These scripts come from a home server that Claude Code operates every day. Each rule started as a sentence in `CLAUDE.md` ("always put a timeout on wait loops"). When the same mistake happened again anyway, the sentence was turned into a check that runs before the tool call.

- Every rule is narrow: it denies the exact shape that caused trouble and lets the safe variants through
- Every denial explains what to do instead, so the agent corrects itself without asking the user
- Standard library only, no network access, about 70 ms per call (mostly Python start-up)

## What is inside

|Script|Kind|What it does|
|--|--|--|
| [`claude-bash-guard`](hooks/claude-bash-guard) | Hook (`PreToolUse`: Bash, Read, Grep) | Denies printing secret files, `git add -A` with suspicious untracked files, unbounded wait loops, self-matching `pkill -f`, and one `sudo` per item in a loop |
| [`claude-agent-limit`](hooks/claude-agent-limit) | Hook (`PreToolUse`: Agent, `SubagentStop`) | Caps the number of subagents running at once in a session, per model class |
| [`claude-session-reaper`](tools/claude-session-reaper) | CLI, systemd timer | Stops the idle sessions that `claude remote-control` leaves running |
| [`secret-shapes`](tools/secret-shapes) | CLI | Finds secret-looking values by shape and reports their location without printing the value |

## Why each rule exists

### claude-bash-guard

|Rule|What went wrong|Denied|Still allowed|
|--|--|--|--|
| `secrets` | A file of credentials was printed to the transcript three times, each time while trying to redact it on the fly | `cat`, `head`, `grep -n`, `sed -n`, `awk`, `diff`, a recursive `grep` over its directory, the Read tool, the Grep tool in content mode | `wc -l`, `grep -c` / `-l` / `-q`, `stat`, `test`, `cp`, `>>`, `sed -i`, `PW=$(...)` passed to another command |
| `git-add` | `git add -A` staged a temporary file that held personal data, and the commit was pushed | `git add -A` / `--all` / `.` while hidden files, data- or secret-looking names (`.env`, `*.sqlite`, `*.log`, `*.pem`, ...) or files over 2 MB are untracked | The same commands when only ordinary source files are new, and `git add <names>` at any time |
| `loop` | An `until sudo test -f ...; do sleep 2; done` with no limit kept running for four days and filled the journal | `until` / `while` loops with `sleep` and no cap | Loops under `timeout`, with a counter, `$SECONDS` or `seq`, and `while read` |
| `pkill` | `pkill -f app.py` matched its own `bash -c` command line and killed the shell that ran it | `pkill -f` / `pgrep -f` whose pattern matches the command text itself | `pkill -f '[a]pp.py'`, `pkill -x`, a plain `pgrep -af` listing |
| `sudo-loop` | A loop called `sudo` once per file, about 6,700 times, and flooded the journal and the auth log | `sudo test` / `cmp` / `mv` / `rm` ... inside a loop over a list of unknown length, `find -exec sudo ... \;`, `xargs -n1 sudo` | `sudo bash -c 'for ...'`, `sudo find ... -exec ... {} +`, `xargs -0 sudo`, loops over a fixed list |

### The other three

|Script|What went wrong|
|--|--|
| `claude-agent-limit` | Many heavy subagents started in parallel hit the rate limit at the same moment, and all of them stopped halfway through their work |
| `claude-session-reaper` | `claude remote-control` kept one process of 250-400 MB per finished conversation. They consumed the swap, and at the session capacity no new conversation could be opened |
| `secret-shapes` | A leak check that only knew the values in `.env` files missed a private key and a password hash stored in a JSON config file, and the file was sent to an external LLM API for review |

## Install

Requirements: Python 3.9 or later, standard library only. `claude-session-reaper` needs Linux (`/proc`).

```bash
git clone https://github.com/Omupp/claude-code-guards.git
cd claude-code-guards
./install.sh                 # copies the four scripts to ~/.local/bin
```

`./install.sh /some/dir` installs to another directory. Each script is a single file, so copying only the ones you want also works.

## Configuration

### Register the hooks

Merge [`examples/settings.json`](examples/settings.json) into `~/.claude/settings.json` (all projects) or `.claude/settings.json` (one project):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash",      "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-bash-guard", "timeout": 8 }] },
      { "matcher": "Read|Grep", "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-bash-guard", "timeout": 8 }] },
      { "matcher": "Agent",     "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-agent-limit", "timeout": 10 }] }
    ],
    "SubagentStop": [
      { "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-agent-limit", "timeout": 10 }] }
    ]
  }
}
```

### Protected files (rule `secrets`)

The `secrets` rule is off until you list the files to protect in `~/.config/claude-code-guards/protected-paths`:

```bash
mkdir -p ~/.config/claude-code-guards
cp examples/protected-paths ~/.config/claude-code-guards/protected-paths
```

|Entry|Meaning|
|--|--|
| `/srv/app/CREDENTIALS.md` | Protects this file and its backups (`CREDENTIALS.md.bak-1`). A recursive `grep` over `/srv/app` is denied too |
| `.env` | A bare name protects files of that name in any directory |
| `!.env.example` | Exception: a name that starts with a protected name but is safe to print |

### Options

|Setting|Used by|Description|
|--|--|--|
| `CLAUDE_GUARD_CONFIG=/path` | `claude-bash-guard` | Read the protected files from another path |
| `CLAUDE_GUARD_DISABLE=loop,pkill` | `claude-bash-guard` | Turn rules off. Names: `secrets`, `git-add`, `loop`, `pkill`, `sudo-loop` |
| `CLAUDE_AGENT_LIMITS="opus=4,sonnet=6"` | `claude-agent-limit` | Limit per model class (`opus`, `sonnet`, `haiku`). The value shown is the default; classes that are not listed are unlimited |
| `touch ~/.cache/claude-agent-limit/OFF` | `claude-agent-limit` | Disables the limit until the file is removed |

Environment variables go in front of the hook command, for example `"command": "CLAUDE_AGENT_LIMITS=opus=2,sonnet=4 $HOME/.local/bin/claude-agent-limit"`.

`claude-agent-limit` resolves the model class of a subagent in this order: the `model` parameter of the Agent call, the `model:` line of the agent definition (`.claude/agents/<type>.md`), then `opus`. `inherit` and unknown model names count as `opus`.

## Command-line tools

### claude-session-reaper

```bash
claude-session-reaper --dry-run      # show what would be stopped
claude-session-reaper --hours 6      # stop sessions idle for 6 hours or more (default 12)
```

A session is stopped only when all of the following hold: it is a child of `claude remote-control`, its status is `idle`, it has been idle longer than `--hours`, the process start time matches the session record (no PID reuse), it is not an ancestor of the reaper, and it uses almost no CPU during a 10-second sample. It sends `SIGTERM` and never `SIGKILL`. The conversation stays on the server and in the local transcript.

Run it every 3 hours with the systemd user timer:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/claude-session-reaper.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now claude-session-reaper.timer
```

> [!NOTE]
> The reaper reads `~/.claude/sessions/<PID>.json`, an internal file of Claude Code. It was written against Claude Code 2.1.332; run `--dry-run` once after a major update.

### secret-shapes

```console
$ secret-shapes config.json deploy.yml
config.json:4: privateKey has a value of length 120
deploy.yml:3: api_token has a value of length 40
```

|Exit status|Meaning|
|--|--|
| `0` | No hits |
| `1` | Hits, one line each on stdout. An unreadable file counts as a hit |
| `2` | The check itself failed (a line is still printed) |

It reports key names followed by a long value in JSON, YAML and assignment form, PEM private keys and bcrypt hashes. References (`${VAR}`, `os.environ[...]`, `UPPER_CASE_CONSTANT`), placeholders, paths and URLs are skipped.

As a git `pre-commit` hook:

```bash
#!/bin/sh
git diff --cached --name-only -z --diff-filter=ACM | xargs -0 -r secret-shapes
```

## How it works

- **Hook protocol.** Claude Code passes the tool call as JSON on stdin. To deny it, the hook prints `permissionDecision: "deny"` with a reason; to allow it, the hook prints nothing. The reason is shown to Claude, which is why each one contains the safe alternative
- **Shell parsing.** `claude-bash-guard` splits the command into simple commands and looks inside `$(...)`, backticks, `( ... )`, `bash -c '...'`, `eval` and heredocs fed to a shell, so `sudo bash -c "cat secret"` is seen as `cat secret`. Text that is only data, such as a commit message or a heredoc written to a file, is not treated as a command
- **Slot counting.** `claude-agent-limit` keeps one empty file per running subagent under `~/.cache/claude-agent-limit/<session>/`, guarded by a file lock. A slot is released on `SubagentStop`, and slots older than 3 hours are dropped so a missed event cannot block the session
- **Fail open.** Unreadable input, an unexpected exception or a slow `git status` lets the call through. A guard that blocks work because of its own bug gets removed, and then it protects nothing

## Tests

```bash
for t in tests/test_*.py; do python3 "$t"; done
```

The tests need no dependencies. `test_bash_guard.py` runs 210 cases through the hook, each marked as "should be denied" or "should pass". `test_session_reaper.py` starts a fake `claude remote-control` process tree to exercise every stop condition. CI runs them on Python 3.9 and 3.13.

## Directory layout

```
hooks/
  claude-bash-guard         PreToolUse hook for Bash, Read and Grep
  claude-agent-limit        PreToolUse (Agent) and SubagentStop hook
tools/
  claude-session-reaper     stops idle remote-control sessions
  secret-shapes             reports secret-looking values without printing them
examples/
  settings.json             hook registration to merge into settings.json
  protected-paths           sample list for the secrets rule
systemd/                    user service and timer for claude-session-reaper
tests/                      one test file per script
install.sh                  copies the scripts to ~/.local/bin
```

## License

[MIT](LICENSE)
