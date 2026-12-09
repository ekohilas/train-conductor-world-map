"""Tools for processing the map of Train Conductor World."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="train-conductor-world-map", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    extract_parser = commands.add_parser(
        "extract",
        help="extract the world map from the game",
        description=(
            "Read the world map out of an Android build of the game and write it to a "
            "directory: terrain.csv, clouds.csv, locations.csv, world.json and terrain.png."
        ),
    )
    extract_parser.add_argument(
        "game", type=Path, help="an .apk, .apkm or .xapk file, or a directory holding assets/bin/Data"
    )
    extract_parser.add_argument("-o", "--output", type=Path, default=Path("extracted"))
    extract_parser.add_argument("--no-png", action="store_true", help="skip the terrain.png preview")

    grid_parser = commands.add_parser(
        "grid",
        help="build map.csv from an extracted map",
        description=(
            "Build the tile grid of map.csv from an extracted map. By default the grid "
            "covers the same area as the existing map.csv, located using the X and Y "
            "of its locations in tiles.csv."
        ),
    )
    grid_parser.add_argument("--extracted", type=Path, default=Path("extracted"))
    grid_parser.add_argument("--tiles", type=Path, default=Path("tiles.csv"))
    grid_parser.add_argument(
        "--like", type=Path, default=Path("map.csv"),
        help="the existing grid, used for its area and its choice of grass tiles",
    )
    grid_parser.add_argument(
        "--fit-clouds", action="store_true",
        help="cover every cloud-free cell instead of the area of the existing grid",
    )
    grid_parser.add_argument(
        "--unmapped-tile", type=int,
        help="tile id for terrain with no tile in tiles.csv (default: refuse to build)",
    )
    grid_parser.add_argument("-o", "--output", type=Path, help="where to write the grid (default: --like)")
    grid_parser.add_argument("--tmx", type=Path, help="also write the grid into this Tiled map")
    grid_parser.add_argument(
        "--update-tiles", action="store_true",
        help="set the X and Y of the Location tiles in --tiles to their place in the grid",
    )
    grid_parser.add_argument(
        "--dry-run", action="store_true", help="report the differences from --like without writing"
    )

    args = parser.parse_args(argv)
    if args.command == "extract":
        run_extract(args)
    else:
        run_grid(args)


def run_extract(args: argparse.Namespace) -> None:
    from .extract import extract, write_extraction

    extraction = extract(args.game)
    world = extraction.world
    print(
        f"Map {world.name!r}: {world.num_cols}x{world.num_rows} cells, columns "
        f"{world.starting_col}..{world.end_col}, rows {world.starting_row}..{world.end_row}, "
        f"continent {extraction.world_continent.name}"
    )
    print(f"{len(extraction.locations)} locations")
    for path in write_extraction(extraction, args.output, png=not args.no_png):
        print(f"wrote {path}")


def run_grid(args: argparse.Namespace) -> None:
    from .grid import (
        bounds_fit_clouds,
        bounds_from_tiles,
        build_grid,
        read_csv_grid,
        read_extracted,
        read_tiles,
        write_csv,
        write_tile_positions,
        write_tmx,
    )

    extracted = read_extracted(args.extracted)
    tiles = read_tiles(args.tiles)
    like = read_csv_grid(args.like) if args.like.exists() else None
    if args.fit_clouds:
        bounds = bounds_fit_clouds(extracted)
    elif like:
        bounds = bounds_from_tiles(extracted, tiles, like)
    else:
        sys.exit(f"{args.like} does not exist: give an existing grid with --like, or use --fit-clouds")

    result = build_grid(extracted, tiles, bounds, like=like, unmapped_tile=args.unmapped_tile)
    print(
        f"Grid {bounds.width}x{bounds.height}, top-left cell at game coordinate "
        f"({bounds.left}, {bounds.top}); placed {len(result.placed)} locations"
    )
    if result.missing_tiles:
        print("Locations with no tile in tiles.csv: " + ", ".join(result.missing_tiles))
    unmapped = ", ".join(f"{name} x{count}" for name, count in result.unmapped_terrain.most_common())
    if unmapped:
        drawn_as = "Cloud" if args.unmapped_tile is None else f"tile {args.unmapped_tile}"
        print(f"Terrain with no tile in tiles.csv, drawn as {drawn_as}: {unmapped}")

    if like:
        if (len(like), len(like[0])) != (bounds.height, bounds.width):
            print(f"Size differs from {args.like}: {len(like[0])}x{len(like)}")
        else:
            changed = [
                (x, y, old, new)
                for y, (old_row, new_row) in enumerate(zip(like, result.grid))
                for x, (old, new) in enumerate(zip(old_row, new_row))
                if old != new
            ]
            print(f"{len(changed)} of {bounds.width * bounds.height} cells differ from {args.like}")
            if changed:
                from collections import Counter

                for (old, new), count in Counter((o, n) for _, _, o, n in changed).most_common(10):
                    print(f"  {count:5} x tile {old} -> {new}")

    if args.dry_run:
        return
    if unmapped and args.unmapped_tile is None:
        sys.exit("Not written: add tiles for that terrain to tiles.csv, or pass --unmapped-tile.")
    output = args.output or args.like
    write_csv(result.grid, output)
    print(f"wrote {output}")
    if args.tmx:
        write_tmx(result.grid, args.tmx)
        print(f"wrote {args.tmx}")
    if args.update_tiles:
        write_tile_positions(result.grid, args.tiles)
        print(f"wrote {args.tiles}; run ./tiles_csv_to_json.py {args.tiles} to update tiles.json")
