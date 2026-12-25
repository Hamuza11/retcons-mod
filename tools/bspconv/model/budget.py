"""Triangle budget split helpers shared by the mesh simplifier and the old API."""


def split_budget(counts, target, weights=None):
    """Splits a triangle budget across parts by importance (surface area x triangle count when
    weights are given), keeping up to four triangles for small parts within a limited floor pool.
    Tiny detailed pieces still survive, but many of them cannot take the budget from the main shape."""
    total = sum(counts)
    if total <= target or total <= 0:
        return list(counts)
    n = len(counts)
    budget = [0] * n
    active = [i for i, c in enumerate(counts) if c > 0]
    if not active:
        return budget
    w = [max(0.0, float(weights[i])) if (weights is not None and i < len(weights)) else float(counts[i])
         for i in range(n)]
    if sum(w[i] for i in active) <= 0:
        w = [float(c) for c in counts]
    if target < len(active):
        for i in sorted(active, key=lambda i: (w[i], counts[i]), reverse=True)[:max(0, target)]:
            budget[i] = 1
        return budget
    for i in active:
        budget[i] = 1
    extra = target - len(active)
    if extra <= 0:
        return budget
    # Keep up to four triangles on every part, but spend at most a fifth of the budget on those
    # floors; other small parts get one triangle each and the rest goes by importance.
    floor_pool = min(extra, max(0, target // 5))
    while floor_pool > 0:
        changed = False
        for i in sorted(active, key=lambda i: counts[i]):
            if floor_pool <= 0:
                break
            if budget[i] < min(counts[i], 4):
                budget[i] += 1
                floor_pool -= 1
                changed = True
        if not changed:
            break
    left = target - sum(budget)
    # Water-fill the rest by weight, never assigning a part more than its own triangle count.
    cand = [i for i in active if budget[i] < counts[i] and w[i] > 0]
    while left > 0 and cand:
        tw = sum(w[i] for i in cand)
        if tw <= 0:
            break
        shares = [left * w[i] / tw for i in cand]
        added = 0
        for k, i in enumerate(cand):
            room = counts[i] - budget[i]
            add = min(room, int(shares[k]))
            budget[i] += add
            left -= add
            added += add
        cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
        if added == 0:
            if not cand or left <= 0:
                break
            # Everything left has a share below one triangle: give one to the biggest remainder.
            k = max(range(len(cand)), key=lambda j: shares[j] - int(shares[j])) if len(cand) == len(shares) else 0
            i = cand[k]
            budget[i] += 1
            left -= 1
            cand = [i for i in cand if budget[i] < counts[i] and w[i] > 0]
    return budget
