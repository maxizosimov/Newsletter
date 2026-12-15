#!/usr/bin/env bash
# Where the database lives between runs: files on the "db" GitHub release (up to 2 GB each).
#   newsletter.db.zst         the working database, replaced every run
#   archive-YYYY-MM.db.zst    what the 30-day cleanup moved out that month (see newsletter/archive.py)
#
#   .github/db.sh restore           data/newsletter.db, plus the archives the cleanup may add to
#   .github/db.sh restore --page    data/newsletter.db only (for rendering the page)
#   .github/db.sh save              upload both, only if restore succeeded
#
# Needs GH_TOKEN and GITHUB_REPOSITORY. The old data branch is read once if the release has no
# database yet, and is then kept as a best-effort backup while the file still fits in git.
set -euo pipefail

TAG=db
REPO="${GITHUB_REPOSITORY:?}"
mkdir -p data/archive

# The months the cleanup can write to this run: articles turn 30 days old in this month or the last.
months() { date -u +%Y-%m; date -u -d '-35 days' +%Y-%m; }

from_branch() {
  if git fetch --depth 1 origin data 2>/dev/null; then
    .github/restore-db.sh
  else
    echo "No saved database anywhere yet, starting fresh"
  fi
}

restore() {
  local assets
  if ! assets=$(gh release view "$TAG" --repo "$REPO" --json assets -q '.assets[].name' 2>"$RUNNER_TEMP/gh.err"); then
    if grep -qi "release not found" "$RUNNER_TEMP/gh.err"; then
      echo "No $TAG release yet"
      from_branch
      touch data/.restored
      return
    fi
    # GitHub is unreachable: don't start from an empty database, and don't let saving overwrite anything.
    cat "$RUNNER_TEMP/gh.err"
    exit 1
  fi
  if grep -qx newsletter.db.zst <<<"$assets"; then
    gh release download "$TAG" --repo "$REPO" -p newsletter.db.zst -D data --clobber
    zstd -dqf --rm data/newsletter.db.zst -o data/newsletter.db
  else
    from_branch
  fi
  if [[ "${1:-}" != --page ]]; then
    for m in $(months | sort -u); do
      if grep -qx "archive-$m.db.zst" <<<"$assets"; then
        gh release download "$TAG" --repo "$REPO" -p "archive-$m.db.zst" -D data/archive --clobber
        zstd -dqf --rm "data/archive/archive-$m.db.zst" -o "data/archive/$m.db"
      fi
    done
  fi
  ls -l data/newsletter.db data/archive
  touch data/.restored
}

upload() {
  for attempt in 1 2 3; do
    gh release upload "$TAG" --repo "$REPO" --clobber "$@" && return
    echo "upload failed (attempt $attempt), retrying"
    sleep $((attempt * 10))
  done
  return 1
}

save() {
  if [[ ! -f data/.restored ]]; then
    echo "The database was not restored this run, so nothing is saved over the stored copy"
    exit 1
  fi
  if ! gh release view "$TAG" --repo "$REPO" >/dev/null 2>&1; then
    gh release create "$TAG" --repo "$REPO" --prerelease --title "Database" \
      --notes "The pipeline's saved database and monthly archives, replaced by every run. Not a software release."
  fi
  local out="$RUNNER_TEMP/store"
  rm -rf "$out" && mkdir -p "$out"
  python -m newsletter.store pack data/newsletter.db "$out/newsletter.db.zst"
  local files=("$out/newsletter.db.zst")
  for f in data/archive/*.db; do
    [[ -e "$f" ]] || continue
    zstd -19 -T0 -q -f "$f" -o "$out/archive-$(basename "$f" .db).db.zst"
    files+=("$out/archive-$(basename "$f" .db).db.zst")
  done
  upload "${files[@]}"
  ls -l "$out"

  # Backup on the old data branch while it still fits under git's 100 MB file limit.
  if (( $(stat -c %s "$out/newsletter.db.zst") < 95000000 )); then
    (
      cd "$out" && rm -f archive-*.db.zst && git init -q -b data && git add newsletter.db.zst &&
      git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit -qm "Update data" &&
      git push -qf "https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git" data
    ) || echo "backup to the data branch failed; the release copy is saved"
  fi
}

"$@"
