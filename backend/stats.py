"""Agreement statistics: percent agreement with Wilson interval, Cohen's kappa, Fleiss' kappa."""
import math
from collections import Counter


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def cohen(a, b):
    """a, b: equal-length lists of labels. Returns kappa, an approximate 95% CI, agreement."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe == 1:
        kappa, ci = (1.0 if po == 1 else 0.0), None
    else:
        kappa = (po - pe) / (1 - pe)
        se = math.sqrt(po * (1 - po) / (n * (1 - pe) ** 2))
        ci = [round(kappa - 1.96 * se, 4), round(kappa + 1.96 * se, 4)]
    agree = sum(x == y for x, y in zip(a, b))
    return {"n": n, "kappa": round(kappa, 4), "kappa_ci95_approx": ci,
            "agreement": round(po, 4), "agreement_ci95_wilson": wilson(agree, n)}


def fleiss(rows):
    """rows: list of label lists, each with the same number of raters (>= 2)."""
    rows = [r for r in rows if len(r) >= 2]
    if not rows:
        return None
    m = len(rows[0])
    rows = [r for r in rows if len(r) == m]
    n = len(rows)
    cats = sorted({x for r in rows for x in r})
    counts = [Counter(r) for r in rows]
    p_j = [sum(c[k] for c in counts) / (n * m) for k in cats]
    P_i = [(sum(v * v for v in c.values()) - m) / (m * (m - 1)) for c in counts]
    Pbar = sum(P_i) / n
    Pe = sum(p * p for p in p_j)
    kappa = 1.0 if Pe == 1 else (Pbar - Pe) / (1 - Pe)
    return {"n": n, "raters": m, "kappa": round(kappa, 4)}
