# Changelog

## 1.0.0 (2026-12-30)

First stable release.

- QGIS could close when Create 3D was pressed in a project that was saved with a 3D view and opened again. The old view now lets go of its layers first, and is used again instead of opening a second one.

## 0.2.1 (2026-12-29)

- The 3D view and the saved image no longer stay empty when the project has very large layers
- The first building drawn after Create 3D gets its height in the 3D view at once

## 0.2.0 (2026-12-28)

First public test version.

- New buildings are a map layer from the first shape on, saved next to the project and loaded again with it
- Select a building on the map and move, push, reshape or rotate it; duplicate, delete, undo and redo
- Changes made with the QGIS editing tools are followed in the list, the totals and the 3D view
- A tower starts at the roof of the podium under it and follows when the podium changes
- Two tabs, Set up and Design; the window no longer hides while you draw, and sizes are shown while you draw and drag
- Buildings outside the site are marked on the map
- A lot layer with several parcels needs a selection; before, all parcels were added up
- The 3D view redraws only what changed

## 0.1.0 (2026-12-28)

First test version, not published.

- 3D massing study from contours (or a DEM), existing buildings and new buildings
- Map of existing buildings by height, with counts and footprint areas
- New buildings drawn on the map or read from a layer; footprint, floor area, coverage and floor area ratio
- White, slightly transparent existing buildings on gray terrain; images of 3840 × 2160
- English and Korean
