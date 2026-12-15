"""Pack the database for saving: python -m newsletter.store pack <db> <out.zst>

It is saved as a file on the "db" GitHub release (see .github/db.sh), where a file can be up to
2 GB. The working database never reclaims the space freed by pruning, so the stored copy is
vacuumed and compressed. If it is ever still too big, old raw articles are dropped from the stored
copy, oldest first, until it fits (the monthly archive already holds anything past retention). Launches, releases, the model
catalog and repo history are never touched.
"""

import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Well under the 2 GB limit for a release file.
MAX_BYTES = 1536 * 1024 * 1024
# How far back articles are kept when the packed file is still too big, tried in order.
FALLBACK_DAYS = (21, 14, 7, 3)


def compress(src: Path, dest: Path) -> int:
    subprocess.run(["zstd", "-19", "-T0", "-q", "-f", str(src), "-o", str(dest)], check=True)
    return dest.stat().st_size


def drop_items_before(db: Path, days: int) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")  # links and video mentions go with their article
    with conn:
        # Releases hang off their story, which goes once it has no articles, so a release's
        # articles stay (until the normal retention in ingest.prune).
        conn.execute("DELETE FROM items WHERE published < ? AND (story_id IS NULL OR story_id NOT IN "
                     "(SELECT story_id FROM releases))", (cutoff,))
        conn.execute("DELETE FROM stories WHERE id NOT IN "
                     "(SELECT DISTINCT story_id FROM items WHERE story_id IS NOT NULL)")
        conn.execute("DELETE FROM umbrellas WHERE id NOT IN "
                     "(SELECT DISTINCT umbrella_id FROM stories WHERE umbrella_id IS NOT NULL)")
    conn.execute("VACUUM")
    conn.close()


def pack(db: Path, out: Path) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "newsletter.db"
        conn = sqlite3.connect(db)
        conn.execute("VACUUM INTO ?", (str(copy),))
        conn.close()
        size = compress(copy, out)
        print(f"store: packed to {size / 1e6:.1f} MB")
        for days in FALLBACK_DAYS:
            if size <= MAX_BYTES:
                break
            drop_items_before(copy, days)
            size = compress(copy, out)
            print(f"store: kept {days} days of articles, now {size / 1e6:.1f} MB")
        if size > MAX_BYTES:
            sys.exit(f"store: still {size / 1e6:.1f} MB after pruning")
    return size


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "pack":
        sys.exit(__doc__)
    pack(Path(sys.argv[2]), Path(sys.argv[3]))
