# Source reference checks

The checker reads a JSON dictionary keyed by Lokalise key names. Values contain
source text or an object with `source` and raw Swedish `sv` values. Include
target keys in the same dictionary. Request raw Swedish with Lokalise
`disable_references=1`.

```bash
python3 scripts/l10n-reference-check/reference_check.py --project ha --check input.json
python3 scripts/l10n-reference-check/reference_check.py --project ma input.json
python3 -m unittest discover -s scripts/l10n-reference-check
```

Without `--check`, the report describes how to handle references before
translation. A whole reference can link to its target. Embedded references must
be preserved in the translated text. With `--check`, Swedish values are checked
as well. Missing targets and cycles produce an error exit status.

Use `--plan-links` to propose raw Swedish key references when the source consists
of one reference and the Swedish text differs. The plan includes the key,
previous value and proposed `translation`. The target and its references must
already be valid. Embedded references need language review.

```bash
python3 scripts/l10n-reference-check/reference_check.py --project ha --plan-links input.json > link-plan.json
```

Check the raw value again in Lokalise before an API write and read back both
raw and resolved values afterward. Another run may propose the next link in
a chain after its target is corrected.

For a confirmed incorrect source reference, use
`--reference-overrides overrides.json`. Each entry records the exact original
source and reviewed target key. The check stops if the source changes or the
target is missing. This does not change the source in Lokalise. Verify each
mapping manually because the intended target can vary by context.
