# PermFit

**Give your coding agent only the permissions it really uses.**

Every "yes, and don't ask again" adds a rule to your Claude Code allow list, and almost nobody removes one. After a few months the agent can run any script, push code and delete files without asking, because of rules you clicked once and forgot.

PermFit reads the sessions already on your disk, sees which rules you really use, and suggests a tighter list. It checks that the new list never allows something the old one did not.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/demo-dark.svg">
  <img src="docs/demo-light.svg" alt="Report on a made-up project: seven things the agent could do without asking, such as running any program, now ask first. The rule Bash(python3 *) becomes three rules for the scripts that were really used.">
</picture>

## Quick start

You need Python 3.10 or newer and [uv](https://docs.astral.sh/uv/). These two commands install nothing permanently.

```bash
# See it on a made-up project
uvx --from git+https://github.com/jogendra-india/permfit permfit demo

# Look at your own project. This only reads.
cd your-project
uvx --from git+https://github.com/jogendra-india/permfit permfit
```

When you like what you see, install it and apply the change:

```bash
uv tool install git+https://github.com/jogendra-india/permfit   # or pip install

permfit apply    # shows the change, asks, keeps a backup, then writes
permfit undo     # puts the old settings back
```

`apply` changes only `.claude/settings.local.json`, the file that is yours alone. Add `--include-shared` for the file your team shares and `--include-user` for your settings in all projects. `permfit --html report.html` writes the report as a page, and `--json` is for scripts.

PermFit has no dependencies, makes no network calls and masks secrets in everything it prints.

## What it finds

| Finding | Example | What happens |
| --- | --- | --- |
| Too broad | `Bash(python3 *)`, used for one script | Becomes `Bash(python3 scripts/seed.py *)` |
| Never used | `Bash(ssh *)`, in no session | Removed |
| Holds a secret | `Bash(curl -H "Authorization: Bearer …" …)` | Removed, and you are told to replace the secret |
| Matches nothing | `Write(docs/**)`, since Claude Code checks paths against `Edit(…)` | Removed |
| Duplicate | `Bash(npm run test --watch)` next to `Bash(npm run test *)` | Removed |

Some choices behind that:

- Risky commands such as `rm`, `curl` and `git push` never get a wildcard. PermFit suggests the exact command, and only if you ran it at least twice.
- A command you refused does not count as use.
- With fewer than 5 sessions or 7 days of history, PermFit removes no rule as unused and narrows nothing.
- If a rule cannot be narrowed safely, PermFit says so and leaves it for you.
- Ask and deny rules are never touched.

## Does it really never allow more?

Two checks guard this.

**In the tool.** Every suggested rule must be covered by one of your old rules. If one is not, PermFit stops and writes nothing. The tests repeat this on 400 random rule sets and histories.

**Against the real thing.** Permission matching has many odd cases, so [`scripts/check_against_claude_code.py`](scripts/check_against_claude_code.py) asks the real Claude Code binary whether it would run a command, and compares. No model is called and no command does real work. With Claude Code 2.1.358 ([raw result](docs/claude-code-check.json)):

| Check | Result |
| --- | --- |
| PermFit and Claude Code agree, on the cases used to build the matcher | 3,196 of 3,220 |
| The other 24 cases | PermFit expects a prompt, Claude Code runs it |
| Agree, on cases not used to build the matcher | 3,630 of 3,630 |
| Commands newly allowed after tightening 21 made-up rule sets | 0 of 5,028 checked |

## What it costs you

Tighter rules mean a few more prompts. PermFit tells you how many before you decide: it builds rules from your older sessions only, then counts the extra prompts they would have caused in your newest ones.

On the made-up demo project that is 4 extra prompts in 50 calls. That number comes from invented sessions, so it says nothing about you. Run PermFit on your own project to get yours.

A scan of 201 MB of generated sessions with 46,141 tool calls took 4 seconds on a Linux cloud machine ([`scripts/benchmark.py`](scripts/benchmark.py)).

## Limits

- **It is not a sandbox.** An agent that may edit your code and run your tests can run anything through them. Tight rules reduce accidents and make prompts worth reading. For a real boundary, use [sandboxing](https://code.claude.com/docs/en/sandboxing).
- **"Asks first" is checked with example commands** for each kind of risk, not proved for every command there is. A program with an unusual option can still surprise you. `awk`, `sed` and `tar`, for example, can start other programs.
- **Claude Code only** for now. Codex and other agents are not read.
- **History is short.** Claude Code deletes sessions after 30 days by default, so something you do every quarter looks unused. So does a rule you added yesterday.
- **The session format is internal to Claude Code** and can change in any version. PermFit skips lines it cannot read and tells you how many.
- **The matcher is a copy** of Claude Code's behaviour in one version. Managed settings, PowerShell rules and auto mode are not covered.
- **Tested on Linux only.** macOS should work. Windows is untested.
- **It is new.** It has been tested on made-up sessions, not yet on many real ones. Reports are welcome.

## Other tools

As of December 2026, going by their own docs and code:

| Tool | What it does | How PermFit differs |
| --- | --- | --- |
| [downscope](https://github.com/bogdancolceriu/downscope) | The closest one. Reads past sessions, finds used and unused rules, scores risk, has a CI check | It keeps a used rule as it is, so one `git add` keeps all of `Bash(git *)`. PermFit splits it into the commands you used, and measures the extra prompts |
| [dwarpal](https://github.com/PramodTKodag/dwarpal) | A server that learns rules from the prompts you approve from now on | PermFit needs no server and works on the sessions you already have |
| [GrantGuard](https://github.com/OpenVanta/GrantGuard), [permwhy](https://github.com/GillMacedo/permwhy) | Check the settings file for risky rules | They do not look at what you really use |
| `/fewer-permission-prompts` in Claude Code | Adds rules for safe commands you run often | The opposite direction. They go well together |

If you want a team baseline in CI or a wider risk scan, use downscope.

## Why bother

One study of [152,081 public permission files](https://xtrace.ai/blog/coding-agent-allowlists-deny-rules) found that 54% of Claude Code allow lists let the agent run any program, push code, send data or delete without asking, and that lists almost only grow. Another looked at [18,470 Claude settings files](https://www.upguard.com/blog/yolo-mode-hidden-risks-in-claude-code-permissions) and found a deny rule in 1.1% of them.

## Development

```bash
git clone https://github.com/jogendra-india/permfit && cd permfit
python -m venv .venv && . .venv/bin/activate
pip install -U pip && pip install -e . --group dev
pytest                                       # tests
ruff check .                                 # lint
python scripts/check_against_claude_code.py  # needs Claude Code installed
python scripts/make_demo_image.py            # redraws the picture above
```

All sample sessions, names and tokens in this repository are made up.

## Licence

[MIT](LICENSE)
