"""Small aggregations shared by the refresh stages."""


def pct(w, n):
    return 100.0 * w / n if n else 0.0


def wl(games):
    return [len(games), sum(g["win"] for g in games)]


def agg(games, key):
    """[[key, games, wins], ...] sorted by games desc; key may return a list."""
    from collections import defaultdict
    m = defaultdict(lambda: [0, 0])
    for g in games:
        ks = key(g)
        for k in (ks if isinstance(ks, list) else [ks]):
            if k is None or k == "":
                continue
            m[k][0] += 1
            m[k][1] += g["win"]
    return [[k, n, w] for k, (n, w) in sorted(m.items(), key=lambda kv: -kv[1][0])]


def avg_mmr(ps):
    v = [p.get("mmr") for p in ps if p.get("mmr") is not None]
    return round(sum(v) / len(v)) if v else None


def med(v):
    import statistics
    v = [x for x in v if x is not None]
    return round(statistics.median(v), 1) if v else None
