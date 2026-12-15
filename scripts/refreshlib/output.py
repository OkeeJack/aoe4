"""Write the cache, targets and the JSON the site reads."""
import json, os


def write_outputs(data_dir, cache_path, targets_path, cache, targets, summary, analysis, details):
    os.makedirs(data_dir, exist_ok=True)
    with open(cache_path, "w") as f:
        json.dump(cache, f, separators=(",", ":"))
    with open(targets_path, "w") as f:
        json.dump(targets, f, indent=1)
    for fn, obj in (("summary.json", summary), ("analysis.json", analysis), ("details.json", details)):
        with open(os.path.join(data_dir, fn), "w") as f:
            json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
