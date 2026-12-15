"""AoE4World HTTP client. A fixture directory stands in for the network in tests."""
import json, os, time, urllib.error, urllib.request

API = "https://aoe4world.com/api/v0"


def make_getter(fixture, api=API):
    def get(path, base=None, tries=4, timeout=60):
        if base is None:
            base = api
        if fixture:
            fn = os.path.join(fixture, path.strip("/").replace("/", "_").replace("?", "_").replace("&", "_").replace("=", "-") + ".json")
            with open(fn) as f:
                return json.load(f)
        for attempt in range(tries):
            try:
                req = urllib.request.Request(base + path, headers={"User-Agent": "aoe4-squad-scouting (github.com/OkeeJack/aoe4)"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (404, 410) or attempt == tries - 1:
                    raise
                time.sleep(int(e.headers.get("Retry-After") or 3 * (attempt + 1)) if e.code == 429 else 3 * (attempt + 1))
            except Exception:
                if attempt == tries - 1:
                    raise
                time.sleep(3 * (attempt + 1))
    return get
