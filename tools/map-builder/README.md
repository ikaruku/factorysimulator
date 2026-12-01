# tools/map-builder

Headless Blender 4.2 LTS + NumPy map compiler that reads `content/maps/<map-id>/source.png`, `legend.json`, and `map.config.json`, then generates:

- `content/maps/<map-id>/surface.png`: 2x supersampled Abeto-styled surface texture (Grass, Gray Asphalt Road, Interlocking Paving Block Road, and Empty Lot) with CAD line healing and crisp borders.
- `content/maps/<map-id>/map.data.json`: compiled world dimensions in meters (`1.5m` character : `800m` longest masterplan span), active site bounds, spawn point, downsampled zone lookup grid, and collider list.
- `tools/.cache/previews/maps/<map-id>/surface_preview.png`: preview image for visual inspection.

Run from the repository root:

```bash
pnpm build:map
# or build a single map by ID:
pnpm build:map industrial-estate
```
