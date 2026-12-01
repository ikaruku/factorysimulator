import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ensureBlender } from "../asset-pipeline/ensure-blender.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../..");
const SCRIPT_PATH = path.join(__dirname, "build_map.py");
const MAPS_ROOT = path.join(REPO_ROOT, "content", "maps");
const PREVIEW_ROOT = path.join(REPO_ROOT, "tools", ".cache", "previews", "maps");

const requestedMapId = process.argv[2];
const mapIds = requestedMapId
  ? [requestedMapId]
  : fs
      .readdirSync(MAPS_ROOT, { withFileTypes: true })
      .filter((d) => d.isDirectory() && fs.existsSync(path.join(MAPS_ROOT, d.name, "source.png")))
      .map((d) => d.name);

if (mapIds.length === 0) {
  throw new Error(`No map folders containing source.png found in ${MAPS_ROOT}`);
}

const blenderExe = ensureBlender();

for (const mapId of mapIds) {
  const mapDir = path.join(MAPS_ROOT, mapId);
  const previewDir = path.join(PREVIEW_ROOT, mapId);
  if (fs.existsSync(previewDir)) {
    fs.rmSync(previewDir, { recursive: true, force: true });
  }
  fs.mkdirSync(previewDir, { recursive: true });

  console.log(`[map-builder] Building map '${mapId}'...`);
  execFileSync(
    blenderExe,
    [
      "--background",
      "--factory-startup",
      "--python-exit-code",
      "1",
      "--python",
      SCRIPT_PATH,
      "--",
      "--map-dir",
      mapDir,
      "--preview-dir",
      previewDir,
    ],
    { stdio: "inherit" },
  );
}
