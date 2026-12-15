"""Small aggregations and the win-rate checks the page displays.

MIN_GAMES is the one sample-size cutoff: a win rate on fewer games than this
is shown, with its count, and marked too few games. The page uses the same
number.
"""
import math

MIN_GAMES = 10
WILSON_Z = 1.96  # 95% Wilson score interval


def too_few_games(n, minimum=MIN_GAMES):
    return n < minimum


def wilson_interval(wins, n, z=WILSON_Z):
    """95% Wilson score interval for wins/n, as proportions in [0, 1]. None when n is 0."""
    if not n or n < 0 or wins < 0 or wins > n:
        return None
    phat = wins / n
    z2 = z * z
    denom = 1 + z2 / n
    centre = (phat + z2 / (2 * n)) / denom
    margin = z * math.sqrt(phat * (1 - phat) / n + z2 / (4 * n * n)) / denom
    return (max(0.0, centre - margin), min(1.0, centre + margin))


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
