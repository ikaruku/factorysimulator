import * as THREE from "three";
import {
  MAP_ZONE_CODES,
  MOVEMENT_CONFIG,
  WORLD_CONFIG,
  constrainPositionToMapSite,
  getMapCatalogEntry,
  sampleMapZoneLabelAt,
  type CompiledMapData,
  type MapId,
} from "@factory-simulator/shared";
import { ABETO_PALETTE } from "../theme/abeto-theme";
import { createProceduralSky } from "../visuals/procedural-sky";
import { getToonGradientMap } from "../visuals/toon-material";
import { createTestWorld, type ActiveWorld } from "./test-world";

const MASTERPLAN_FOG_NEAR_M = 280;
const MASTERPLAN_FOG_FAR_M = 1150;
const MASTERPLAN_SKY_RADIUS_M = 1200;

/**
 * Generates a crisp procedural 512x512 interlocking brick paving-block texture
 * tiled in world meters so the brown Paving Block plaza looks razor-sharp up close
 * under the 1.5m character's shoes as well as from far away.
 */
function createWorldPavingBlockTexture(repeatX: number, repeatZ: number): THREE.CanvasTexture {
  const size = 512;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");

  if (ctx) {
    // Mortar joint base (#564032)
    ctx.fillStyle = "#564032";
    ctx.fillRect(0, 0, size, size);

    const rows = 8;
    const cols = 4;
    const brickH = size / rows;
    const brickW = size / cols;
    const mortar = 5;

    for (let r = 0; r < rows; r += 1) {
      const offsetX = (r % 2) * (brickW * 0.5);
      for (let c = -1; c <= cols; c += 1) {
        const bx = c * brickW + offsetX;
        const by = r * brickH;
        const tone = (r + c) % 2 === 0 ? "#a47d60" : "#936e53";
        ctx.fillStyle = tone;
        ctx.fillRect(bx + mortar, by + mortar, brickW - mortar * 2, brickH - mortar * 2);

        // Subtle Abeto inner brick highlight edge
        ctx.fillStyle = "#b28b6e";
        ctx.fillRect(bx + mortar, by + mortar, brickW - mortar * 2, 4);
      }
    }
  }

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.RepeatWrapping;
  texture.wrapT = THREE.RepeatWrapping;
  texture.repeat.set(repeatX, repeatZ);
  texture.anisotropy = 8;
  texture.needsUpdate = true;
  return texture;
}

/**
 * Builds a close-up world-scale tiled Paving Block overlay mesh covering the brown
 * `paving_road` region (`code === 3`) so each paving brick is ~22cm x 11cm in 3D space.
 */
function buildCloseUpPavingOverlay(mapData: CompiledMapData): THREE.Mesh | null {
  const { cols, rows, rowsData } = mapData.zoneGrid;
  const cellW = mapData.worldWidthM / cols;
  const cellD = mapData.worldDepthM / rows;

  let minCol = cols;
  let maxCol = -1;
  let minRow = rows;
  let maxRow = -1;

  const pavingCells: { col: number; row: number }[] = [];
  for (let r = 0; r < rows; r += 1) {
    const rowStr = rowsData[r] ?? "";
    for (let c = 0; c < cols; c += 1) {
      if (rowStr.charCodeAt(c) - 48 === MAP_ZONE_CODES.PAVING_ROAD) {
        pavingCells.push({ col: c, row: r });
        if (c < minCol) minCol = c;
        if (c > maxCol) maxCol = c;
        if (r < minRow) minRow = r;
        if (r > maxRow) maxRow = r;
      }
    }
  }

  if (pavingCells.length === 0) return null;

  const positions: number[] = [];
  const normals: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  // Tile 4 bricks per 0.9m so each brick is ~22cm wide x 11cm deep relative to 1.5m character
  const tileScaleM = 0.9;
  const halfW = mapData.worldWidthM * 0.5;
  const halfD = mapData.worldDepthM * 0.5;

  pavingCells.forEach(({ col, row }, idx) => {
    const x0 = col * cellW - halfW;
    const x1 = x0 + cellW;
    const z0 = row * cellD - halfD;
    const z1 = z0 + cellD;
    const y = 0.014;

    const base = idx * 4;
    positions.push(x0, y, z0, x1, y, z0, x1, y, z1, x0, y, z1);
    normals.push(0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0);
    uvs.push(
      x0 / tileScaleM,
      z0 / tileScaleM,
      x1 / tileScaleM,
      z0 / tileScaleM,
      x1 / tileScaleM,
      z1 / tileScaleM,
      x0 / tileScaleM,
      z1 / tileScaleM,
    );
    indices.push(base, base + 2, base + 1, base, base + 3, base + 2);
  });

  const geom = new THREE.BufferGeometry();
  geom.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geom.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
  geom.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geom.setIndex(indices);

  const tex = createWorldPavingBlockTexture(1, 1);
  const mat = new THREE.MeshToonMaterial({
    color: 0xffffff,
    map: tex,
    gradientMap: getToonGradientMap(),
  });
  const mesh = new THREE.Mesh(geom, mat);
  mesh.receiveShadow = true;
  mesh.userData.skipOutline = true;
  return mesh;
}

function buildMapDebugGroup(mapData: CompiledMapData): THREE.Group {
  const group = new THREE.Group();
  group.visible = false;

  const b = mapData.activeSiteBoundsM;
  const siteW = b.maxX - b.minX;
  const siteD = b.maxZ - b.minZ;
  const siteCenterX = (b.minX + b.maxX) * 0.5;
  const siteCenterZ = (b.minZ + b.maxZ) * 0.5;

  // Active 800m site perimeter box (cyan wireframe)
  const siteBox = new THREE.Mesh(
    new THREE.BoxGeometry(siteW, 3.0, siteD),
    new THREE.MeshBasicMaterial({ color: 0x00e5ff, wireframe: true }),
  );
  siteBox.position.set(siteCenterX, 1.5, siteCenterZ);
  siteBox.userData.skipOutline = true;
  group.add(siteBox);

  // Spawn marker ring (yellow)
  const spawnRing = new THREE.Mesh(
    new THREE.RingGeometry(0.8, 1.25, 24),
    new THREE.MeshBasicMaterial({ color: 0xffd60a, side: THREE.DoubleSide }),
  );
  spawnRing.rotation.x = -Math.PI / 2;
  spawnRing.position.set(mapData.spawnPoint.x, 0.05, mapData.spawnPoint.z);
  spawnRing.userData.skipOutline = true;
  group.add(spawnRing);

  // Collider boxes (red wireframe)
  const colMat = new THREE.MeshBasicMaterial({ color: 0xff3b30, wireframe: true });
  for (const col of mapData.colliders) {
    const cw = col.maxX - col.minX;
    const cd = col.maxZ - col.minZ;
    const box = new THREE.Mesh(new THREE.BoxGeometry(cw, 4.0, cd), colMat);
    box.position.set((col.minX + col.maxX) * 0.5, 2.0, (col.minZ + col.maxZ) * 0.5);
    box.userData.skipOutline = true;
    group.add(box);
  }

  return group;
}

/**
 * Loads a compiled PNG map (`content/maps/<id>/map.data.json` + `surface.png`) or falls
 * back to the procedural 200m test world when `mapId === "test-world"`.
 */
export async function loadWorldByMapId(mapId: MapId): Promise<ActiveWorld> {
  const entry = getMapCatalogEntry(mapId);
  if (!entry.dataPath) {
    return createTestWorld();
  }

  const res = await fetch(entry.dataPath);
  if (!res.ok) {
    throw new Error(`Failed to fetch map data at ${entry.dataPath}: ${res.status}`);
  }
  const mapData = (await res.json()) as CompiledMapData;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(ABETO_PALETTE.SKY_HORIZON);
  scene.fog = new THREE.Fog(ABETO_PALETTE.SKY_HORIZON, MASTERPLAN_FOG_NEAR_M, MASTERPLAN_FOG_FAR_M);

  const sky = createProceduralSky(MASTERPLAN_SKY_RADIUS_M);
  scene.add(sky.mesh);

  const hemiLight = new THREE.HemisphereLight(
    ABETO_PALETTE.HEMI_SKY,
    ABETO_PALETTE.HEMI_GROUND,
    0.76,
  );
  scene.add(hemiLight);

  const sunLight = new THREE.DirectionalLight(ABETO_PALETTE.SUN_LIGHT, 1.55);
  sunLight.position.set(28, 42, 22);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.bias = -0.0006;
  sunLight.shadow.normalBias = 0.06;
  const shadowRange = 48;
  sunLight.shadow.camera.left = -shadowRange;
  sunLight.shadow.camera.right = shadowRange;
  sunLight.shadow.camera.top = shadowRange;
  sunLight.shadow.camera.bottom = -shadowRange;
  sunLight.shadow.camera.near = 5;
  sunLight.shadow.camera.far = 160;
  scene.add(sunLight);
  scene.add(sunLight.target);

  const texLoader = new THREE.TextureLoader();
  const surfaceTex = await texLoader.loadAsync(mapData.surfaceTexturePath);
  surfaceTex.colorSpace = THREE.SRGBColorSpace;
  surfaceTex.anisotropy = 8;
  // NearestFilter on magFilter keeps orthogonal CAD boundaries 100% razor-sharp up close
  surfaceTex.magFilter = THREE.NearestFilter;
  surfaceTex.minFilter = THREE.LinearMipmapLinearFilter;

  const floorGeom = new THREE.PlaneGeometry(mapData.worldWidthM, mapData.worldDepthM);
  floorGeom.rotateX(-Math.PI / 2);
  const floorMat = new THREE.MeshToonMaterial({
    color: 0xffffff,
    map: surfaceTex,
    alphaTest: 0.5,
    gradientMap: getToonGradientMap(),
  });
  const floorMesh = new THREE.Mesh(floorGeom, floorMat);
  floorMesh.receiveShadow = true;
  floorMesh.userData.skipOutline = true;
  scene.add(floorMesh);

  const pavingOverlay = buildCloseUpPavingOverlay(mapData);
  if (pavingOverlay) {
    scene.add(pavingOverlay);
  }

  const debugGroup = buildMapDebugGroup(mapData);
  scene.add(debugGroup);

  const margin = MOVEMENT_CONFIG.CHARACTER_RADIUS_M + WORLD_CONFIG.BOUNDARY_MARGIN_M;
  const halfBoundX = Math.max(10, mapData.worldWidthM * 0.5 - margin);
  const halfBoundZ = Math.max(10, mapData.worldDepthM * 0.5 - margin);

  return {
    mapId: entry.id,
    mapLabel: entry.label,
    scene,
    colliders: mapData.colliders,
    sky,
    halfBoundX,
    halfBoundZ,
    spawnPoint: mapData.spawnPoint,
    getZoneLabelAt: (x: number, z: number) => sampleMapZoneLabelAt(mapData, x, z),
    constrainToSite: (prev, next) =>
      constrainPositionToMapSite(prev, next, mapData, MOVEMENT_CONFIG.CHARACTER_RADIUS_M),
    setDebugVisible: (visible: boolean) => {
      debugGroup.visible = visible;
    },
    updateSunFollow: (playerX: number, playerZ: number) => {
      sunLight.position.set(playerX + 28, 42, playerZ + 22);
      sunLight.target.position.set(playerX, 0, playerZ);
      sunLight.target.updateMatrixWorld();
      sky.mesh.position.set(playerX, 0, playerZ);
    },
  };
}
