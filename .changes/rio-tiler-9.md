---
macrostrat.raster_layers: minor
---

- Require rio-tiler 9.4.1, titiler 2.5 and FastAPI 0.140.7 or later; point reads in a raster's last row or column no longer fail under a nodata override.
- Keep `@{scale}x` tile URLs working: `register_raster_layers` installs `TileScaleSuffix`, which rewrites them to titiler 2's `?tilesize=`.
