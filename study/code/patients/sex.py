"""Preserve supported sex values; never silently turn OTHER_SEX into UNKNOWN."""

from .models import UnsupportedPatient


SUPPORTED = ("MALE", "FEMALE", "UNKNOWN_SEX")


def exomiser(value):
    if value not in SUPPORTED:
        raise UnsupportedPatient("unsupported_sex")
    return value


def lirical(value):
    value = exomiser(value)
    return "UNKNOWN" if value == "UNKNOWN_SEX" else value
