#!/usr/bin/env bash
set -euo pipefail
repo="$1"
tag="$2"
version="${tag#v}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
top="$work/rpm"
mkdir -p "$top"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} "$work/out" "$work/src"
git archive "$tag" | tar -xf - -C "$work/src"
tar -C "$work/src" --transform="s,^,$repo-$version/," -czf "$top/SOURCES/$repo-$version.tar.gz" .
if [[ "$repo" == l10n-lint ]]; then
 cp "$work/src/scripts/l10n-lint.spec" "$top/SPECS/"
else
 cat > "$top/SPECS/$repo.spec" <<EOF
Name: $repo
Version: $version
Release: 1%{?dist}
Summary: $repo
License: GPL-3.0-or-later
Source0: %{name}-%{version}.tar.gz
BuildArch: noarch
%description
$repo localization resources.
%prep
%setup -q
%build
%install
EOF
 if [[ "$repo" == l10n-conv ]]; then
  cat >> "$top/SPECS/$repo.spec" <<'EOF'
mkdir -p %{buildroot}%{_datadir}/l10n-conv %{buildroot}%{_bindir}
cp -r src/l10n_conv %{buildroot}%{_datadir}/l10n-conv/
cat > %{buildroot}%{_bindir}/l10n-conv <<'WRAPPER'
#!/bin/sh
export PYTHONPATH="/usr/share/l10n-conv${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m l10n_conv.cli "$@"
WRAPPER
chmod 755 %{buildroot}%{_bindir}/l10n-conv
%files
%{_bindir}/l10n-conv
%{_datadir}/l10n-conv/
EOF
  sed -i '/^%description/i Requires: python3-click, python3-polib, python3-babel, python3-lxml, python3-rich, python3-pyyaml, python3-ruamel-yaml' "$top/SPECS/$repo.spec"
 else
  sed -i 's/License: GPL-3.0-or-later/License: CC-BY-4.0/' "$top/SPECS/$repo.spec"
  cat >> "$top/SPECS/$repo.spec" <<'EOF'
mkdir -p %{buildroot}%{_datadir}/swedish-foss-terminology
cp -r termbank-flat.csv swedish-foss.tbx weblate-glossary.json reviewed %{buildroot}%{_datadir}/swedish-foss-terminology/
%files
%{_datadir}/swedish-foss-terminology/
EOF
  deb="$work/deb"
  mkdir -p "$deb/DEBIAN" "$deb/usr/share/$repo"
  cp -r "$work/src/"{termbank-flat.csv,swedish-foss.tbx,weblate-glossary.json,reviewed} "$deb/usr/share/$repo/"
  cat > "$deb/DEBIAN/control" <<EOF
Package: $repo
Version: 20261229-1
Architecture: all
Maintainer: Daniel Nylander <daniel@danielnylander.se>
Section: text
Priority: optional
Description: Swedish free software terminology
 English and Swedish terminology in CSV, TBX and JSON formats.
EOF
  dpkg-deb --build --root-owner-group "$deb" "$work/out/${repo}_20261229-1_all.deb"
 fi
fi
rpmbuild --nodeps -bb --define "_topdir $top" "$top/SPECS/$repo.spec"
find "$top/RPMS" -name '*.rpm' -exec cp {} "$work/out/" \;
mkdir -p packages-out
cp "$work/out/"* packages-out/
