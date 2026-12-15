#!/usr/bin/env bash
# Restore data/newsletter.db from the fetched data branch (FETCH_HEAD).
set -euo pipefail
if git cat-file -e FETCH_HEAD:newsletter.db.zst 2>/dev/null; then
  git show FETCH_HEAD:newsletter.db.zst > data/newsletter.db.zst
  zstd -dqf --rm data/newsletter.db.zst -o data/newsletter.db
else
  # Older layout: a plain database. Read once; the next save stores it compressed.
  git show FETCH_HEAD:newsletter.db > data/newsletter.db
fi
ls -l data/newsletter.db
