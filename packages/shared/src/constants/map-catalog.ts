import type { ColliderBox, PlanarVector } from "../utils/movement";

export const MAP_IDS = ["industrial-estate", "test-world"] as const;
export type MapId = (typeof MAP_IDS)[number];

export const DEFAULT_MAP_ID: MapId = "industrial-estate";

export interface MapCatalogEntry {
  readonly id: MapId;
  readonly label: string;
  /** Path to compiled `map.data.json` in `/content/maps/<id>/`, or `null` for procedural test world. */
  readonly dataPath: string | null;
}

const DEFAULT_MAP_ENTRY: MapCatalogEntry = {
  id: "industrial-estate",
  label: "Industrial Estate (800m)",
  dataPath: "/content/maps/industrial-estate/map.data.json",
};

export const MAP_CATALOG: readonly MapCatalogEntry[] = [
  DEFAULT_MAP_ENTRY,
  {
    id: "test-world",
    label: "Test World (200m)",
    dataPath: null,
  },
] as const;

export function getMapCatalogEntry(mapId: string): MapCatalogEntry {
  return MAP_CATALOG.find((m) => m.id === mapId) ?? DEFAULT_MAP_ENTRY;
}

/** Numeric zone codes stored in `map.data.json` `zoneGrid.rowsData` (`9` = exterior void). */
export const MAP_ZONE_CODES = {
  EMPTY_LOT: 0,
  GRASS: 1,
  ASPHALT_ROAD: 2,
  PAVING_ROAD: 3,
  VOID: 9,
} as const;

export type MapZoneCode = (typeof MAP_ZONE_CODES)[keyof typeof MAP_ZONE_CODES];

export const MAP_ZONE_LABELS: Readonly<Record<MapZoneCode, string>> = {
  0: "Empty Lot",
  1: "Grass",
  2: "Asphalt Road",
  3: "Paving Block Road",
  9: "Out of Bounds",
} as const;

export interface CompiledMapData {
  readonly id: string;
  readonly name: string;
  readonly version: number;
  readonly imageWidthPx: number;
  readonly imageHeightPx: number;
  readonly referencePersonHeightM: number;
  readonly metersPerPixel: number;
  readonly worldWidthM: number;
  readonly worldDepthM: number;
  readonly activeSiteBoundsM: {
    readonly minX: number;
    readonly maxX: number;
    readonly minZ: number;
    readonly maxZ: number;
    readonly widthM: number;
    readonly depthM: number;
  };
  readonly spawnPoint: {
    readonly x: number;
    readonly z: number;
    readonly yawRad: number;
  };
  readonly surfaceTexturePath: string;
  readonly zoneGrid: {
    readonly cols: number;
    readonly rows: number;
    readonly rowsData: readonly string[];
  };
  readonly colliders: readonly ColliderBox[];
  readonly coverageStats: {
    readonly grassPct: number;
    readonly asphaltRoadPct: number;
    readonly pavingRoadPct: number;
    readonly emptyLotPct: number;
  };
}

/**
 * Samples the compiled zone code (`0..3`) at world position `(worldX, worldZ)` in meters.
 * Returns `null` if the position is outside the map plane.
 */
export function sampleMapZoneCodeAt(
  mapData: Pick<CompiledMapData, "worldWidthM" | "worldDepthM" | "zoneGrid">,
  worldX: number,
  worldZ: number,
): MapZoneCode | null {
  const u = (worldX + mapData.worldWidthM * 0.5) / mapData.worldWidthM;
  const v = (worldZ + mapData.worldDepthM * 0.5) / mapData.worldDepthM;
  if (u < 0 || u >= 1 || v < 0 || v >= 1) return null;

  const col = Math.min(
    mapData.zoneGrid.cols - 1,
    Math.max(0, Math.floor(u * mapData.zoneGrid.cols)),
  );
  const row = Math.min(
    mapData.zoneGrid.rows - 1,
    Math.max(0, Math.floor(v * mapData.zoneGrid.rows)),
  );
  const ch = mapData.zoneGrid.rowsData[row]?.charCodeAt(col);
  if (ch === undefined) return MAP_ZONE_CODES.EMPTY_LOT;
  const code = ch - 48;
  if (code === 1 || code === 2 || code === 3) return code;
  if (code === 9) return MAP_ZONE_CODES.VOID;
  return MAP_ZONE_CODES.EMPTY_LOT;
}

/** Returns true if `(worldX, worldZ)` lies inside the active green-bordered masterplan site. */
export function isPointInsideMapSite(
  mapData: Pick<CompiledMapData, "worldWidthM" | "worldDepthM" | "zoneGrid">,
  worldX: number,
  worldZ: number,
  marginM = 0.6,
): boolean {
  for (const [dx, dz] of [
    [0, 0],
    [-marginM, 0],
    [marginM, 0],
    [0, -marginM],
    [0, marginM],
  ] as const) {
    const code = sampleMapZoneCodeAt(mapData, worldX + dx, worldZ + dz);
    if (code === null || code === MAP_ZONE_CODES.VOID) {
      return false;
    }
  }
  return true;
}

/**
 * Slides `nextPos` along the masterplan's green perimeter boundary if moving from `prevPos`
 * to `nextPos` would cross into the removed exterior void (`MAP_ZONE_CODES.VOID`).
 */
export function constrainPositionToMapSite(
  prevPos: PlanarVector,
  nextPos: PlanarVector,
  mapData: Pick<CompiledMapData, "worldWidthM" | "worldDepthM" | "zoneGrid">,
  marginM = 0.6,
): PlanarVector {
  if (isPointInsideMapSite(mapData, nextPos.x, nextPos.z, marginM)) {
    return nextPos;
  }
  if (isPointInsideMapSite(mapData, nextPos.x, prevPos.z, marginM)) {
    return { x: nextPos.x, z: prevPos.z };
  }
  if (isPointInsideMapSite(mapData, prevPos.x, nextPos.z, marginM)) {
    return { x: prevPos.x, z: nextPos.z };
  }
  return prevPos;
}

/** Returns the human-readable surface zone label at world position `(worldX, worldZ)`. */
export function sampleMapZoneLabelAt(
  mapData: Pick<CompiledMapData, "worldWidthM" | "worldDepthM" | "zoneGrid">,
  worldX: number,
  worldZ: number,
): string {
  const code = sampleMapZoneCodeAt(mapData, worldX, worldZ);
  if (code === null) return "Out of Bounds";
  return MAP_ZONE_LABELS[code];
}
