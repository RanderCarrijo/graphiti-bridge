"""Pure projection helpers. Disk writes require a separately validated writer."""

START = "<!-- graphiti:start -->"
END = "<!-- graphiti:end -->"


def merge_managed(existing, generated):
    """Replace one managed block while retaining all text outside it exactly."""
    if (existing.count(START) != 1 or existing.count(END) != 1
            or START in generated or END in generated):
        raise ValueError("Ambiguous managed block")
    start = existing.index(START) + len(START)
    end = existing.index(END)
    if start >= end:
        raise ValueError("Invalid managed block ordering")
    # Keep the existing newline convention and avoid changes to human text.
    newline = "\r\n" if "\r\n" in existing[start:end] else "\n"
    normalized = generated.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return existing[:start] + newline + normalized.replace("\n", newline) + newline + existing[end:]
