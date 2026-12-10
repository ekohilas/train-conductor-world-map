# Tile reference renders

Reference art for drawing this repository's tiles, made from the Android build of Train Conductor World (version 26.1.1). These are for reference only, not for use on the map as they are.

The game is 3D: each terrain tile is a small mesh, coloured by looking up a swatch in a tiny palette image. These sheets render the meshes from directly above, with flat shading and a single light, so they approximate the game's look rather than reproduce its shader, and they leave out the pieces that blend neighbouring tiles together.

| File | Contents |
| ---- | -------- |
| `terrain-3d-all-variants-summer.png` | Every terrain mesh (`R_*`) and its variants, in the summer palette. |
| `terrain-3d-all-variants-preview-palette.png` | The same, in the game's preview palette, which also colours the newer terrains (desert, sand dunes, bayou, snow) that the seasonal palettes leave blank. |
| `terrain-3d-seasons.png` | The original eight terrains in the spring, summer, fall and winter palettes. |
| `terrain-editor-icons.png` | A second, flat set of the original terrains (`ET_*`), drawn as icons, in `MapPiecesTexture`. |
| `palettes/` | The palette textures themselves: each season by day and night, the combined and preview palettes, and `MapPiecesTexture`. |

Mesh names map to this repository's tiles: `Water1` and `Water2` are the sparse and dense water, `Ground1` and `Ground2` the sparse and dense grass, `Forest1` and `Forest2` the sparse and dense forest, `Mountain1` and `Mountain2` the sparse and dense mountain. Names ending in `B`, `C` and so on are the game's alternative versions of a tile.

A tile is 3.0 by 2.5 units in the game, so these renders keep that 6:5 shape. Track tiles aren't included: the game builds them from rail and sleeper pieces in code, so there is no complete track mesh to render.
