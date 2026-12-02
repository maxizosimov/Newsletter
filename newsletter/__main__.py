"""Usage: python -m newsletter [run|ingest|cluster|triage|enrich|umbrella|models|repos|videos|products|grades|discover|render]"""

import sys
import traceback

from . import cluster, db, discover, enrich, grades, ingest, models, products, render, repos, videos, triage, umbrella

STEPS = {
    "ingest": ingest.run,
    "cluster": cluster.run,
    "triage": triage.run,
    "enrich": enrich.run,
    "umbrella": umbrella.run,
    "models": models.run,
    "repos": repos.run,
    "videos": videos.run,
    "products": products.run,
    "grades": grades.run,
    "discover": discover.run,
    "render": render.run,
}


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd != "run" and cmd not in STEPS:
        sys.exit(__doc__)
    conn = db.connect()
    db.sync_sources(conn, ingest.now_utc().isoformat())
    # One step crashing must not stop the rest: the page is still written from what the others did.
    failed = []
    for name, step in STEPS.items():
        if cmd in ("run", name):
            try:
                step(conn)
            except Exception:
                traceback.print_exc()
                conn.rollback()
                failed.append(name)
    if failed:
        sys.exit(f"failed steps: {', '.join(failed)}")


if __name__ == "__main__":
    main()
