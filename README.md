# mount-plan

A skill that turns a Taiwan hiking route into a standard trail sheet you read while walking:
one offline HTML file and a phone-sized PDF of two pages or fewer. The sheet runs along the
trail's mileage (K): an overview chart of the whole route, then every waypoint, hazard, water
source and bail-out shelter in K order, with outbound and return times beside them.

The skill and its rules are written in Traditional Chinese, the language of the plans.

```
skills/mount-plan/SKILL.md                    ← the flow: ask, research, review, build
skills/mount-plan/references/                 ← rules, plan spec, layout and checklist
skills/mount-plan/scripts/build_plan.py       ← plan JSON → HTML + PDF
skills/mount-plan/assets/example-xueshan.json ← the reference plan (雪山主東峰)
tests/                                        ← tests for the generator
```

## Install

| Where | How |
|---|---|
| Claude Code | `claude plugin marketplace add jasonsie/mount-plan`, then `claude plugin install mount-plan@mount-plan-marketplace` |
| claude.ai | Zip the `skills/mount-plan` folder and upload it under Customize > Skills. A skill saved as `SKILL.md` alone also works: it downloads the generator and rules from this repo's `main` branch |
| Codex, Pi, Antigravity | Through each CLI's plugin manager, as [ai-dotfiles](https://github.com/jasonsie/ai-dotfiles) does for the plugins in its `config/plugins.json` |
| Any other agent | Clone the repo and tell the agent to follow `skills/mount-plan/SKILL.md` |

The generator needs Python 3.8 or later and nothing outside the standard library. A PDF also
needs Playwright (`pip install playwright && playwright install chromium`) or a Chrome,
Chromium or Edge on the machine; without one the generator writes the HTML only.

## Use

Ask for a route, for example 「幫我規劃雪山主東峰」, or run `/mount-plan`. The skill asks five
optional questions one at a time (GPX track, trusted trip reports, official pages, month or
date, number of days), researches the route, shows the segment table for review, and builds
the files only after you approve.

The generator also runs on its own:

```bash
python3 skills/mount-plan/scripts/build_plan.py skills/mount-plan/assets/example-xueshan.json --check
python3 skills/mount-plan/scripts/build_plan.py skills/mount-plan/assets/example-xueshan.json --out out/xueshan
```

`--shots` adds phone-width screenshots and layout checks, `--full-names` turns abbreviations
off, `--gpx track.gpx` fills missing elevations, and `SHANXING_CHROME` names the browser to use.

## Where things live

This repo is the source for the skill, the rules and the generator. A user's own data stays
out of it: the member file, the trip index and the finished plans live in the claude.ai Project
the skill runs in, or in a `shanxing/` folder of the working directory.

## Support

| | Claude Code | Codex | Pi | Antigravity | claude.ai |
|---|---|---|---|---|---|
| Skills | `mount-plan` | `mount-plan` | `mount-plan` | `mount-plan` | `mount-plan` |
| Pop-up questions | yes | plain text, one question per turn | plain text, one question per turn | plain text, one question per turn | yes |
| Project documents (member file, trip index, plans) | `shanxing/` folder | `shanxing/` folder | `shanxing/` folder | `shanxing/` folder | the Project's documents |
| Commands on PATH | none shipped | none shipped | none shipped | none shipped | none shipped |
| Hooks | none shipped | none shipped | none shipped | none shipped | none shipped |
| MCP servers | none shipped | none shipped | none shipped | none shipped | none shipped |
| Agents | none shipped | none shipped | none shipped | none shipped | none shipped |

Only claude.ai has been tried so far; the other columns state what the skill's text asks
for, not a tested result.

## Develop

```bash
python3 -m unittest discover -s tests -v
claude plugin validate .
```

## License

MIT, see [LICENSE](LICENSE).
