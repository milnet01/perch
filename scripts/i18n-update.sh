#!/usr/bin/env bash
# Re-extract translatable strings into translations/perch_<locale>.ts.
#
# Run after adding or changing any user-visible string. The generated
# files are XML; commit them alongside the source change per the no-doc-
# debt rule — translators merge their own ``translation`` elements later.
#
# Compile to .qm with ``pyside6-lrelease``; no package does so yet. See
# ``docs/08-ui.md`` §Localization.

set -eu

cd "$(dirname "$0")/.."

# Every catalogue, so a locale added under translations/ is kept current
# rather than silently left behind.
shopt -s nullglob
catalogues=(translations/perch_*.ts)
[[ ${#catalogues[@]} -gt 0 ]] || catalogues=(translations/perch_en.ts)

pyside6-lupdate -extensions py src/perch \
    -ts "${catalogues[@]}" \
    -source-language en_US \
    "$@"

echo "done — run 'pyside6-lrelease translations/*.ts' to produce .qm files"
