"""Read every PDF in a folder and say whether each adds up to its own printed totals.

    python -m app.check_pdfs /path/to/folder
"""
import glob
import os
import sys

from .parsers import parse_pdf


def main(folder: str) -> int:
    bad = 0
    for path in sorted(glob.glob(os.path.join(folder, "**", "*.pdf"), recursive=True)):
        r = parse_pdf(path)
        ok = r.check_ok
        flag = "OK " if ok else ("?? " if ok is None else "!! ")
        bad += ok is False or bool(r.unread_lines)
        print(f"{flag}{r.kind:17} {r.date_from} {len(r.rows):4} rows {r.parsed_tonnes:10.2f} t"
              f"  printed {r.printed_tonnes}  unread {len(r.unread_lines)}  {os.path.basename(path)}")
        for line in r.unread_lines:
            print("      unread:", line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
