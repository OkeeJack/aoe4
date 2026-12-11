# aoe4

Scouting and coaching app for our Age of Empires IV ranked team squad: chew, Rosemite, jMulla and Mophat21.

**Live site:** https://okeejack.github.io/aoe4/

## What's in it

- **Game detail:** age-up times, villagers, gather rate, APM and fights in wins vs losses vs opponents, from each game's AoE4World summary.
- **Matchup planner:** pick a map and lineup to see win rates, likely civs, counter-civs and maps to veto.
- **Win predictor:** a logistic model of win chance from the MMR gap, map, civs and enemy civs, with each factor's effect.
- **Leaks:** situations where we win less or more than usual, ranked by wins gained or lost and marked by how likely they are to be real.
- **Tilt check:** win rate by session game number and recent results, plus a stop-loss simulation.
- **Squad overview and player pages:** ratings over time, civs, maps, game length and opponent strength.

## How it updates

`.github/workflows/refresh.yml` runs every night around 3am Pacific (and on demand from the **Actions** tab). It runs `scripts/refresh.py`, which:

1. pulls every ranked team game for the players in `config.json` from the [AoE4World API](https://aoe4world.com/api),
2. writes `data/summary.json` (per-player stats) and `data/analysis.json` (leaks, tilt check, predictor model),
3. commits the changes. GitHub Pages then serves the updated site.

## Changing things

- **Add or swap players:** edit `config.json` (name and AoE4World profile ID, which is the number in the profile URL).
- **Change the page:** edit `app-template.html`, then run `python scripts/build_app.py app-template.html fetch index.html`.

Data: AoE4World public API. Ranked 2v2, 3v3 and 4v4 only. Play styles are inferred from results, not replays.
