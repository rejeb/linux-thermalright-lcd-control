#!/bin/bash
# Upload the single source artifact + packaging metadata to OBS.
# OBS then builds every distro package as a pure repack.
#
# There is deliberately no _service file: packaging/sync-version.sh derives the
# version in the spec, the .dsc and the Debian changelog from pyproject.toml, so
# they can never drift from the tarball actually being uploaded. It is run here
# rather than assumed, because the metadata is also uploaded by hand through the
# OBS web UI and both routes must send the same bytes.
#
# Requires: osc, and ~/.config/osc/oscrc (or OBS_USERNAME/OBS_PASSWORD).
# Usage: packaging/obs/publish.sh home:<user>:thermalright-lcd-control
set -euo pipefail

PROJECT="${1:?usage: publish.sh <obs-project>}"
PKGNAME="thermalright-lcd-control"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

command -v osc >/dev/null || { echo "ERROR: osc not found"; exit 1; }

# Bring packaging/obs/ up to the pyproject version before anything is copied, so
# this route and a manual web-UI upload send byte-identical metadata.
"$REPO_ROOT/packaging/sync-version.sh"

VERSION=$(python3 -c "import tomllib; print(tomllib.load(open('$REPO_ROOT/pyproject.toml','rb'))['project']['version'])")
TARBALL="$REPO_ROOT/releases/$PKGNAME-$VERSION.tar.gz"
[ -f "$TARBALL" ] || { echo "ERROR: $TARBALL not found — run packaging/build-tarball.sh"; exit 1; }

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cd "$WORK"
osc checkout "$PROJECT" "$PKGNAME" 2>/dev/null || osc mkpac "$PROJECT" "$PKGNAME"
cd "$PROJECT/$PKGNAME"

# Replace the previous revision's sources wholesale.
osc rm --force ./* 2>/dev/null || true
rm -f ./*

cp "$TARBALL" .
cp "$REPO_ROOT/packaging/obs/$PKGNAME.spec" .
# The .dsc is the BUILD RECIPE for Debian/Ubuntu targets. Without it OBS has no
# valid recipe and falls back to treating debian.control as one, which fails
# with "cannot open file debian/changelog". OBS's debtransform uses the .dsc
# plus Debtransform-Tar to assemble the Debian source package from the
# flattened debian.* files below.
cp "$REPO_ROOT/packaging/obs/$PKGNAME.dsc" .
cp "$REPO_ROOT/packaging/obs/_constraints" .

# The Debian packaging is already stored flattened as debian.<file>, which is
# exactly the layout OBS expects, so these copy across verbatim. sync-version.sh
# has already set the version in the spec, the dsc and the changelog's top entry
# — nothing is rewritten here, which is what keeps the changelog's history.
cp "$REPO_ROOT"/packaging/obs/debian.* .

# The deb version comes from this line alone; a mismatch here silently ships the
# previous version's packages against the new tarball.
head -n1 debian.changelog | grep -q "^$PKGNAME ($VERSION-" \
    || { echo "ERROR: debian.changelog top entry is not $VERSION — run packaging/sync-version.sh"; exit 1; }

osc addremove
osc commit -m "Release $VERSION"
echo "Published $PKGNAME $VERSION to $PROJECT"
