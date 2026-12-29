# Easy Massing

A QGIS plugin for massing studies. It turns contours and existing building footprints into a quiet gray 3D model, and lets you try new buildings in it. English and Korean. GPL-2.0-or-later.

Status: 1.0.0. Tested only on one Windows 11 computer (16 GB memory, integrated graphics) with QGIS 4.0.3 and 4.4.0; not tested on macOS or Linux. No extra packages, no internet.

![A massing study in an invented town](docs/images/sample_3d.png)

## Install
1. Download `easy_massing-<version>.zip` from [Releases](https://github.com/leejoolim2/easy-massing/releases). Do not unzip it.
2. In QGIS: **Plugins > Manage and Install Plugins > Install from ZIP**.
3. Open it from **Plugins > Easy Massing**. To practise, use `examples/sample_town.gpkg`, an invented town: `contours`, `spot_heights` and `coastline` (one value, 0 m) for the ground, `buildings` for the existing buildings.

## Use
1. **Site**: the extent of a layer, the map view, or a box drawn on the map.
2. **Ground heights**: contours, plus spot heights or a coastline if you have them. Or an existing DEM.
3. **Existing buildings**: height field first, then floors × one floor, then an assumed height.
4. **Create 3D**.
5. **Design** tab: draw a rectangle or polygon, or read a layer. Then change it on the map: drag the inside to move, a side to push, a corner to reshape, the round dot to rotate. Floors, storey height and the start height are in the panel. The 3D view follows when you let go. Undo with Ctrl+Z.
6. **Save image** writes the current view at 3840 × 2160.

The new buildings are one layer, `<project>_easy_massing.gpkg`, saved next to the project. You can also edit it with the QGIS tools.

## Limits
- Buildings are changed on the map, not inside the 3D view. A tower does not move along with its podium.
- Buildings are boxes with flat roofs. Buildings crossing the edge of the site are left out and counted.
- Shadows are for the picture, not a sunlight study. Floor area is footprint × floors, not a check against building rules.
- In QGIS 4.4 shadows do not fall on transparent buildings. Set the opacity to 100% to see them. That also helps when a white building behind shows through a transparent one.
- Between contours there is no information, so low, level towns can come out flat.

## Related tools
Qgis2threejs also shows a DEM and building heights in 3D and exports them for the web. No side-by-side test has been done.

## AI assistance
Written with Claude (Anthropic), an AI coding assistant, under the direction of Joolim Lee, who defined the requirements.

## Tests
Run tests/test_masses.py with the Python that ships with QGIS (4.0 or later).
