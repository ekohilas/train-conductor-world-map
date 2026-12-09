"""Build the repository's tile grid (``map.csv``) from an extracted world map."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .world_data import TerrainType

# Environment tiles in tiles.csv, keyed by (Name, Type), and the terrain they draw.
ENVIRONMENT_TILES = {
    ("Water", "Sparse"): TerrainType.WATER,
    ("Water", "Dense"): TerrainType.DEEP_WATER,
    ("Grass", "Sparse"): TerrainType.PLAIN,
    ("Grass", "Dense"): TerrainType.HIGH_PLAIN,
    ("Forest", "Sparse"): TerrainType.FOREST,
    ("Forest", "Dense"): TerrainType.DEEP_FOREST,
    ("Mountain", "Sparse"): TerrainType.MOUNTAIN,
    ("Mountain", "Dense"): TerrainType.HIGH_MOUNTAIN,
}
CLOUD_TILE = ("Cloud", "")

# Location tiles are named after the in-game names, which differ from the
# names of the game's location assets for a few locations.
LOCATION_ALIASES = {
    "BasteiBridge": "Bastei",
    "Koln": "Cologne",
    "MillauBridge": "Millau",
    "VerdonGorge": "Verdon",
}
# Extracted location kinds, and the tiles.csv Type that draws them.
LOCATION_KIND_TYPES = {"cities": "City", "factories": "Port"}


@dataclass
class ExtractedMap:
    columns: int
    rows: int
    starting_col: int
    starting_row: int
    continent: str
    terrain: list[list[int]]
    clouds: list[list[int]]
    locations: list[dict]

    @property
    def end_row(self) -> int:
        return self.starting_row + self.rows - 1

    def cell(self, c: int, r: int) -> tuple[TerrainType, bool] | None:
        x, y = c - self.starting_col, self.end_row - r
        if 0 <= x < self.columns and 0 <= y < self.rows:
            return TerrainType(self.terrain[y][x]), bool(self.clouds[y][x])
        return None

    def grid_locations(self) -> list[dict]:
        """Locations on this map's continent."""
        return [loc for loc in self.locations if loc["Continent"] == self.continent]


def read_csv_grid(path: Path) -> list[list[int]]:
    with open(path, newline="") as f:
        return [list(map(int, row)) for row in csv.reader(f)]


def read_extracted(directory: Path) -> ExtractedMap:
    directory = Path(directory)
    world = json.loads((directory / "world.json").read_text())
    with open(directory / "locations.csv", newline="") as f:
        locations = list(csv.DictReader(f))
    for location in locations:
        location["C"], location["R"] = int(location["C"]), int(location["R"])
    return ExtractedMap(
        columns=world["columns"],
        rows=world["rows"],
        starting_col=world["starting_col"],
        starting_row=world["starting_row"],
        continent=world["continent"],
        terrain=read_csv_grid(directory / "terrain.csv"),
        clouds=read_csv_grid(directory / "clouds.csv"),
        locations=locations,
    )


def read_tiles(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        next(reader)  # data types
        return list(reader)


@dataclass
class Bounds:
    """A window of the world map: the game coordinate of its top-left cell, and its size."""

    left: int
    top: int
    width: int
    height: int

    def to_game(self, x: int, y: int) -> tuple[int, int]:
        return self.left + x, self.top - y

    def to_grid(self, c: int, r: int) -> tuple[int, int] | None:
        x, y = c - self.left, self.top - r
        if 0 <= x < self.width and 0 <= y < self.height:
            return x, y
        return None


def location_tile_names(location: dict) -> str:
    """The tiles.csv Name for an extracted location."""
    name = location["Asset"].split("_", 1)[-1]
    return LOCATION_ALIASES.get(name, name)


def bounds_from_tiles(extracted: ExtractedMap, tiles: list[dict], like: list[list[int]]) -> Bounds:
    """Find where the existing map sits in the world, using the locations' X and Y in tiles.csv."""
    by_name = {location_tile_names(loc): loc for loc in extracted.grid_locations()}
    offsets = Counter()
    for tile in tiles:
        if tile["Group"] == "Location" and tile["Name"] in by_name and tile["X"] and tile["Y"]:
            location = by_name[tile["Name"]]
            offsets[(location["C"] - int(tile["X"]), location["R"] + int(tile["Y"]))] += 1
    if not offsets:
        raise ValueError("no locations in tiles.csv match the extracted locations")
    if len(offsets) > 1:
        raise ValueError(f"the locations in tiles.csv disagree on where the map is: {dict(offsets)}")
    (left, top), _ = offsets.most_common(1)[0]
    return Bounds(left, top, len(like[0]), len(like))


def bounds_fit_clouds(extracted: ExtractedMap, margin: int = 1) -> Bounds:
    """The smallest window holding every cloud-free cell, plus a margin of cloud."""
    cells = [
        (x, y)
        for y, row in enumerate(extracted.clouds)
        for x, cloud in enumerate(row)
        if not cloud
    ]
    if not cells:
        raise ValueError("the extracted map has no cloud-free cells")
    min_x = min(x for x, _ in cells) - margin
    max_x = max(x for x, _ in cells) + margin
    min_y = min(y for _, y in cells) - margin
    max_y = max(y for _, y in cells) + margin
    return Bounds(
        extracted.starting_col + min_x,
        extracted.end_row - min_y,
        max_x - min_x + 1,
        max_y - min_y + 1,
    )


@dataclass
class GridResult:
    grid: list[list[int]]
    bounds: Bounds
    placed: list[str] = field(default_factory=list)
    missing_tiles: list[str] = field(default_factory=list)
    unmapped_terrain: Counter = field(default_factory=Counter)


def _variant(x: int, y: int, count: int) -> int:
    """A fixed, scattered choice between a tile's visual variants."""
    return ((x * 73856093) ^ (y * 19349663)) % count


def build_grid(
    extracted: ExtractedMap,
    tiles: list[dict],
    bounds: Bounds,
    like: list[list[int]] | None = None,
    unmapped_tile: int | None = None,
) -> GridResult:
    """Build a grid of tiles.csv ids for the window ``bounds`` of the extracted map.

    Cells under cloud become the Cloud tile. Terrain with several tiles (the
    two Sparse and two Dense grass tiles) keeps the tile in ``like`` where it
    already draws the same terrain, and otherwise gets a fixed scattered choice.
    """
    variants: dict[TerrainType, list[int]] = {}
    cloud_tile = None
    for tile in tiles:
        if tile["Group"] != "Environment":
            continue
        key = (tile["Name"], tile["Type"])
        if key == CLOUD_TILE:
            cloud_tile = int(tile["Id"])
        elif key in ENVIRONMENT_TILES:
            variants.setdefault(ENVIRONMENT_TILES[key], []).append(int(tile["Id"]))
    if cloud_tile is None:
        raise ValueError("tiles.csv has no Cloud tile")

    result = GridResult(grid=[], bounds=bounds)
    for y in range(bounds.height):
        row = []
        for x in range(bounds.width):
            cell = extracted.cell(*bounds.to_game(x, y))
            if cell is None or cell[1]:
                row.append(cloud_tile)
                continue
            terrain = cell[0]
            options = variants.get(terrain)
            if not options:
                result.unmapped_terrain[terrain.name] += 1
                row.append(cloud_tile if unmapped_tile is None else unmapped_tile)
                continue
            previous = like[y][x] if like and y < len(like) and x < len(like[y]) else None
            row.append(previous if previous in options else options[_variant(x, y, len(options))])
        result.grid.append(row)

    location_tiles = {
        (tile["Name"], tile["Type"]): int(tile["Id"])
        for tile in tiles
        if tile["Group"] == "Location"
    }
    for location in extracted.grid_locations():
        position = bounds.to_grid(location["C"], location["R"])
        if position is None or location["Cloud"] == "1":
            continue
        name = location_tile_names(location)
        tile_type = LOCATION_KIND_TYPES.get(location["Kind"])
        if tile_type is None:
            continue
        tile_id = location_tiles.get((name, tile_type))
        if tile_id is None:
            result.missing_tiles.append(f"{name} ({tile_type})")
            continue
        x, y = position
        result.grid[y][x] = tile_id
        result.placed.append(name)
    return result


def write_tile_positions(grid: list[list[int]], tiles_path: Path) -> None:
    """Set the X and Y of each Location tile in tiles.csv to its place in ``grid``.

    tiles.csv is exported from Google Sheets, so it keeps that format: CRLF
    line endings and no final line ending.
    """
    positions = {
        tile: (x, y) for y, row in enumerate(grid) for x, tile in enumerate(row)
    }
    with open(tiles_path, newline="") as f:
        rows = list(csv.reader(f))
    header = rows[0]
    columns = {name: header.index(name) for name in ("Group", "Id", "X", "Y")}
    for row in rows[2:]:
        if row[columns["Group"]] != "Location":
            continue
        x, y = positions.get(int(row[columns["Id"]]), ("", ""))
        row[columns["X"]], row[columns["Y"]] = str(x), str(y)
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    with open(tiles_path, "w", newline="") as f:
        f.write(out.getvalue().removesuffix("\r\n"))


def write_csv(grid: list[list[int]], path: Path) -> None:
    with open(path, "w", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(grid)


def write_tmx(grid: list[list[int]], path: Path) -> None:
    """Replace the map layer of a Tiled map with ``grid`` (Tiled ids are tile ids + 1)."""
    text = Path(path).read_text()
    height, width = len(grid), len(grid[0])
    data = ",\n".join(",".join(str(tile + 1) for tile in row) for row in grid)
    text, count = re.subn(
        r'(<data encoding="csv">\n).*?(\n</data>)',
        lambda m: m.group(1) + data + m.group(2),
        text,
        count=1,
        flags=re.S,
    )
    if count != 1:
        raise ValueError(f"no CSV layer found in {path}")
    for tag in ("map", "layer"):
        text = re.sub(
            rf'(<{tag}\b[^>]*?) width="\d+" height="\d+"',
            rf'\1 width="{width}" height="{height}"',
            text,
            count=1,
        )
    Path(path).write_text(text)
