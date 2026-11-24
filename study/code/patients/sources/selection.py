"""
Unit: patients.sources.selection
Layer: Core
Purpose: Select the newest published patient-source release within the study date.
Contract: Pure over validated catalogue records. Include the entire UTC date.
          Select the release first; missing or subsequently replaced required files
          cannot silently cause a fallback to a different source version.
"""

from datetime import datetime


def select(releases, study_date, required_files):
    eligible = [
        release for release in releases
        if datetime.fromisoformat(release["available_at"]).date() <= study_date
    ]

    if not eligible:
        raise ValueError("No published patient-source release is available by " + study_date.isoformat())

    selected = max(
        eligible,
        key=lambda item: (datetime.fromisoformat(item["available_at"]), int(item["id"])),
    )
    available = {item["name"]: item for item in selected["files"]}

    if len(available) != len(selected["files"]):
        raise ValueError("Patient-source release repeats a filename")

    for name in required_files:
        if name not in available:
            raise ValueError("Selected patient-source release lacks " + name)

        for field in ("created_at", "updated_at"):
            timestamp = available[name].get(field)

            if timestamp and datetime.fromisoformat(timestamp).date() > study_date:
                raise ValueError("Current bytes of " + name + " were created or updated after the study date")

    return selected
