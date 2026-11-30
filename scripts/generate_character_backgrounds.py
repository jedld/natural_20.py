#!/usr/bin/env python3
"""Generate character-sheet / character-builder background images.

The character sheet header and the builder panels use wide, moody backdrops:

- ``webapp/static/assets/class_backgrounds/<class>.webp``
- ``webapp/static/assets/race_backgrounds/<race>.webp``
- ``webapp/static/assets/class_race_backgrounds/<class>_<race>.webp``

(both a PNG master and a WebP for delivery; the sheet resolves them server-side
through ``webapp.blueprints.helpers.asset_utils.sheet_background_url``).

Prompts come from ``natural20.image_gen.prompts`` (race/class/class+race
helpers) so new races and classes just need their names here.

Examples::

    # bundled race backdrops for newly imported races
    python scripts/generate_character_backgrounds.py --race air_genasi custom_lineage

    # a class+race combo backdrop
    python scripts/generate_character_backgrounds.py --combo ranger:air_genasi

    # dry run (print prompts only)
    python scripts/generate_character_backgrounds.py --race goliath --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parents[1]
_N20_WEBAPP_STATIC = _REPO_ROOT / "n20-webapp" / "webapp" / "static"
_LEGACY_WEBAPP_STATIC = _REPO_ROOT / "webapp" / "static"
_WEBAPP_STATIC = (
    _N20_WEBAPP_STATIC if _N20_WEBAPP_STATIC.is_dir() else _LEGACY_WEBAPP_STATIC
)

BACKGROUND_SIZE = (1024, 576)  # wide 16:9-ish header backdrops


def _static_root() -> Path:
    return _WEBAPP_STATIC


def _target_paths(category: str, slug: str) -> tuple[Path, Path]:
    out_dir = _static_root() / "assets" / category
    return out_dir / f"{slug}.png", out_dir / f"{slug}.webp"


def _slug(value: str) -> str:
    import re

    return re.sub(r"[^a-z0-9_]", "", value.replace(" ", "_").lower())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("Examples::")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--class", dest="classes", nargs="*", default=[],
                        help="class names (e.g. ranger bard)")
    parser.add_argument("--race", dest="races", nargs="*", default=[],
                        help="race names (e.g. air_genasi custom_lineage)")
    parser.add_argument("--combo", dest="combos", nargs="*", default=[],
                        help="class:race combos (e.g. ranger:air_genasi)")
    parser.add_argument("--theme", default="",
                        help="optional short campaign mood string")
    parser.add_argument("--model", default=None,
                        help="image-gen model preset (e.g. flux-dev)")
    parser.add_argument("--quality", default="medium",
                        choices=["auto", "high", "medium", "low"])
    parser.add_argument("--force", action="store_true",
                        help="regenerate even when the files already exist")
    parser.add_argument("--dry-run", action="store_true",
                        help="print prompts without generating")
    args = parser.parse_args(argv)

    from natural20.image_gen.prompts import (
        class_background_prompt,
        class_race_background_prompt,
        race_background_prompt,
    )

    jobs: list[tuple[str, str, str]] = []  # (category, slug, prompt)
    for name in args.classes:
        slug = _slug(name)
        jobs.append(("class_backgrounds", slug,
                     class_background_prompt(character_class=name, theme=args.theme)))
    for name in args.races:
        slug = _slug(name)
        jobs.append(("race_backgrounds", slug,
                     race_background_prompt(race=name, theme=args.theme)))
    for combo in args.combos:
        klass, _, race = combo.partition(":")
        if not race:
            print(f"SKIP combo {combo!r} (expected class:race)", file=sys.stderr)
            continue
        jobs.append(("class_race_backgrounds", f"{_slug(klass)}_{_slug(race)}",
                     class_race_background_prompt(
                         character_class=klass, race=race, theme=args.theme)))

    if not jobs:
        parser.error("nothing to do: pass --class / --race / --combo")

    todo = []
    for category, slug, prompt in jobs:
        png, webp = _target_paths(category, slug)
        if not args.force and webp.is_file():
            print(f"[SKIP] {category}/{slug} — exists", flush=True)
            continue
        todo.append((category, slug, prompt, png, webp))

    if args.dry_run:
        for category, slug, prompt, _png, _webp in todo:
            print(f"[DRY] {category}/{slug} — {prompt}", flush=True)
        return 0
    if not todo:
        print("Done. written=0")
        return 0

    from natural20.image_gen.mcp_client import ImageGenMcpClient

    written = errors = 0
    with ImageGenMcpClient() as client:
        for category, slug, prompt, png, webp in todo:
            try:
                print(f"[GEN ] {category}/{slug} …", flush=True)
                generated = client.generate_image(
                    prompt,
                    size=f"{BACKGROUND_SIZE[0]}x{BACKGROUND_SIZE[1]}",
                    quality=args.quality,
                    model=args.model,
                )
                image = generated.image.convert("RGB")
                if image.size != BACKGROUND_SIZE:
                    image = image.resize(BACKGROUND_SIZE, Image.Resampling.LANCZOS)
                png.parent.mkdir(parents=True, exist_ok=True)
                image.save(png, optimize=True)
                image.save(webp, quality=82, method=6)
                written += 1
                print(f"[WRITE] {category}/{slug} — {png}", flush=True)
            except Exception as exc:  # noqa: BLE001 - keep going on single failures
                errors += 1
                print(f"[ERROR] {category}/{slug} — {exc}", flush=True)

    print(f"Done. written={written} errors={errors}")
    return 1 if errors and not written else 0


if __name__ == "__main__":
    raise SystemExit(main())
