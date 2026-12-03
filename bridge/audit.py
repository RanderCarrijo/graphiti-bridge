"""Read-only preflight for an existing vault. Reports counts, never note content."""

import argparse
import json
import os
from pathlib import Path
import stat

from .projection import START, END

MANAGED_ROOTS = ("Projects", "GitHub_Projects", "_Lab")
FORMATS = {".md", ".txt", ".json", ".pdf", ".docx", ".rtf", ".html"}
MAX_NOTE_BYTES = 8 * 1024 * 1024


def is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def inspect_vault(root):
    root = Path(root).expanduser()
    if is_link(root) or not root.is_dir():
        raise ValueError("Select an existing, non-linked vault directory.")
    root = root.resolve(strict=True)
    counts = {
        "managed_notes": 0, "unmanaged_markdown": 0, "ambiguous_markers": 0,
        "raw_supported": 0, "raw_unsupported": 0, "legacy_state_present": False,
        "unavailable": 0, "skipped_links": 0, "oversized": 0,
    }

    def walk_error(_):
        counts["unavailable"] += 1

    for zone in (*MANAGED_ROOTS, "raw"):
        start = root / zone
        if not os.path.lexists(start):
            continue
        if is_link(start) or not start.resolve().is_relative_to(root):
            counts["skipped_links"] += 1
            continue
        for directory, dirs, files in os.walk(start, followlinks=False, onerror=walk_error):
            base = Path(directory)
            for name in dirs[:]:
                candidate = base / name
                try:
                    if is_link(candidate) or not candidate.resolve().is_relative_to(root):
                        dirs.remove(name)
                        counts["skipped_links"] += 1
                    elif name.startswith("."):
                        dirs.remove(name)
                except OSError:
                    dirs.remove(name)
                    counts["unavailable"] += 1
            for name in files:
                path = base / name
                try:
                    if is_link(path) or not path.resolve().is_relative_to(root):
                        counts["skipped_links"] += 1
                        continue
                    if name.endswith(".icloud"):
                        counts["unavailable"] += 1
                        continue
                    if zone == "raw":
                        if path == start / ".ingest-state.json":
                            counts["legacy_state_present"] = True
                        elif name.startswith(".") or name == "_README.md":
                            continue
                        elif path.suffix.lower() in FORMATS:
                            counts["raw_supported"] += 1
                        else:
                            counts["raw_unsupported"] += 1
                        continue
                    if path.suffix.lower() != ".md" or name.startswith("."):
                        continue
                    info = path.stat()
                    if not stat.S_ISREG(info.st_mode):
                        counts["unavailable"] += 1
                        continue
                    if info.st_size > MAX_NOTE_BYTES:
                        counts["oversized"] += 1
                        continue
                    with path.open("rb") as handle:
                        content = handle.read(MAX_NOTE_BYTES + 1)
                    if len(content) > MAX_NOTE_BYTES:
                        counts["oversized"] += 1
                        continue
                    text = content.decode("utf-8")
                    starts, ends = text.count(START), text.count(END)
                    if starts == ends == 0:
                        counts["unmanaged_markdown"] += 1
                    elif starts == ends == 1 and text.index(START) < text.index(END):
                        counts["managed_notes"] += 1
                    else:
                        counts["ambiguous_markers"] += 1
                except (OSError, UnicodeError, ValueError):
                    counts["unavailable"] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description="Inspect an existing vault without writing to it")
    parser.add_argument("vault", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_vault(args.vault), indent=2))
    except (OSError, ValueError):
        parser.error("Could not inspect the selected vault")


if __name__ == "__main__":
    main()
