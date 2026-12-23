"""Supplier import helpers."""


def normalize_name(value):
    cleaned = value.strip().split()
    return " ".join(cleaned).title()
