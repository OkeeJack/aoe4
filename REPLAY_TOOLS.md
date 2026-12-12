# Replay and film tools

Run these examples from the checkout with Python 3.11 or newer. Set the player names, numeric AoE4World profile IDs and timezone in your local `config.json`. Use file-safe names matching the replay. Review exports before sharing. Reports and videos may contain player names, chat or anything covering the game window.

## Review a match

The parser and its license are in `scripts/vendor`. You can start with a local file or fetch recent ranked team games. Downloads and reports go in `~/aoe4-replays`. The server may no longer have older games.

```sh
python scripts/replay_report.py game.rec -o game.html
python scripts/fetch_replays.py 10
python scripts/replay_report.py --all
python scripts/highlight_search.py
```

Open `~/aoe4-replays/index.html`. The search reads dated reports and writes `~/aoe4-film/legends/candidates.json`. To include other players pass `--roster path/to/config.json`. Match metrics in `data/game_metrics.json` supply kill totals and villager loss estimates where available. Check the replay before assigning credit. Orders show intent and match totals cannot prove what happened in one fight.

## Film tracked gameplay

This experimental workflow uses Steam on Linux with Proton, X11, xrandr, xdotool, xwininfo, FFmpeg with x11grab and H.264 NVENC, and ffprobe. Launch AoE IV once to create settings, then close it. The default Steam library is `~/.local/share/Steam/steamapps`. Adjust APPS in `play_replay.py` for another library.

```sh
git clone https://github.com/BigManJohn000/aoe4-replay-viewer.git ~/aoe4-replay-viewer
mkdir -p ~/aoe4-replay-viewer/{linux,winpy,recordings,replays}
cp scripts/viewer_linux/send.py ~/aoe4-replay-viewer/linux/
python -m pip install numpy opencv-python Pillow
```

Extract the Windows x64 Python 3.12 embeddable package into `~/aoe4-replay-viewer/winpy` so it contains python.exe. Use only trusted local files. The helper sends Lua to the replay console in developer mode. The launcher briefly changes focus and may temporarily switch primary monitors. It stages a copy labeled with the installed build. Simulation changes across patches can still break playback. Stop on a desync and use a matching build.

Save this example as `shots.json` and adjust the time and map coordinates to your fight. Times are game seconds. Zoom 0 gives the widest view. Optionally add `"follow":{"owner":1,"cat":"cavalry"}` to track one group.

```json
[{"id":"hold","t0":650,"t1":690,"x":-83,"z":118,"speed":1.5,"zoom":0,"ui":true}]
```

```sh
python scripts/play_replay.py game.rec --record
python scripts/direct_replay.py ~/aoe4-replay-viewer/viewer/data/game.js shots.json > tracked.json
python scripts/film_replay.py game.rec tracked.json clips
python scripts/smooth_replay.py clips/hold.mp4 clips/smooth.mp4
```

The first run extracts unit tracks. The second game launch records silent 1080p video from the screen. Leave the window uncovered. The last command is optional. Filming temporarily edits configuration_system.lua and restores it on exit. After a crash check configuration_system.before-filming.lua in the Proton game documents folder before retrying.

For a review page put `session.json` in clips and run `python scripts/film_page.py clips`. Use the converted game filename without .js and clip names without .mp4.

```json
{"game":"game","us":["Player"],"title":"The hold","sub":"Nagari","lead":"Watch the crossing.","work":[["Regroup","Wait for help."]],"moments":[{"clip":"hold","at":650,"kind":"good","who":"Player","title":"The crossing","what":"Help arrives.","why":"Both armies fight together."}]}
```

## Make a reel

For an illustrated order map, install Lato fonts under /usr/share/fonts/truetype/lato. Run `python scripts/replay_report.py game.rec -o game.data`, save the shots example as game.json with an extra player field matching a player name, then run `python scripts/highlight_board.py game`. This renders the first window to game.map.mp4. Add --test for a PNG preview.

For synthetic narration, install kokoro-onnx and soundfile alongside the video dependencies. Put kokoro-v1.0.onnx and voices-v1.0.bin from the Kokoro ONNX model release in a dedicated working folder. Run the renderer there using its absolute script path. Paths are relative to the working folder. Each scene needs enough source footage for its spoken lines. The renderer replaces the soundtrack and writes cached WAV files, mix.wav and reel.mp4.

```json
{"title":"Replay review","scenes":[{"file":"hold.mp4","offset":0,"title":"The hold","stat":"2","detail":"armies","lines":["Watch the reinforcements."],"map":"Nagari","tag":"DEFENSE","watch":"The crossing"}]}
```

```sh
python /path/to/scripts/render_reel.py plan.json --voice
python /path/to/scripts/render_reel.py plan.json
```

Run `python scripts/build_highlights.py clips/library.json` to write clips/index.html. Reference local media relative to the manifest. Use gameplay for the full recording and mapCut for an optional illustrated version. The player starts with gameplay when both footage and an order map exist. A shared speed control applies to every clip. Other kinds include Player reels and Matches.

```json
[{"file":"reel.mp4","poster":"hold.jpg","gameplay":"hold.mp4","player":"Player","kind":"Moments","title":"The hold","game":"Nagari","date":"2026","seconds":12,"medium":"Narrated","tags":["Defensive holds"],"lines":["Watch the reinforcements."]}]
```

## Annual Wrapped

```sh
python scripts/wrapped_fetch.py 2026
python scripts/wrapped_replays.py 2026
python scripts/wrapped_stats.py 2026
python scripts/wrapped_page.py 2026 --plus
```

Open `~/aoe4-wrapped/2026-plus.html`. Omit --plus for the basic edition. The replay step is optional. Replay slides depend on local coverage. Optional data/2026_copy.json under ~/aoe4-wrapped maps player names to title, why and colors. Available colors are azure, vert, or and gules.

Chat collection is separate. Only run wrapped_chat.py for a private archive with permission from the players. If data/2026_chat.json exists, generated summaries and pages can embed messages. Move it aside and regenerate both stats and pages for a chat-free copy.
