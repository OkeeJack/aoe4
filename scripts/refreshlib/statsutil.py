"""Small aggregations and the win-rate checks the page displays.

MIN_GAMES is the one sample-size cutoff: a win rate on fewer games than this
is shown, with its count, and marked too few games. The page uses the same
number.
"""
import math

MIN_GAMES = 10
WILSON_Z = 1.96  # 95% Wilson score interval
FDR_Q = 0.05     # Benjamini-Hochberg false-discovery rate for a family of splits


def too_few_games(n, minimum=MIN_GAMES):
    return n < minimum


def two_sided_p(z):
    """Two-sided p-value for a standard normal z. 0 maps to 1."""
    if z is None or math.isnan(z):
        return 1.0
    tail = 0.5 * (1 + math.erf(abs(z) / math.sqrt(2)))
    return min(1.0, 2 * (1 - tail))


def benjamini_hochberg(p_values, q=FDR_Q):
    """Which tests survive a Benjamini-Hochberg correction at false-discovery rate q.

    Returns a bool per input, in the input order. The largest rank k with
    p(k) <= q*k/m keeps every test of that rank or better.
    """
    m = len(p_values)
    keep = [False] * m
    if not m or q <= 0:
        return keep
    order = sorted(range(m), key=lambda i: (p_values[i], i))
    cutoff = -1
    for rank, i in enumerate(order, start=1):
        if p_values[i] <= q * rank / m:
            cutoff = rank
    if cutoff < 0:
        return keep
    for rank, i in enumerate(order, start=1):
        if rank <= cutoff:
            keep[i] = True
    return keep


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


def intervals_differ(wins_a, n_a, wins_b, n_b, z=WILSON_Z):
    """True when two win rates have non-overlapping Wilson intervals.

    A benchmark is worth showing as a mark only when hitting it and missing it
    separate like this. Equal rates, or either side with no games, do not.
    """
    a, b = wilson_interval(wins_a, n_a, z), wilson_interval(wins_b, n_b, z)
    if not a or not b:
        return False
    return a[1] < b[0] or b[1] < a[0]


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
