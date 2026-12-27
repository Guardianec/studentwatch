"""Planning from visible aggregates only. No predictions about individual learners."""
from math import ceil
from statistics import mean, median


def estimates(history, horizon):
    # Theil–Sen slope resists a single unusually busy month. Anchor on median residual.
    slope = median((y - x) / (j - i) for i, x in enumerate(history)
                   for j, y in enumerate(history) if i < j)
    level = median(y - i * slope for i, y in enumerate(history))
    return {
        "last": history[-1],
        "recent": median(history[-3:]),
        "trend": max(0, level + slope * (len(history) - 1 + horizon)),
        "alternating": history[-2 if horizon % 2 else -1],
    }


def combine(values, past):
    # Shrink differences when evidence is sparse. At the first origin use equal weights.
    weights = {key: 1 / (1 + mean(errors)) ** 2 if errors else 1 for key, errors in past.items()}
    return sum(values[key] * weight for key, weight in weights.items()) / sum(weights.values())


def projection(series, horizon):
    values = estimates(series, horizon)
    past = {key: [] for key in values}
    residuals = []
    equal_errors = []
    # At origin n only errors with a target strictly before n are observable.
    for n in range(3, len(series) + 1):
        if n >= 3 + horizon:
            historical = estimates(series[:n - horizon], horizon)
            for key, estimate in historical.items():
                past[key].append(abs(series[n - 1] - estimate))
        if n + horizon <= len(series):
            candidates = estimates(series[:n], horizon)
            equal_errors.append(abs(series[n + horizon - 1] - mean(candidates.values())))
            guess = combine(candidates, past)
            residuals.append(abs(series[n + horizon - 1] - guess))
    target = combine(values, past)
    margin = max(residuals)
    return {"value": round(target), "low": max(0, int(target - margin)), "high": ceil(target + margin),
            "checks": len(residuals), "mae": round(mean(residuals), 2),
            "equal": {"value": round(mean(values.values())), "mae": round(mean(equal_errors), 2)},
            "methods": {key: {"value": round(value), "mae": round(mean(past[key]), 2)}
                        for key, value in values.items()}}


def outlook(series):
    if len(series) < 8 or any(value is None for value in series):
        return []
    return [projection(series, horizon) for horizon in (1, 2, 3)]
