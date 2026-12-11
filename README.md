# aoe4

Scouting and coaching app for our Age of Empires IV ranked team squad: chew, Rosemite and jMulla.

**Live site:** https://okeejack.github.io/aoe4/

## What's in it

Four tabs, by when you use them:

- **Before the game:** the matchup planner (map and lineup win rates, likely civs and openings, counter-civs, maps to veto) and the win predictor (a logistic model of win chance from the MMR gap, map, civs and enemy civs).
- **Review:** a *Since your last session* card (record, rating and form changes, the stats that moved, and the one thing to fix), then game detail (age-ups, villagers, gather rate, fights in wins vs losses vs opponents, plus each player's tracked targets), leaks and the tilt check.
- **Squad:** the deep dive (team economy, head to head over time, enemy-civ matchups), openings and armies (openings, landmark picks and unit mix from each game's build order, and what enemy armies look like when you lose) and the overview.
- **Players:** a page per player, including what they're working on.

Old links like `#leaks` or `#chew` still work.

### Tracked targets

`refresh.py` picks up to two early-game stats per player to work on: stats where the player's wins and losses clearly differ and they're below their own win median or the opponents' median. The target is the better of those two, rounded (for example gather rate at 10 min, 1,021 now, target 1,150). Targets are saved in `data/targets.json` so they stay fixed and progress can be tracked; edit or delete entries there to change them. A target counts as hit when the median of 10 games since it was set reaches it, and the next refresh then picks a new one.

## How it updates

`.github/workflows/refresh.yml` runs every night around 3am Pacific (and on demand from the **Actions** tab). It runs `scripts/refresh.py`, which:

1. pulls every ranked team game for the players in `config.json` from the [AoE4World API](https://aoe4world.com/api),
2. fetches each new game's summary once (cached in `data/game_metrics.json`, including a reduced build order),
3. writes `data/summary.json` (per-player stats), `data/analysis.json` (leaks, tilt check, predictor model, last session), `data/details.json` (game detail, targets, openings and armies) and `data/targets.json`,
4. commits the changes. GitHub Pages then serves the updated site.

## Changing things

- **Add or swap players:** edit `config.json` (name and AoE4World profile ID, which is the number in the profile URL).
- **Change the page:** edit `app-template.html`, then run `python scripts/build_app.py app-template.html fetch index.html`.
- **Test without the API:** `python scripts/make_fixture.py /tmp/fx` writes synthetic AoE4World responses; then run `python scripts/refresh.py --fixture /tmp/fx` in a scratch copy of the repo (it rewrites `data/`).

Data: AoE4World public API. Ranked 2v2, 3v3 and 4v4 only. Play styles are inferred from results, not replays.
