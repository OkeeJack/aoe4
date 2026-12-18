---
name: aoe4-wrapped
description: Build or change the squad's AoE4 Wrapped, the Spotify-style yearly recap with slides per player. Use when asked to update Wrapped, add a slide or stat, change titles or quotes, add clips, or make it for another year.
---

# AoE4 Wrapped

Output is `~/aoe4-wrapped/<year>.html`. The public edition is also `wrapped.html` in the repo, served at okeejack.github.io/aoe4/wrapped.html and linked from the site's tab bar. Read the `aoe4-replay-data` skill before adding a stat.

## Rebuild

```
python3 scripts/wrapped_fetch.py 2026      # game lists, about a minute
python3 scripts/wrapped_replays.py 2026    # counts from ~/aoe4-replays, seconds
python3 scripts/wrapped_stats.py 2026      # everything per player
python3 scripts/wrapped_chat.py 2026       # each player's own chat; slow the first time, then only new games
python3 scripts/wrapped_stats.py 2026      # again, now with the chat
python3 scripts/wrapped_odd.py 2026        # sheep, scouts and wololos from full recordings, about a minute
python3 scripts/wrapped_fun.py 2026        # side quests: best unit, town center kills, traders, first blood, houses
python3 scripts/wrapped_page.py 2026
```

Changing only words or looks needs just `wrapped_page.py`. To publish, rebuild with `--public` and commit `wrapped.html` with the changes. Run `fetch_replays.py` first if there are new games.

`wrapped_page.py 2026 --plus` builds `2026-plus.html`, an interactive edition from the same template and data plus `scripts/wrapped_plus.py`, `wrapped-plus.css` and `wrapped-plus.js`. After changing `wrapped-template.html`, build and check both.

## From a fresh clone (no ~/aoe4-wrapped)

`python3 scripts/wrapped_page.py 2026` rebuilds `wrapped.html` from `wrapped/data/2026_public.json`, which every `--public`
build saves. Edit `wrapped-template.html` (slides, looks) or `wrapped/2026_copy.json` (titles, AKA names, words), run it,
then commit `wrapped.html`. New numbers need the full pipeline above, which needs the replays (`fetch_replays.py` gets them)
and, for the odd and fun stats, the full recordings in `~/aoe4-replay-viewer/recordings`, which only exist on the machine
that recorded them.

## Where things live

- `wrapped-template.html`: all slides, in `slides(p)` and `talk(p,c)`.
- `wrapped/<year>_copy.json` (in the repo): the written part for each player: `title`, `why`, `colors`, `chat` (heading), `scenes` (`g` game id, `h`, `p`) and `aka` (`[name, why]`, the Also known as slide). Chat quotes (`[text, game id]`) are private: `~/aoe4-wrapped/data/<year>_quotes.json`, never in the repo. Times, maps, results and teammates' lines are filled in from the data, so don't type them in.
- Chat is one slide: the first of `scenes`. The rest stays in the `#chat` archive. `odd` in `copy.json` (`h`, `p`, `more`) heads the odd-stats slide.
- `~/aoe4-wrapped/clips/<year>_<player>_<slot>.mp4`: appears on its slide by itself. Slots: `kills`, `kd`, `comeback`, `upset`, `villagers`, `quick`, `long`.
- `wrapped/fonts`: embedded in the page.
- Guests (fewer than 20 games, but given a title in the copy file) get a short page from `guest()` in the template.

Regulars are the squad in `config.json` plus anyone with 20 or more games alongside them.

## Writing it

- Tease with the player's own words and numbers. Don't invent motives.
- Check every claim in `copy.json` against the data again after a rebuild; counts move during the year.
- Give small samples a floor (maps 4 games, enemy civs 7, teammates 10) and say what a number covers.
- Quotes are real messages between friends. Ask before sharing the page outside the squad.

## Check it

Screenshot slides with headless Chrome at `#<player>/<slide>` for every player, at 1440x900 and 500x950. `#chat` lists every line anyone typed. Long headings, zero values and five- or six-digit numbers are what usually break.
