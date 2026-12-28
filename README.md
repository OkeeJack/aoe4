# aoe4

Scouting and coaching app for our Age of Empires IV ranked team squad: chew, Rosemite and jMulla.

**Live site:** https://okeejack.github.io/aoe4/

## What's in it

Five tabs (plus a link to the 2026 Wrapped):

- **Summary:** opens on Overview (team MMR and game length by month, win rate by map, then openings and armies: landmark picks, unit mix, and what enemy armies look like when you lose). Deep Dive is the team economy, head to head over time, and enemy-civ matchups.
- **Before Game:** Matchup Insights. Pick the map you're about to play, which players to show, and the civ each is playing. You get the squad and player win rates on that map, the civs and openings that win there, and the three team targets (your team's median in wins, per player, against the enemy team). Hit the marks is the win rate by how many of those three you hit. More benchmarks are the age-up times, the villager-trade and army-lead totals, and each player's villagers, gather rate, military score and villagers lost; hovering a number shows how often you win when you hit it and when you miss it. Maps with too few games fall back to all maps and say so.
- **Last Ten:** player cards (last 10, all-time win rate, favorite civs), a *Since your last session* card, a review of the last 10 games (the three team marks per game and what went right and wrong for each player against their own wins), and how those games compare with usual.
- **Players:** a self-scouting page per player. A two-line verdict (biggest strength, and either what costs the most games or, when the gap is a recent dip in a strength, a "Recent dip" rather than a cost); strengths and weaknesses from how often the player beats the enemy team's median in the same game (same lobby, so similar rating), called only when that's too far from 50% to be chance; dot charts for the stats that predict that player's wins most (you against your wins, your losses, the enemy team and the squad). Then tracked targets (with why each was picked), civs, matchups that still stand out after a false-discovery correction across the maps, civs and enemy civs tested, and game length.
- **Cheaters:** opponents whose stats sit far outside what players at their rating do, from every game with an AoE4World summary. Each opponent's age-up times, villagers, gather rate, APM and K/D are compared with every player in our games within 75 MMR of theirs (adjusted for civ). Two stat groups 3.5+ robust z-scores off (one of them economy, villagers or ages), or one economy, villager or age group 6+ off, flags them. APM or K/D alone never does. The tab shows our record and expected wins in flagged games versus the rest, the share by quarter, and each flagged player with name, AoE4World link and the stats that were off. A flag is a lead, not proof: smurfs trip it too. Built by `scripts/refreshlib/cheaters.py`.

Old links like `#leaks` or `#chew` still work. Summary opens on Overview.

### Self-scouting (Players tab)

`refresh.py` writes `details.scout`: for each player and early stat (Feudal, Castle, villagers, gather rate and military at 10 and 15 min, villagers lost by 15, APM), the beat rate against the enemy team, medians in wins and losses, the squad median, a logistic win model (MMR gap + stat) for how much it predicts wins, win rate in five equal-count ranges. A strength or weakness needs 30+ games and a binomial z of 2 or more.

### Suggested builds

Each open target card has a suggested build taken from the player's own games (main civ when there are 20+) that reached the target, or their level in wins when fewer than 8 did. It lists villager milestones, buildings, Feudal Age and landmark, first army unit, upgrades and Castle Age, each as a median time, next to the same step in their other games. Rows are highlighted where the other games fall behind (20+ seconds later, or the step happens by 15:00 at least 15 points less often). Upgrades and buildings are stored for squad players only (cache v7).

### Tracked targets

`refresh.py` picks up to two early-game stats per player to work on: stats where the player's wins and losses clearly differ and they're below their own win median or the opponents' median. Weaknesses and stats that predict wins strongly rank first. The target is the better of those two, rounded (for example gather rate at 10 min, 1,021 now, target 1,150). Targets are saved in `data/targets.json` so they stay fixed and progress can be tracked; edit or delete entries there to change them. The progress bar and the hit check use the same median: games since the target was set, and the latest 10 of those once there are more. The card says how many of the 10 games are in (for example "3 of 10 games needed"). A target counts as hit when that window is full and the median reaches it, and the next refresh then picks a new one.

## Replay reviews (on your own PC)

`python scripts/replay_report.py [replay.rec]` turns a replay into one standalone page next to it: a map you can play back (buildings, move and attack orders, where each player was looking), key moments, per-minute charts, build orders and short clips you can save. With no argument it uses the newest replay in `~/aoe4-replays`.

`scripts/save_replay.py` copies the game's `temp.rec` there after each game and builds the page. A replay holds orders only, not unit positions or fight results. Villagers, gather rate and military score come from the summaries in `data/`, so run the report again after the nightly refresh (and a `git pull`) to add them; only the last 10 games can be matched.

`scripts/vendor/recfile.py` is the replay parser from [aoe4-replay-viewer](https://github.com/BigManJohn000/aoe4-replay-viewer) (MIT). `scripts/vendor/names.json` comes from [aoe4world/data](https://data.aoe4world.com).

## How it updates

`.github/workflows/refresh.yml` runs every night around 3am Pacific (and on demand from the **Actions** tab). It installs the pinned dependencies in `requirements.txt` and runs `scripts/refresh.py`, which:

1. pulls every ranked team game for the players in `config.json` from the [AoE4World API](https://aoe4world.com/api),
2. fetches each new game's summary once (cached in `data/game_metrics.json`, including a reduced build order). One that is not up yet is retried every run for 3 days; older misses are retried a few at a time, with a backoff. The site shows how many games have a summary, by quarter, and why the others are missing,
3. writes `data/summary.json` (per-player stats), `data/analysis.json` (leaks, tilt check, predictor model, last session), `data/details.json` (game detail, targets, openings and armies) and `data/targets.json`,
4. commits the changes. GitHub Pages then serves the updated site.

## Changing things

- **Add or swap players:** edit `config.json` (name and AoE4World profile ID, which is the number in the profile URL).
- **Optional features:** `config.json` → `features`, both `false` by default. Set one to `false` and run the refresh again to leave its extra JSON out; the page hides it as soon as it reads the flag. `trends` adds "What actually moves your win rate" on Players (the MMR-adjusted odds from `scripts/trends.py`) and lets a clear effect influence new targets and the Costs-you-most line. `windows` adds an All time / This season (or last 6 months) / Last 90 days toggle, and per-civ benchmarks where the civ has at least 10 games with a summary; otherwise the page says it is showing all civs.
- **Change the page:** edit `app-template.html`, then run `python scripts/build_app.py app-template.html fetch index.html`.
- **Test without the API:** `python scripts/make_fixture.py /tmp/fx` writes synthetic AoE4World responses; then `python scripts/refresh.py --fixture /tmp/fx --data-dir /tmp/aoe-data` rebuilds the JSON there and leaves `data/` alone. Pull requests run `python -m unittest discover -s scripts -p "test_*.py"` (those fixture tests, plus the replay tests).

Data: AoE4World public API. Ranked 2v2, 3v3 and 4v4 only. Play styles are inferred from results, not replays.

## Replay and film tools

[Build a replay archive, track the action, render narrated highlights or generate your own Wrapped](REPLAY_TOOLS.md). The reports and annual summaries can run without launching the game.
