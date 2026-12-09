"""Parsers for the game's serialized world map data.

Train Conductor World is a Unity (IL2CPP) game, so its MonoBehaviour and
ScriptableObject data ships without type trees. The field layouts below were
recovered from the class definitions in ``global-metadata.dat`` and verified
against the shipped data. They are parsed from raw bytes here so that this
module has no dependency on UnityPy.

All coordinates used by the game are ``MapCoord`` values: ``c`` (column,
increasing eastwards) and ``r`` (row, increasing northwards).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import IntEnum


class TerrainType(IntEnum):
    """The game's ``TerrainType`` enum, stored as one byte per map cell."""

    NONE = 0
    PLAIN = 1
    HIGH_PLAIN = 2
    FOREST = 3
    DEEP_FOREST = 4
    WATER = 5
    DEEP_WATER = 6
    MOUNTAIN = 7
    HIGH_MOUNTAIN = 8
    CLOUDS = 9
    DESERT = 10
    SAND_DUNES = 11
    BAYOU = 12
    SNOWY_PLAIN = 13
    SNOWY_FOREST = 14
    SNOWY_MOUNTAIN = 15
    DESERT_CACTI = 16


class Continent(IntEnum):
    """The game's ``Continent`` enum."""

    Europe = 0
    NorthAmerica = 1
    Asia = 2


# The list names inside a ``MapCityData`` asset, in serialized order.
LOCATION_KINDS = ("cities", "factories", "warehouses", "tileHouses")


class Reader:
    """Little-endian reader for Unity's binary serialization format."""

    def __init__(self, data: bytes, offset: int = 0):
        self.data = data
        self.offset = offset

    def _unpack(self, fmt: str):
        value = struct.unpack_from(fmt, self.data, self.offset)[0]
        self.offset += struct.calcsize(fmt)
        return value

    def i32(self) -> int:
        return self._unpack("<i")

    def i64(self) -> int:
        return self._unpack("<q")

    def f32(self) -> float:
        return self._unpack("<f")

    def align(self) -> None:
        self.offset = (self.offset + 3) & ~3

    def raw(self, length: int) -> bytes:
        if length < 0 or self.offset + length > len(self.data):
            raise ValueError(
                f"cannot read {length} bytes at offset {self.offset} "
                f"of {len(self.data)}"
            )
        value = self.data[self.offset : self.offset + length]
        self.offset += length
        return value

    def byte_array(self) -> bytes:
        value = self.raw(self.i32())
        self.align()
        return value

    def string(self) -> str:
        return self.byte_array().decode("utf-8")

    def pptr(self) -> tuple[int, int]:
        """A Unity object reference: (file id, path id)."""
        return self.i32(), self.i64()

    def asset_ref(self) -> tuple[str, int]:
        """A serialized asset reference: (asset GUID, local file id)."""
        return self.string(), self.i64()

    def behaviour_header(self) -> str:
        """Skip a MonoBehaviour's common fields and return its ``m_Name``."""
        self.pptr()  # m_GameObject
        self.i32()  # m_Enabled (bool, aligned)
        self.pptr()  # m_Script
        return self.string()


@dataclass
class CloudLayer:
    required_flags: int
    mask_guid: str
    # One bit per cell, row by row (r ascending), ``row_stride`` bytes per row.
    bits: bytes
    row_stride: int

    def is_cloud(self, x: int, y: int) -> bool:
        """Whether the cell at grid index (x, y), y counted from the south, is cloud."""
        return bool((self.bits[y * self.row_stride + x // 8] >> (x % 8)) & 1)


@dataclass
class WorldMapData:
    """The ``WorldMapData`` ScriptableObject: the terrain of a whole map."""

    name: str
    num_cols: int
    num_rows: int
    starting_col: int
    starting_row: int
    texture_guid: str
    cloud_layers: list[CloudLayer]
    # One ``TerrainType`` byte per cell, row by row (r ascending).
    terrain: bytes
    terrain_colours: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def end_col(self) -> int:
        return self.starting_col + self.num_cols - 1

    @property
    def end_row(self) -> int:
        return self.starting_row + self.num_rows - 1

    def contains(self, c: int, r: int) -> bool:
        return self.starting_col <= c <= self.end_col and self.starting_row <= r <= self.end_row

    def _index(self, c: int, r: int) -> tuple[int, int]:
        if not self.contains(c, r):
            raise IndexError(f"({c}, {r}) is outside the map")
        return c - self.starting_col, r - self.starting_row

    def terrain_at(self, c: int, r: int) -> TerrainType:
        x, y = self._index(c, r)
        return TerrainType(self.terrain[y * self.num_cols + x])

    def cloud_at(self, c: int, r: int) -> bool:
        x, y = self._index(c, r)
        return any(layer.is_cloud(x, y) for layer in self.cloud_layers)

    def to_grid_xy(self, c: int, r: int) -> tuple[int, int]:
        """Convert a game coordinate to a north-up grid index (x, y)."""
        self._index(c, r)
        return c - self.starting_col, self.end_row - r

    def to_game_cr(self, x: int, y: int) -> tuple[int, int]:
        """Convert a north-up grid index (x, y) to a game coordinate."""
        return self.starting_col + x, self.end_row - y

    def terrain_rows(self) -> list[list[int]]:
        """Terrain as north-up rows, matching the orientation of ``map.csv``."""
        return [
            [self.terrain_at(c, r) for c in range(self.starting_col, self.end_col + 1)]
            for r in range(self.end_row, self.starting_row - 1, -1)
        ]

    def cloud_rows(self) -> list[list[int]]:
        """The cloud mask as north-up rows of 0 (clear) and 1 (cloud)."""
        return [
            [int(self.cloud_at(c, r)) for c in range(self.starting_col, self.end_col + 1)]
            for r in range(self.end_row, self.starting_row - 1, -1)
        ]


def parse_world_map_data(data: bytes) -> WorldMapData:
    """Parse the raw bytes of a ``WorldMapData`` MonoBehaviour.

    Serialized fields, in order::

        int numCols, numRows, startingCol, startingRow
        AssetRef textureGUID             {string guid; long fileID}
        List<CloudLayer> cloudLayers     {int requiredFlags; AssetRef mask; byte[] cloudBits}
        byte[] terrainGrid               numCols * numRows TerrainType values
        (unused trailing fields)         _nativeTerrain, meshData, chunkMeshes,
                                         cloudChunkMeshes
        List<Color> terrainColours       one debug colour per TerrainType
    """
    reader = Reader(data)
    name = reader.behaviour_header()
    num_cols, num_rows, starting_col, starting_row = (reader.i32() for _ in range(4))
    if not (0 < num_cols < 100_000 and 0 < num_rows < 100_000):
        raise ValueError(f"implausible map size {num_cols}x{num_rows}; has the layout changed?")
    texture_guid, _ = reader.asset_ref()

    row_stride = (num_cols + 31) // 32 * 4
    cloud_layers = []
    for _ in range(reader.i32()):
        flags = reader.i32()
        mask_guid, _ = reader.asset_ref()
        bits = reader.byte_array()
        if len(bits) != row_stride * num_rows:
            raise ValueError(
                f"cloud layer has {len(bits)} bytes, expected {row_stride * num_rows}"
            )
        cloud_layers.append(CloudLayer(flags, mask_guid, bits, row_stride))

    terrain = reader.byte_array()
    if len(terrain) != num_cols * num_rows:
        raise ValueError(f"terrain grid has {len(terrain)} cells, expected {num_cols * num_rows}")
    unknown = set(terrain) - {t.value for t in TerrainType}
    if unknown:
        raise ValueError(f"unknown terrain types in grid: {sorted(unknown)}")

    # The colours are the last field; read them from the end rather than
    # depending on the layout of the fields in between.
    terrain_colours = []
    count_offset = len(data) - 4 - 16 * len(TerrainType)
    if count_offset >= reader.offset and struct.unpack_from("<i", data, count_offset)[0] == len(TerrainType):
        colour_reader = Reader(data, count_offset + 4)
        terrain_colours = [
            tuple(colour_reader.f32() for _ in range(4)) for _ in range(len(TerrainType))
        ]

    return WorldMapData(
        name=name,
        num_cols=num_cols,
        num_rows=num_rows,
        starting_col=starting_col,
        starting_row=starting_row,
        texture_guid=texture_guid,
        cloud_layers=cloud_layers,
        terrain=terrain,
        terrain_colours=terrain_colours,
    )


@dataclass
class LocationEntry:
    kind: str
    name: str
    file_id: int
    path_id: int


@dataclass
class MapCityData:
    """The ``MapCityData`` ScriptableObject: every location on one continent."""

    name: str
    continent: Continent
    entries: list[LocationEntry]


def parse_map_city_data(data: bytes) -> MapCityData:
    """Parse the raw bytes of a ``MapCityData`` MonoBehaviour.

    Serialized fields, in order::

        Continent continent
        List<Entry> cities, factories, warehouses, tileHouses
                                         Entry = {string name; PPtr location}
    """
    reader = Reader(data)
    name = reader.behaviour_header()
    continent = Continent(reader.i32())
    entries = []
    for kind in LOCATION_KINDS:
        for _ in range(reader.i32()):
            entry_name = reader.string()
            file_id, path_id = reader.pptr()
            entries.append(LocationEntry(kind, entry_name, file_id, path_id))
    return MapCityData(name, continent, entries)


Colour = tuple[float, float, float, float]


def colour_to_hex(colour: Colour) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02x}" for v in colour[:3])


@dataclass
class LocationData:
    asset_name: str
    continent: Continent
    c: int
    r: int
    name_key: str
    abbreviation_key: str
    primary_colour: Colour
    secondary_colour: Colour
    tertiary_colour: Colour


def parse_location_data(data: bytes) -> LocationData:
    """Parse the fields of ``ILocationData``, the base of every location asset.

    ``CityLocation``, ``FactoryLocation``, ``WarehouseLocation``,
    ``TileTurnerLocation`` and ``TravelHubLocation`` all start with::

        Continent continent
        MapCoord coordinate              {int c; int r}
        string locationName              localisation key
        string abbrvLocationName         localisation key
        MeshRef abbrevMesh               {string name; PPtr mesh}
        MeshRef curvedLabelMesh          {string name; PPtr mesh}
        Color primaryColour              the colour of the location's connections
        Color secondaryColour
        Color tertiaryColour
    """
    reader = Reader(data)
    asset_name = reader.behaviour_header()
    continent = Continent(reader.i32())
    c, r = reader.i32(), reader.i32()
    name_key = reader.string()
    abbreviation_key = reader.string()
    for _ in range(2):  # abbrevMesh, curvedLabelMesh
        reader.string()
        reader.pptr()
    colours = [tuple(reader.f32() for _ in range(4)) for _ in range(3)]
    for colour in colours:
        if not all(0.0 <= v <= 1.0 for v in colour):
            raise ValueError(f"{asset_name}: implausible colour {colour}; has the layout changed?")
    return LocationData(asset_name, continent, c, r, name_key, abbreviation_key, *colours)
