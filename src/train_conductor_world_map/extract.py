"""Extract the world map from a Train Conductor World Android build.

The input can be an ``.apk``, an ``.apkm`` or ``.xapk`` bundle of split APKs,
or a directory that holds the game's ``assets/bin/Data`` folder.

Reading Unity's asset files needs UnityPy (``uv sync --extra extract``).
"""

from __future__ import annotations

import contextlib
import csv
import json
import os
import shutil
import struct
import tempfile
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .world_data import (
    Continent,
    LocationData,
    TerrainType,
    WorldMapData,
    colour_to_hex,
    parse_location_data,
    parse_map_city_data,
    parse_world_map_data,
)

DATA_PREFIX = "assets/bin/Data/"
# Files inside an APK bundle that describe the build.
BUNDLE_INFO_FILES = ("info.json", "manifest.json")


@dataclass
class Location:
    kind: str
    class_name: str
    data: LocationData


@dataclass
class Extraction:
    world: WorldMapData
    world_continent: Continent
    locations: list[Location]
    source: dict


@contextlib.contextmanager
def game_data_dir(path: Path):
    """Yield the Unity ``Data`` directory of a game build, and what is known of the build."""
    path = Path(path)
    if path.is_dir():
        for candidate in (path, path / "bin" / "Data", path / DATA_PREFIX):
            if (candidate / "globalgamemanagers").exists():
                yield candidate, {"file": path.name}
                return
        raise FileNotFoundError(f"no Unity Data directory found in {path}")

    with tempfile.TemporaryDirectory(prefix="tcw-extract-") as tmp:
        tmp = Path(tmp)
        source = {"file": path.name}
        with zipfile.ZipFile(path) as bundle:
            names = bundle.namelist()
            if any(name.startswith(DATA_PREFIX) for name in names):
                apks = [path]
            else:
                for info_name in BUNDLE_INFO_FILES:
                    if info_name in names:
                        source.update(_bundle_info(json.loads(bundle.read(info_name))))
                apks = []
                for name in names:
                    if name.endswith(".apk"):
                        bundle.extract(name, tmp / "apks")
                        apks.append(tmp / "apks" / name)
        data_dir = tmp / "Data"
        for apk in apks:
            with zipfile.ZipFile(apk) as archive:
                for member in archive.infolist():
                    if member.filename.startswith(DATA_PREFIX) and not member.is_dir():
                        relative = Path(member.filename[len(DATA_PREFIX) :])
                        if ".." in relative.parts:
                            raise ValueError(f"unsafe path in archive: {member.filename}")
                        target = data_dir / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(member) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
        if not (data_dir / "globalgamemanagers").exists():
            raise FileNotFoundError(f"no Unity Data directory found in {path}")
        yield data_dir, source


def _bundle_info(info: dict) -> dict:
    keys = {
        "app_name": ("app_name", "name"),
        "package": ("pname", "package_name"),
        "version": ("release_version", "version_name"),
        "version_code": ("versioncode", "version_code"),
    }
    result = {}
    for key, names in keys.items():
        for name in names:
            if name in info:
                result[key] = str(info[name])
                break
    return result


class _AssetIndex:
    """Looks up Unity objects by file and path id, and MonoBehaviours by script class."""

    def __init__(self, env):
        self.objects: dict[str, dict[int, object]] = defaultdict(dict)
        scripts: dict[tuple[str, int], str] = {}
        for obj in env.objects:
            self.objects[obj.assets_file.name][obj.path_id] = obj
            if obj.type.name == "MonoScript":
                scripts[(obj.assets_file.name, obj.path_id)] = obj.read().m_ClassName
        self.behaviours: dict[str, list] = defaultdict(list)
        self.class_of: dict[int, str] = {}
        for files in list(self.objects.values()):
            for obj in files.values():
                if obj.type.name != "MonoBehaviour":
                    continue
                raw = obj.get_raw_data()
                file_id, path_id = struct.unpack_from("<iq", raw, 16)  # m_Script
                class_name = scripts.get((self.file_name(obj, file_id), path_id))
                if class_name:
                    self.behaviours[class_name].append(obj)
                    self.class_of[id(obj)] = class_name

    @staticmethod
    def file_name(obj, file_id: int) -> str:
        if file_id == 0:
            return obj.assets_file.name
        return os.path.basename(obj.assets_file.externals[file_id - 1].path)

    def resolve(self, obj, file_id: int, path_id: int):
        return self.objects[self.file_name(obj, file_id)][path_id]


def _world_continent(index: _AssetIndex) -> Continent:
    """The continent of the scenes' ``WorldMap`` components.

    ``WorldMap`` serializes ``map3D`` and ``mapClouds`` (PPtrs), then
    ``enableEditing`` (bool) and then ``continent``.
    """
    continents = set()
    for obj in index.behaviours["WorldMap"]:
        raw = obj.get_raw_data()
        name_length = struct.unpack_from("<i", raw, 28)[0]
        offset = (32 + name_length + 3) & ~3
        offset += 12 + 12 + 4
        continents.add(Continent(struct.unpack_from("<i", raw, offset)[0]))
    if len(continents) != 1:
        raise ValueError(f"expected the WorldMap components to agree on a continent, found {continents}")
    return continents.pop()


def extract(game: Path) -> Extraction:
    import UnityPy

    with game_data_dir(game) as (data_dir, source):
        env = UnityPy.load(str(data_dir))
        index = _AssetIndex(env)

        world_objects = index.behaviours["WorldMapData"]
        if len(world_objects) != 1:
            raise ValueError(f"expected one WorldMapData asset, found {len(world_objects)}")
        world = parse_world_map_data(world_objects[0].get_raw_data())

        locations = []
        for obj in index.behaviours["MapCityData"]:
            city_data = parse_map_city_data(obj.get_raw_data())
            for entry in city_data.entries:
                location_obj = index.resolve(obj, entry.file_id, entry.path_id)
                data = parse_location_data(location_obj.get_raw_data())
                locations.append(Location(entry.kind, index.class_of[id(location_obj)], data))
        locations.sort(key=lambda loc: (loc.data.continent, loc.kind, loc.data.asset_name))

        source["unity_version"] = env.objects[0].assets_file.unity_version
        return Extraction(world, _world_continent(index), locations, source)


def write_extraction(extraction: Extraction, out_dir: Path, png: bool = True) -> list[Path]:
    """Write the extracted map to ``out_dir``. Returns the files written."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    world = extraction.world
    written = []

    def write_rows(name, rows):
        path = out_dir / name
        with open(path, "w", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows(rows)
        written.append(path)

    write_rows("terrain.csv", [[int(t) for t in row] for row in world.terrain_rows()])
    write_rows("clouds.csv", world.cloud_rows())

    location_rows = [
        [
            "Continent", "Kind", "Class", "Asset", "Name Key", "C", "R", "X", "Y",
            "Terrain", "Cloud", "Primary Colour", "Secondary Colour", "Tertiary Colour",
        ]
    ]
    for location in extraction.locations:
        data = location.data
        on_grid = data.continent == extraction.world_continent and world.contains(data.c, data.r)
        x, y = world.to_grid_xy(data.c, data.r) if on_grid else ("", "")
        location_rows.append(
            [
                data.continent.name,
                location.kind,
                location.class_name,
                data.asset_name,
                data.name_key,
                data.c,
                data.r,
                x,
                y,
                world.terrain_at(data.c, data.r).name if on_grid else "",
                int(world.cloud_at(data.c, data.r)) if on_grid else "",
                colour_to_hex(data.primary_colour),
                colour_to_hex(data.secondary_colour),
                colour_to_hex(data.tertiary_colour),
            ]
        )
    write_rows("locations.csv", location_rows)

    metadata = {
        "source": extraction.source,
        "asset": world.name,
        "continent": extraction.world_continent.name,
        "columns": world.num_cols,
        "rows": world.num_rows,
        "starting_col": world.starting_col,
        "starting_row": world.starting_row,
        "orientation": (
            "terrain.csv and clouds.csv are north-up: X = C - starting_col, "
            "Y = (starting_row + rows - 1) - R"
        ),
        "terrain_types": {
            t.name: {
                "id": int(t),
                "colour": colour_to_hex(world.terrain_colours[t]) if world.terrain_colours else None,
            }
            for t in TerrainType
        },
        "cloud_layers": [
            {"required_flags": layer.required_flags, "mask": layer.mask_guid}
            for layer in world.cloud_layers
        ],
    }
    path = out_dir / "world.json"
    path.write_text(json.dumps(metadata, indent=2) + "\n")
    written.append(path)

    if png:
        path = out_dir / "terrain.png"
        if render_png(extraction, path):
            written.append(path)
    return written


def render_png(extraction: Extraction, path: Path, scale: int = 4) -> bool:
    """Render a preview: terrain in the game's debug colours, clouds darkened."""
    try:
        from PIL import Image
    except ImportError:
        return False
    world = extraction.world
    palette = [
        tuple(round(v * 255) for v in colour[:3]) for colour in world.terrain_colours
    ] or [(i * 15, i * 15, i * 15) for i in range(len(TerrainType))]
    image = Image.new("RGB", (world.num_cols, world.num_rows))
    pixels = image.load()
    for y, (terrain_row, cloud_row) in enumerate(zip(world.terrain_rows(), world.cloud_rows())):
        for x, (terrain, cloud) in enumerate(zip(terrain_row, cloud_row)):
            colour = palette[terrain]
            pixels[x, y] = tuple(v // 3 for v in colour) if cloud else colour
    for location in extraction.locations:
        data = location.data
        if data.continent == extraction.world_continent and world.contains(data.c, data.r):
            pixels[world.to_grid_xy(data.c, data.r)] = (255, 255, 255)
    image.resize((world.num_cols * scale, world.num_rows * scale), Image.NEAREST).save(path)
    return True
