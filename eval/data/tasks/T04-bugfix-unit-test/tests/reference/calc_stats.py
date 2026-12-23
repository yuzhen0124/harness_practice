"""Simple statistics helpers used by the reporting job."""


def mean(values):
    return sum(values) / len(values)


def median(values):
    ordered = sorted(values)
    size = len(ordered)
    if size % 2:
        return ordered[size // 2]
    return (ordered[size // 2 - 1] + ordered[size // 2]) / 2
