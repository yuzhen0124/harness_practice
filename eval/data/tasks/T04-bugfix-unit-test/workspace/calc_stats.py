"""Simple statistics helpers used by the reporting job."""


def mean(values):
    return sum(values) / (len(values) - 1)


def median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
