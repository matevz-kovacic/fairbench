"""Named patient archives are obtained from the supplied source handle only."""


def find(sources, name):
    matches = [item for release in sources.releases for item in release.files if item.name == name]

    if len(matches) != 1:
        raise ValueError("Expected exactly one patient source file: " + name)

    return matches[0]
