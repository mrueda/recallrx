from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

from recallrx.build import build_dataset
from recallrx.report import render_build_summary
from recallrx.validate import validate_dataset


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="recallrx")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_parser = subparsers.add_parser("build", help="Build static recall data")
    build_parser.add_argument("--output", type=Path, default=Path("data"))
    build_parser.add_argument("--config", type=Path, default=Path("recallrx.config.json"))
    build_parser.add_argument("--source", action="append", dest="sources")
    build_parser.add_argument(
        "--mode",
        choices=("incremental", "full"),
        default="incremental",
        help="Collect recent entries and merge them, or replace with a full historical backfill",
    )

    validate_parser = subparsers.add_parser("validate", help="Validate generated data")
    validate_parser.add_argument("root", type=Path)

    dist_parser = subparsers.add_parser("dist", help="Build deployable static directory")
    dist_parser.add_argument("--site", type=Path, default=Path("site"))
    dist_parser.add_argument("--data", type=Path, default=Path("data"))
    dist_parser.add_argument("--output", type=Path, default=Path("dist"))

    summary_parser = subparsers.add_parser("summary", help="Render a Markdown collection summary")
    summary_parser.add_argument("root", type=Path)

    args = parser.parse_args(argv)
    if args.command == "build":
        metadata = build_dataset(args.output, sources=args.sources, config_path=args.config, mode=args.mode)
        print(f"Built {metadata['record_count']} records into {args.output}")
    elif args.command == "validate":
        errors = validate_dataset(args.root)
        if errors:
            for error in errors:
                print(error, file=sys.stderr)
            raise SystemExit(1)
        print(f"Validated {args.root}")
    elif args.command == "dist":
        build_dist(args.site, args.data, args.output)
        print(f"Built {args.output}")
    elif args.command == "summary":
        print(render_build_summary(args.root))


def build_dist(site: Path, data: Path, output: Path) -> None:
    if output.exists():
        shutil.rmtree(output)
    shutil.copytree(site, output)
    shutil.copytree(data, output / "data")

    # Keep the HTML and its assets in sync across cached Pages releases.
    index = output / "index.html"
    html = index.read_text(encoding="utf-8")
    for asset in ("styles.css", "vendor/minisearch.js", "freshness.js", "app.js"):
        version = hashlib.sha256((output / asset).read_bytes()).hexdigest()[:12]
        html = html.replace(f'"{asset}"', f'"{asset}?v={version}"')
    index.write_text(html, encoding="utf-8")
