"""Customer import helpers."""


def normalize_name(value):
    return " ".join(value.strip().split()).title()
