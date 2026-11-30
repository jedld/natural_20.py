# Local SRD reference (not in version control)

Rule-accuracy work (issue #6 reports, SRD spell/weapon tables, monster
stat blocks) should be checked against the **text of the SRDs themselves**,
not memory or wiki paraphrases. Keep local copies under `reference/srd/`,
which is **git-ignored** — these are official Wizards/D&D Beyond downloads,
so they are never redistributed from this repository.

## Files expected in `reference/srd/`

| File | Edition / source | Used as |
|---|---|---|
| `srd5.1.pdf` / `srd5.1.txt` | SRD 5.1 (Nov 2016, OGL) | the 2014 rules baseline (`5e-2014` ruleset, `templates/`) |
| `srd5.2.1.pdf` / `srd5.2.1.txt` | SRD 5.2.1 (Jan 2023, CC-BY 4.0) | the 2024 rules baseline (`5e-2024` ruleset overlays) |

## (Re)download

```bash
mkdir -p reference/srd && cd reference/srd
# SRD 5.1 (2014 rules)
curl -fL -o srd5.1.pdf "https://media.wizards.com/2016/downloads/DND/SRD-OGL_V5.1.pdf"
# SRD 5.2.1 (2024 rules)
curl -fL -o srd5.2.1.pdf "https://media.dndbeyond.com/compendium-images/srd/5.2/SRD_CC_v5.2.1.pdf"
# Plain-text extraction for grepping (needs poppler-utils)
pdftotext -layout srd5.1.pdf srd5.1.txt
pdftotext -layout srd5.2.1.pdf srd5.2.1.txt
```

## How agents should use it

- Grep the `.txt` files with page context, e.g.:
  `grep -n -i -A6 "versatile" reference/srd/srd5.2.1.txt`
  `grep -n -B2 -A12 "^Dagger" reference/srd/srd5.1.txt`
- Page numbers in the SRD PDFs are stable; cite them as `SRD 5.1 p. N` /
  `SRD 5.2.1 p. N` in commit messages, docs and issue replies.
- This repository's SRD baseline: when the 2014 **printed** books and SRD
  5.1 disagree (e.g. the Owlbear's hit-dice formula), follow the SRD text —
  see `docs/RULESETS.md` → Large-creature sheet corrections.
