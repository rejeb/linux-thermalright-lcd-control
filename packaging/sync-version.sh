#!/bin/bash
# Rewrite the packaging metadata in packaging/obs/ so it matches the version in
# pyproject.toml, and record the commits that went into that version.
#
# This exists because the packaging metadata is uploaded to OBS BY HAND through
# the web UI as often as it is by publish.sh. publish.sh injected the version
# into throwaway copies, which left the in-repo files stale and meant a manual
# upload shipped the previous version's .dsc/changelog with the new tarball —
# the deb version comes from the changelog's top entry alone, so apt saw nothing
# to upgrade. Keeping the repo files correct makes both routes equivalent.
#
# Changelog entries accumulate: the newest is prepended, older ones are kept.
# Re-running for a version already at the top REPLACES that entry, so it can be
# run repeatedly as commits land before a release.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OBS="$REPO_ROOT/packaging/obs"
PKGNAME="thermalright-lcd-control"
MAINTAINER="REJEB BEN REJEB <benrejebrejeb@gmail.com>"

cd "$REPO_ROOT"
VERSION=$(python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")

# --- Version fields ---------------------------------------------------------

sed -i "s|^Version:.*|Version:        $VERSION|" "$OBS/$PKGNAME.spec"

# The .dsc carries the version three times: the field, the tarball debtransform
# unpacks, and the (dummy-checksummed) Files entry naming that same tarball.
sed -i -e "s|^Version:.*|Version: $VERSION-1|" \
       -e "s|^Debtransform-Tar:.*|Debtransform-Tar: $PKGNAME-$VERSION.tar.gz|" \
       -e "s|^ 00000000000000000000000000000000 0 .*| 00000000000000000000000000000000 0 $PKGNAME-$VERSION.tar.gz|" \
       "$OBS/$PKGNAME.dsc"

# --- Commit messages since the previous release -----------------------------

# The version currently at the top of the Debian changelog is the last one this
# script (or a human) released, which makes it the natural lower bound.
PREV=$(sed -n "1s|^$PKGNAME (\([^-]*\)-.*|\1|p" "$OBS/debian.changelog")

# Existing tags are bare ("2.1.0"); release.yml creates prefixed ones ("v2.1.1").
# Accept whichever exists so the range works before and after that transition.
RANGE=""
if [ -n "$PREV" ] && [ "$PREV" != "$VERSION" ]; then
    for tag in "$PREV" "v$PREV"; do
        if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
            RANGE="$tag..HEAD"
            break
        fi
    done
fi

# When the previous version was never tagged (or is the version being rebuilt),
# fall back to the commits since the last tag of any kind, then to a plain
# release line. A changelog entry must never be empty — dpkg rejects it.
if [ -z "$RANGE" ]; then
    LAST_TAG=$(git describe --tags --abbrev=0 2>/dev/null || true)
    [ -n "$LAST_TAG" ] && RANGE="$LAST_TAG..HEAD"
fi

COMMITS=""
if [ -n "$RANGE" ]; then
    COMMITS=$(git log --no-merges --format='%s' "$RANGE" 2>/dev/null || true)
fi
[ -n "$COMMITS" ] || COMMITS="Release $VERSION."

# --- Debian changelog -------------------------------------------------------

# Drop a stale entry for this same version so re-runs refresh rather than stack.
# Entries are separated by the "package (version)" header, so the tail starts at
# the first header that is not ours.
KEEP=$(mktemp)
trap 'rm -f "$KEEP"' EXIT
if head -n1 "$OBS/debian.changelog" | grep -q "^$PKGNAME ($VERSION-"; then
    awk -v pkg="$PKGNAME" -v ver="$VERSION" '
        !started && $0 ~ "^" pkg " \\(" && $0 !~ "^" pkg " \\(" ver "-" { started = 1 }
        started { print }
    ' "$OBS/debian.changelog" > "$KEEP"
else
    cat "$OBS/debian.changelog" > "$KEEP"
fi

{
    printf '%s (%s-1) unstable; urgency=medium\n\n' "$PKGNAME" "$VERSION"
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        printf '  * %s\n' "$line"
    done <<< "$COMMITS"
    printf '\n -- %s  %s\n' "$MAINTAINER" "$(date -R)"
    if [ -s "$KEEP" ]; then
        printf '\n'
        cat "$KEEP"
    fi
} > "$OBS/debian.changelog"

# --- RPM changelog ----------------------------------------------------------

# Same treatment for the spec: %changelog entries start with "* <date>", and the
# version is the last field of the header line.
SPEC_KEEP=$(mktemp)
trap 'rm -f "$KEEP" "$SPEC_KEEP"' EXIT
awk -v ver="$VERSION-1" '
    /^%changelog/ { print; body = 1; next }
    !body { print; next }
    /^\* / { skip = ($NF == ver) }
    !skip { print }
' "$OBS/$PKGNAME.spec" > "$SPEC_KEEP"

{
    awk '/^%changelog/ { exit } { print }' "$SPEC_KEEP"
    printf '%%changelog\n'
    printf '* %s %s - %s-1\n' "$(date '+%a %b %d %Y')" "$MAINTAINER" "$VERSION"
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        printf -- '- %s\n' "$line"
    done <<< "$COMMITS"
    # Everything after %changelog in the stripped copy: the older entries. Leading
    # blank lines are dropped and exactly one is re-added, so entries stay
    # separated however the stripping left them.
    OLD_ENTRIES=$(awk 'body { print } /^%changelog/ { body = 1 }' "$SPEC_KEEP" | sed '/./,$!d')
    [ -n "$OLD_ENTRIES" ] && printf '\n%s\n' "$OLD_ENTRIES" || true
} > "$OBS/$PKGNAME.spec"

echo "Synced packaging/obs metadata to $VERSION${RANGE:+ (commits from $RANGE)}"
