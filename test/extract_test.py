#!/usr/bin/env python3
import csv
import shutil
import struct
from pathlib import Path

import pytest

from train_conductor_world_map.grid import (
    bounds_fit_clouds,
    bounds_from_tiles,
    build_grid,
    location_tile_names,
    read_csv_grid,
    read_extracted,
    read_tiles,
    write_tile_positions,
    write_tmx,
)
from train_conductor_world_map.world_data import (
    Continent,
    TerrainType,
    parse_location_data,
    parse_map_city_data,
    parse_world_map_data,
)


def _string(value: str) -> bytes:
    data = value.encode()
    return struct.pack("<i", len(data)) + data + b"\0" * (-len(data) % 4)


def _pptr(file_id: int, path_id: int) -> bytes:
    return struct.pack("<iq", file_id, path_id)


def _header(name: str) -> bytes:
    return _pptr(0, 0) + struct.pack("<i", 1) + _pptr(1, 2511) + _string(name)


def _world_map_bytes(cols, rows, start_col, start_row, terrain, cloud_cells):
    stride = (cols + 31) // 32 * 4
    bits = bytearray(stride * rows)
    for x, y in cloud_cells:
        bits[y * stride + x // 8] |= 1 << (x % 8)
    colours = b"".join(struct.pack("<4f", t / 20, 0.5, 0.25, 0) for t in TerrainType)
    return (
        _header("WorldMapData Test")
        + struct.pack("<4i", cols, rows, start_col, start_row)
        + _string("0" * 32) + struct.pack("<q", 0)
        + struct.pack("<i", 1)
        + struct.pack("<i", 0) + _string("f" * 32) + struct.pack("<q", 2800000)
        + struct.pack("<i", len(bits)) + bytes(bits)
        + struct.pack("<i", len(terrain)) + bytes(terrain) + b"\0" * (-len(terrain) % 4)
        + b"\x2a" * 52  # fields the parser skips
        + struct.pack("<i", len(TerrainType)) + colours
    )


@pytest.fixture
def small_world():
    # 3 columns x 2 rows, stored south row first.
    terrain = [
        TerrainType.WATER, TerrainType.PLAIN, TerrainType.FOREST,  # r = -5
        TerrainType.MOUNTAIN, TerrainType.DESERT, TerrainType.DEEP_WATER,  # r = -4
    ]
    return parse_world_map_data(_world_map_bytes(3, 2, 10, -5, terrain, [(2, 1)]))


def test_parse_world_map_data(small_world):
    assert small_world.name == "WorldMapData Test"
    assert (small_world.num_cols, small_world.num_rows) == (3, 2)
    assert (small_world.end_col, small_world.end_row) == (12, -4)
    assert small_world.terrain_at(10, -5) == TerrainType.WATER
    assert small_world.terrain_at(11, -4) == TerrainType.DESERT
    assert small_world.cloud_at(12, -4)
    assert not small_world.cloud_at(12, -5)
    assert len(small_world.terrain_colours) == len(TerrainType)
    assert small_world.terrain_colours[TerrainType.DESERT][0] == pytest.approx(0.5)


def test_world_map_rows_are_north_up(small_world):
    assert small_world.terrain_rows() == [[7, 10, 6], [5, 1, 3]]
    assert small_world.cloud_rows() == [[0, 0, 1], [0, 0, 0]]
    assert small_world.to_grid_xy(12, -4) == (2, 0)
    assert small_world.to_game_cr(2, 0) == (12, -4)


def test_parse_world_map_data_rejects_bad_grid():
    data = _world_map_bytes(3, 2, 0, 0, [1] * 6, [])
    with pytest.raises(ValueError):
        parse_world_map_data(data.replace(struct.pack("<i", 6) + bytes([1] * 6), struct.pack("<i", 5) + bytes([1] * 5)))


def test_parse_map_city_data():
    data = (
        _header("MapCities_EU")
        + struct.pack("<i", Continent.Europe)
        + struct.pack("<i", 2) + _string("London") + _pptr(3, 1) + _string("Paris") + _pptr(4, 1)
        + struct.pack("<i", 1) + _string("Dijon") + _pptr(5, 1)
        + struct.pack("<i", 0)
        + struct.pack("<i", 0)
    )
    city_data = parse_map_city_data(data)
    assert city_data.continent == Continent.Europe
    assert [(e.kind, e.name, e.file_id) for e in city_data.entries] == [
        ("cities", "London", 3),
        ("cities", "Paris", 4),
        ("factories", "Dijon", 5),
    ]


def test_parse_location_data():
    data = (
        _header("CityLocation_London")
        + struct.pack("<3i", Continent.Europe, 17, 41)
        + _string("_london_") + _string("_abv_london_")
        + _string("3d_abv_london_") + _pptr(2, 1)
        + _string("3d_london_") + _pptr(2, 1)
        + struct.pack("<12f", 0.616, 0.416, 0.808, 1, 0.5, 0.5, 0.5, 1, 0, 0, 0, 1)
    )
    location = parse_location_data(data)
    assert (location.asset_name, location.continent, location.c, location.r) == (
        "CityLocation_London", Continent.Europe, 17, 41,
    )
    assert location.name_key == "_london_"
    assert location.primary_colour[2] == pytest.approx(0.808)


@pytest.fixture
def project_root():
    return Path(__file__).parent.parent


@pytest.fixture
def extracted(project_root):
    return read_extracted(project_root / "extracted")


@pytest.fixture
def tiles(project_root):
    return read_tiles(project_root / "tiles.csv")


@pytest.fixture
def csv_map(project_root):
    return read_csv_grid(project_root / "map.csv")


def test_extracted_grids_match_world(extracted):
    for grid in (extracted.terrain, extracted.clouds):
        assert len(grid) == extracted.rows
        assert all(len(row) == extracted.columns for row in grid)
    assert {cell for row in extracted.terrain for cell in row} <= {t.value for t in TerrainType}
    assert {cell for row in extracted.clouds for cell in row} <= {0, 1}


def test_extracted_locations_on_grid_are_on_land(extracted):
    water = {TerrainType.WATER.name, TerrainType.DEEP_WATER.name}
    for location in extracted.grid_locations():
        if location["Terrain"]:
            assert location["Terrain"] not in water, location["Asset"]


def test_map_locations_match_game(extracted, tiles, csv_map):
    # bounds_from_tiles raises if any location's X and Y disagree with the game.
    bounds = bounds_from_tiles(extracted, tiles, csv_map)
    result = build_grid(extracted, tiles, bounds, like=csv_map)
    expected = {
        (x, y): tile for y, row in enumerate(csv_map) for x, tile in enumerate(row) if 11 <= tile <= 39
    }
    actual = {
        (x, y): tile for y, row in enumerate(result.grid) for x, tile in enumerate(row) if 11 <= tile <= 39
    }
    assert actual == expected


def test_connection_colours_match_game(extracted, tiles):
    by_name = {location_tile_names(loc): loc for loc in extracted.grid_locations()}
    for tile in tiles:
        if tile["Connection Color"]:
            game = by_name[tile["Name"]]["Primary Colour"]
            expected = tile["Connection Color"]
            for i in (1, 3, 5):
                assert abs(int(game[i : i + 2], 16) - int(expected[i : i + 2], 16)) <= 1, tile["Name"]


def test_fit_clouds_covers_every_clear_cell(extracted):
    bounds = bounds_fit_clouds(extracted, margin=1)
    for y, row in enumerate(extracted.clouds):
        for x, cloud in enumerate(row):
            if not cloud:
                c, r = extracted.starting_col + x, extracted.end_row - y
                gx, gy = bounds.to_grid(c, r)
                assert 1 <= gx < bounds.width - 1 and 1 <= gy < bounds.height - 1


def test_write_tmx_round_trips(project_root, csv_map, tmp_path):
    tmx = tmp_path / "map.tmx"
    shutil.copy(project_root / "train-conductor-world.tmx", tmx)
    write_tmx(csv_map, tmx)
    assert tmx.read_bytes() == (project_root / "train-conductor-world.tmx").read_bytes()


def test_write_tile_positions_round_trips(project_root, csv_map, tmp_path):
    tiles_csv = tmp_path / "tiles.csv"
    shutil.copy(project_root / "tiles.csv", tiles_csv)
    write_tile_positions(csv_map, tiles_csv)
    assert tiles_csv.read_bytes() == (project_root / "tiles.csv").read_bytes()
