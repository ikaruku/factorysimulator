"""
Stage 2A Map Builder (executed via headless Blender 4.2 Python + NumPy).

Reads `content/maps/<map-id>/source.png`, `legend.json`, and `map.config.json`, then:
1. Deskews the masterplan by `+8.55 deg` into its exact architectural orthogonal `(x, y)` grid.
2. Extracts the exact bounding rectangles `[x0, x1] x [y0, y1]` of every building lot, green grass
   frame, median grass island, internal road corridor, and the southern brown paving block plaza.
3. Constructs the final zone map purely from exact mathematical rectangles and straight lines
   inside the tightly-cropped green-bordered site mask (with exterior `VOID_CODE = 255` completely
   removed), guaranteeing 100% straight lines and perfect 90-degree rectangles everywhere.
"""

import argparse
import json
import math
import os
import sys
import bpy
import numpy as np

VOID_CODE = 255
EMPTY_LOT_CODE = 0
GRASS_CODE = 1
ASPHALT_CODE = 2
PAVING_CODE = 3


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser()
    parser.add_argument("--map-dir", required=True)
    parser.add_argument("--preview-dir", required=True)
    return parser.parse_args(argv)


def hex_to_rgb_float(hex_str):
    h = hex_str.lstrip("#")
    return np.array(
        [int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0],
        dtype=np.float32,
    )


def rotate_image_bilinear(rgba, angle_deg):
    """Rotates an HxWx4 float32 image around its center by `angle_deg`."""
    h, w, _ = rgba.shape
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    cx, cy = w * 0.5, h * 0.5

    yy, xx = np.meshgrid(
        np.arange(h, dtype=np.float32), np.arange(w, dtype=np.float32), indexing="ij"
    )
    dx = xx - cx
    dy = yy - cy

    src_x = cos_a * dx - sin_a * dy + cx
    src_y = sin_a * dx + cos_a * dy + cy

    x0 = np.floor(src_x).astype(np.int32)
    y0 = np.floor(src_y).astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1

    valid = (x0 >= 0) & (x1 < w) & (y0 >= 0) & (y1 < h)
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x1, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y1, 0, h - 1)

    wx = (src_x - x0)[:, :, None]
    wy = (src_y - y0)[:, :, None]

    c00 = rgba[y0c, x0c]
    c10 = rgba[y0c, x1c]
    c01 = rgba[y1c, x0c]
    c11 = rgba[y1c, x1c]

    top = c00 * (1.0 - wx) + c10 * wx
    bot = c01 * (1.0 - wx) + c11 * wx
    out = top * (1.0 - wy) + bot * wy
    out[~valid] = np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float32)
    return out


def rgb_to_hsv_np(rgb):
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    sat = np.where(maxc > 1e-6, delta / np.maximum(maxc, 1e-6), 0.0)
    val = maxc

    hue = np.zeros_like(maxc)
    mask = delta > 1e-6
    r_max = mask & (maxc == r)
    g_max = mask & (maxc == g)
    b_max = mask & (maxc == b)

    hue[r_max] = (60.0 * ((g[r_max] - b[r_max]) / delta[r_max])) % 360.0
    hue[g_max] = 60.0 * (((b[g_max] - r[g_max]) / delta[g_max]) + 2.0)
    hue[b_max] = 60.0 * (((r[b_max] - g[b_max]) / delta[b_max]) + 4.0)
    return hue, sat, val


def box_count_2d(mask, rx, ry):
    """Fast 2D box sum of a boolean mask using separable cumulative sums of radius (rx, ry)."""
    m = mask.astype(np.int32)
    pad_x = np.pad(m, ((0, 0), (rx + 1, rx)), mode="edge")
    cs_x = np.cumsum(pad_x, axis=1)
    h_sum = cs_x[:, 2 * rx + 1 :] - cs_x[:, : -(2 * rx + 1)]

    pad_y = np.pad(h_sum, ((ry + 1, ry), (0, 0)), mode="edge")
    cs_y = np.cumsum(pad_y, axis=0)
    return cs_y[2 * ry + 1 :, :] - cs_y[: -(2 * ry + 1), :]


def morph_close(mask, rx, ry):
    area = (2 * rx + 1) * (2 * ry + 1)
    dil = box_count_2d(mask, rx, ry) > 0
    return box_count_2d(dil, rx, ry) == area


def morph_open(mask, rx, ry):
    area = (2 * rx + 1) * (2 * ry + 1)
    ero = box_count_2d(mask, rx, ry) == area
    return box_count_2d(ero, rx, ry) > 0


def label_connected_components(mask):
    """Fast 4-connected component labeling in pure NumPy/Python."""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    current_label = 0
    comps = []
    for y in range(h):
        for x in range(w):
            if mask[y, x] and labels[y, x] == 0:
                current_label += 1
                stack = [(y, x)]
                labels[y, x] = current_label
                ys = []
                xs = []
                while stack:
                    cy, cx = stack.pop()
                    ys.append(cy)
                    xs.append(cx)
                    if cy > 0 and mask[cy - 1, cx] and labels[cy - 1, cx] == 0:
                        labels[cy - 1, cx] = current_label
                        stack.append((cy - 1, cx))
                    if cy + 1 < h and mask[cy + 1, cx] and labels[cy + 1, cx] == 0:
                        labels[cy + 1, cx] = current_label
                        stack.append((cy + 1, cx))
                    if cx > 0 and mask[cy, cx - 1] and labels[cy, cx - 1] == 0:
                        labels[cy, cx - 1] = current_label
                        stack.append((cy, cx - 1))
                    if cx + 1 < w and mask[cy, cx + 1] and labels[cy, cx + 1] == 0:
                        labels[cy, cx + 1] = current_label
                        stack.append((cy, cx + 1))
                comps.append((current_label, np.array(xs), np.array(ys)))
    return labels, comps


def fill_rect(grid, x0, x1, y0, y1, val, clip_mask=None):
    h, w = grid.shape
    cx0, cx1 = max(0, int(x0)), min(w, int(x1))
    cy0, cy1 = max(0, int(y0)), min(h, int(y1))
    if cx1 <= cx0 or cy1 <= cy0:
        return
    if clip_mask is not None:
        sub = grid[cy0:cy1, cx0:cx1]
        sub_m = clip_mask[cy0:cy1, cx0:cx1]
        sub[sub_m] = val
    else:
        grid[cy0:cy1, cx0:cx1] = val


def build_clean_architectural_grid(zone_grid):
    """
    Constructs a 100% rectilinear, razor-sharp architectural CAD grid from the deskewed
    masterplan classification:
    - Outer non-map canvas is completely removed (`VOID_CODE = 255`).
    - The active site is bounded by dead-straight vertical left/right walls, a clean orthogonal
      step between the upper wide block and lower stem, and a continuous green grass perimeter.
    - Every building lot (`EMPTY_LOT_CODE = 0`) and its surrounding green grass frame
      (`GRASS_CODE = 1`) is constructed as an exact mathematical rectangle `[x0, x1] x [y0, y1]`
      sitting on the continuous gray asphalt road network (`ASPHALT_CODE = 2`), with exact
      rectangular loading-bay corridors and concentric courtyard park rectangles.
    """
    h, w = zone_grid.shape
    out = zone_grid.copy()

    # 1. Heal 1-3 px black CAD lines inside colored areas
    for radius in (2, 3):
        area = (2 * radius + 1) ** 2
        c1 = box_count_2d(out == GRASS_CODE, radius, radius)
        c2 = box_count_2d(out == ASPHALT_CODE, radius, radius)
        c3 = box_count_2d(out == PAVING_CODE, radius, radius)
        colored_sum = c1 + c2 + c3
        best = np.where(
            (c2 >= c1) & (c2 >= c3),
            ASPHALT_CODE,
            np.where(c3 >= c1, PAVING_CODE, GRASS_CODE),
        )
        fill = (out == EMPTY_LOT_CODE) & (colored_sum >= int(area * 0.34))
        out[fill] = best[fill]

    pave_support = box_count_2d(out == PAVING_CODE, 6, 6)
    out[(out == PAVING_CODE) & (pave_support < 45)] = EMPTY_LOT_CODE

    for code, max_span in ((ASPHALT_CODE, 7), (PAVING_CODE, 7), (GRASS_CODE, 5)):
        for _ in range(2):
            l_only = np.zeros((h, w), dtype=bool)
            r_only = np.zeros((h, w), dtype=bool)
            u_only = np.zeros((h, w), dtype=bool)
            d_only = np.zeros((h, w), dtype=bool)
            for d in range(1, max_span + 1):
                l_only[:, d:] |= out[:, :-d] == code
                r_only[:, :-d] |= out[:, d:] == code
                u_only[d:, :] |= out[:-d, :] == code
                d_only[:-d, :] |= out[d:, :] == code
            bridge = (out == EMPTY_LOT_CODE) & ((l_only & r_only) | (u_only & d_only))
            out[bridge] = code

    # 2. Measure exact orthogonal site bounds
    colored = out > 0
    raw_min_x = np.full(h, w, dtype=np.int32)
    raw_max_x = np.full(h, -1, dtype=np.int32)
    valid_rows = []
    for y in range(60, h - 15):
        xs = np.where(colored[y])[0]
        if xs.size >= 10:
            raw_min_x[y] = xs[0]
            raw_max_x[y] = xs[-1]
            valid_rows.append(y)

    y_top, y_bot = valid_rows[0], valid_rows[-1]
    main_left_x = int(round(np.median([raw_min_x[y] for y in range(150, y_bot - 15) if raw_min_x[y] < w])))
    upper_right_x = int(round(np.median([raw_max_x[y] for y in range(140, 505) if raw_max_x[y] >= 0])))
    lower_right_x = int(round(np.median([raw_max_x[y] for y in range(545, y_bot - 25) if raw_max_x[y] >= 0])))
    step_y = 524

    site_mask = np.zeros((h, w), dtype=bool)
    for y in range(y_top, y_bot + 1):
        lx = main_left_x
        if y < 136:
            # Clean straight north property boundary slope
            t = (136.0 - y) / max(1.0, 136.0 - y_top)
            lx = int(round(main_left_x + t * (upper_right_x - 80 - main_left_x)))
        rx = upper_right_x if y <= step_y else lower_right_x
        if y > 938:
            # Clean southern property boundary along paving block plaza
            t_bot = (y - 938.0) / max(1.0, y_bot - 938.0)
            rx = int(round(lower_right_x - t_bot * (lower_right_x - (main_left_x + 48))))
        if rx > lx + 8:
            site_mask[y, lx : rx + 1] = True

    # 3. Initialize active site to Green Grass (`GRASS_CODE`), exterior to `VOID_CODE`
    final_grid = np.full((h, w), VOID_CODE, dtype=np.uint8)
    final_grid[site_mask] = GRASS_CODE

    # 4. Carve the main Gray Asphalt Road envelope inside the outer Green Grass perimeter!
    #    - Upper road envelope: x in [main_left_x + 8 .. upper_right_x - 28], y in [142 .. step_y - 8]
    #    - Top-north annex road envelope: x in [318 .. 568], y in [88 .. 145]
    #    - Lower stem road envelope: x in [main_left_x + 8 .. lower_right_x - 8], y in [step_y - 8 .. 948]
    road_env_x0 = main_left_x + 8
    upper_road_x1 = upper_right_x - 26
    lower_road_x1 = lower_right_x - 8

    fill_rect(final_grid, road_env_x0, upper_road_x1, 142, step_y - 6, ASPHALT_CODE, site_mask)
    fill_rect(final_grid, 316, 566, 86, 146, ASPHALT_CODE, site_mask)
    fill_rect(final_grid, road_env_x0, lower_road_x1, step_y - 12, 956, ASPHALT_CODE, site_mask)

    # 5. Extract every distinct white building lot (`EMPTY_LOT_CODE`) inside the road envelope
    #    and place BOTH its surrounding Green Grass Frame (`pad=5px`) AND its exact White Rectangle!
    road_interior = final_grid == ASPHALT_CODE
    raw_lots = (out == EMPTY_LOT_CODE) & road_interior
    lot_pre = morph_open(morph_close(raw_lots, 2, 2), 3, 3)
    labels, comps = label_connected_components(lot_pre)

    g_pad = 5
    courtyard_boxes = []

    for comp_id, xs, ys in comps:
        if xs.size < 85:
            continue
        x0, x1 = int(np.percentile(xs, 4)), int(np.percentile(xs, 96)) + 1
        y0, y1 = int(np.percentile(ys, 4)), int(np.percentile(ys, 96)) + 1
        bw, bh = x1 - x0, y1 - y0
        if bw < 10 or bh < 10:
            continue

        # Lower-middle courtyard garden block (y in [675..782], x in [185..315])
        if 675 <= y0 <= 775 and 685 <= y1 <= 782 and 185 <= x0 <= 315 and x1 <= 320:
            courtyard_boxes.append((x0, x1, y0, y1))
            continue

        # Draw exact rectangular Green Grass Frame around the lot, then exact White Lot Rectangle!
        fill_rect(final_grid, x0 - g_pad, x1 + g_pad, y0 - g_pad, y1 + g_pad, GRASS_CODE, site_mask)
        fill_rect(final_grid, x0, x1, y0, y1, EMPTY_LOT_CODE, site_mask)

        # If this is the large upper-left 3-wing E-building (y0 < 185 and y1 > 295 and bw > 140),
        # carve its 2 exact horizontal Yellow Road + Green Grass loading-bay corridors!
        if y0 < 185 and y1 > 295 and bw > 140:
            for cy in (int(y0 + bh * 0.33), int(y0 + bh * 0.67)):
                # Loading bay corridor starting from x0 + 38 out to x1 + g_pad
                fill_rect(final_grid, x0 + 36, x1 + g_pad, cy - 11, cy + 11, GRASS_CODE, site_mask)
                fill_rect(final_grid, x0 + 40, x1 + g_pad, cy - 7, cy + 7, ASPHALT_CODE, site_mask)

        # If this is the middle-left 2-wing H-building (395 < y0 < 435 and y1 > 490 and bw > 140),
        # carve its central horizontal loading-bay road + grass corridor!
        elif 395 <= y0 <= 435 and y1 >= 485 and bw > 140:
            cy = (y0 + y1) // 2
            fill_rect(final_grid, x0 + 42, x1 + g_pad, cy - 11, cy + 11, GRASS_CODE, site_mask)
            fill_rect(final_grid, x0 + 46, x1 + g_pad, cy - 7, cy + 7, ASPHALT_CODE, site_mask)

        # If this is the upper-right paired block (y0 < 185 and x0 > 460 and bw > 75),
        # carve its vertical central loading-bay road + grass corridor!
        elif y0 < 185 and x0 > 460 and bw > 75:
            cx = (x0 + x1) // 2
            fill_rect(final_grid, cx - 11, cx + 11, y0 - g_pad, y1 + g_pad, GRASS_CODE, site_mask)
            fill_rect(final_grid, cx - 7, cx + 7, y0 - g_pad, y1 + g_pad, ASPHALT_CODE, site_mask)

    # 6. Reconstruct the lower-middle courtyard block as 4 exact concentric rectangles!
    if courtyard_boxes:
        cx0 = min(b[0] for b in courtyard_boxes)
        cx1 = max(b[1] for b in courtyard_boxes)
        cy0 = min(b[2] for b in courtyard_boxes)
        cy1 = max(b[3] for b in courtyard_boxes)
        fill_rect(final_grid, cx0 - g_pad, cx1 + g_pad, cy0 - g_pad, cy1 + g_pad, GRASS_CODE, site_mask)
        fill_rect(final_grid, cx0, cx1, cy0, cy1, EMPTY_LOT_CODE, site_mask)
        fill_rect(final_grid, cx0 + 13, cx1 - 13, cy0 + 12, cy1 - 12, GRASS_CODE, site_mask)
        fill_rect(final_grid, cx0 + 25, cx1 - 25, cy0 + 22, cy1 - 22, EMPTY_LOT_CODE, site_mask)

    # 7. Place exact rectangular Green Grass Median Islands along the left road avenue
    #    (separating the outer left Cyan lane from the inner Blue/Pink avenue!)
    med_x0 = road_env_x0 + 11
    med_x1 = med_x0 + 12
    for my0, my1 in (
        (154, 330),
        (344, 396),
        (526, 566),
        (578, 678),
        (694, 772),
        (792, 826),
        (842, 898),
    ):
        fill_rect(final_grid, med_x0, med_x1, my0, my1, GRASS_CODE, site_mask)

    # 8. Place exact rectangular Brown Paving Block Plaza at the south entrance (`PAVING_CODE`)
    raw_pave = (out == PAVING_CODE) & site_mask
    _, pave_comps = label_connected_components(morph_close(raw_pave, 4, 4))
    for _, pxs, pys in pave_comps:
        if pxs.size >= 200:
            px0, px1 = int(np.percentile(pxs, 3)), int(np.percentile(pxs, 97)) + 1
            py0, py1 = int(np.percentile(pys, 3)), int(np.percentile(pys, 97)) + 1
            fill_rect(final_grid, px0 - 3, px1 + 3, py0 - 3, py1 + 3, GRASS_CODE, site_mask)
            fill_rect(final_grid, px0, px1, py0, py1, PAVING_CODE, site_mask)

    # 9. Guarantee continuous 6px outer Green Grass perimeter around the entire site
    strict_inner = box_count_2d(site_mask, 6, 6) == 169
    final_grid[site_mask & (~strict_inner)] = GRASS_CODE

    return final_grid, site_mask


def render_abeto_surface_image(zone_grid, legend, upscale=2):
    """
    Renders a crisp Abeto-style 2x upscaled surface PNG with transparent (alpha=0) exterior
    and razor-straight 2px dark outlines between orthogonal zones.
    """
    h, w = zone_grid.shape
    uh, uw = h * upscale, w * upscale

    up_zones = np.repeat(np.repeat(zone_grid, upscale, axis=0), upscale, axis=1)
    valid_mask = up_zones != VOID_CODE

    zones_by_code = {z["code"]: z for z in legend["zones"]}
    col_lot = hex_to_rgb_float("#EEF1EA")
    col_grass = hex_to_rgb_float(zones_by_code[GRASS_CODE]["displayHex"])
    col_grass_acc = hex_to_rgb_float(zones_by_code[GRASS_CODE]["accentHex"])
    col_asphalt = hex_to_rgb_float(zones_by_code[ASPHALT_CODE]["displayHex"])
    col_pave_a = hex_to_rgb_float(zones_by_code[PAVING_CODE]["displayHex"])
    col_pave_b = hex_to_rgb_float(zones_by_code[PAVING_CODE]["accentHex"])
    col_mortar = hex_to_rgb_float(zones_by_code[PAVING_CODE]["mortarHex"])
    col_border = hex_to_rgb_float("#20282E")

    yy, xx = np.meshgrid(np.arange(uh), np.arange(uw), indexing="ij")
    out_rgb = np.broadcast_to(col_lot, (uh, uw, 3)).copy()

    # 1. Grass
    grass_mask = up_zones == GRASS_CODE
    grass_tuft = (((xx // 8) * 17 + (yy // 8) * 31) % 13 == 0) & (((xx % 8) < 3) & ((yy % 8) < 3))
    grass_col = np.where(grass_tuft[:, :, None], col_grass_acc, col_grass)
    out_rgb = np.where(grass_mask[:, :, None], grass_col, out_rgb)

    # 2. Asphalt Road
    road_mask = up_zones == ASPHALT_CODE
    out_rgb = np.where(road_mask[:, :, None], col_asphalt, out_rgb)

    # 3. Paving Block Road
    pave_mask = up_zones == PAVING_CODE
    brick_h, brick_w = 4, 8
    row_idx = yy // brick_h
    stagger_x = xx + (row_idx % 2) * (brick_w // 2)
    col_idx = stagger_x // brick_w
    is_mortar = ((yy % brick_h) == 0) | ((stagger_x % brick_w) == 0)
    is_alt_brick = ((row_idx + col_idx) % 2) == 0
    pave_col = np.where(
        is_mortar[:, :, None],
        col_mortar,
        np.where(is_alt_brick[:, :, None], col_pave_a, col_pave_b),
    )
    out_rgb = np.where(pave_mask[:, :, None], pave_col, out_rgb)

    # 4. Crisp 2px Abeto ink border along straight zone boundaries
    edge = np.zeros_like(up_zones, dtype=bool)
    edge[1:, :] |= up_zones[1:, :] != up_zones[:-1, :]
    edge[:-1, :] |= up_zones[:-1, :] != up_zones[1:, :]
    edge[:, 1:] |= up_zones[:, 1:] != up_zones[:, :-1]
    edge[:, :-1] |= up_zones[:, :-1] != up_zones[:, 1:]
    border_mask = edge & valid_mask
    out_rgb = np.where(border_mask[:, :, None], col_border, out_rgb)

    rgba = np.zeros((uh, uw, 4), dtype=np.float32)
    rgba[:, :, :3] = out_rgb
    rgba[:, :, 3] = np.where(valid_mask, 1.0, 0.0)
    return rgba


def render_editable_flat_png(zone_grid, legend, upscale=2):
    """
    Renders a pure flat-color PNG (zero outlines, zero dots, zero brick lines)
    ideal for direct editing in Paint/Photoshop/Figma.
    """
    up_zones = np.repeat(np.repeat(zone_grid, upscale, axis=0), upscale, axis=1)
    uh, uw = up_zones.shape
    valid_mask = up_zones != VOID_CODE

    zones_by_code = {z["code"]: z for z in legend["zones"]}
    col_lot = hex_to_rgb_float("#FFFFFF")
    col_grass = hex_to_rgb_float(zones_by_code[GRASS_CODE]["displayHex"])
    col_asphalt = hex_to_rgb_float(zones_by_code[ASPHALT_CODE]["displayHex"])
    col_pave = hex_to_rgb_float(zones_by_code[PAVING_CODE]["displayHex"])

    out_rgb = np.broadcast_to(col_lot, (uh, uw, 3)).copy()
    out_rgb = np.where((up_zones == GRASS_CODE)[:, :, None], col_grass, out_rgb)
    out_rgb = np.where((up_zones == ASPHALT_CODE)[:, :, None], col_asphalt, out_rgb)
    out_rgb = np.where((up_zones == PAVING_CODE)[:, :, None], col_pave, out_rgb)

    rgba = np.zeros((uh, uw, 4), dtype=np.float32)
    rgba[:, :, :3] = out_rgb
    rgba[:, :, 3] = np.where(valid_mask, 1.0, 0.0)
    return rgba


def save_rgba_png(filepath, rgba_top_down):
    uh, uw, _ = rgba_top_down.shape
    flipped = np.flipud(rgba_top_down).astype(np.float32)
    img = bpy.data.images.new("OutSurface", width=uw, height=uh, alpha=True)
    img.pixels.foreach_set(flipped.ravel())
    img.filepath_raw = filepath
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def main():
    args = parse_args()
    map_dir = os.path.abspath(args.map_dir)
    preview_dir = os.path.abspath(args.preview_dir)
    os.makedirs(preview_dir, exist_ok=True)

    src_png = os.path.join(map_dir, "source.png")
    legend_path = os.path.join(map_dir, "legend.json")
    config_path = os.path.join(map_dir, "map.config.json")

    with open(legend_path, "r", encoding="utf-8") as f:
        legend = json.load(f)
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    src_img = bpy.data.images.load(src_png)
    w, h = src_img.size[0], src_img.size[1]
    raw = np.flipud(np.array(src_img.pixels[:], dtype=np.float32).reshape((h, w, 4)))
    bpy.data.images.remove(src_img)

    deskew_deg = float(config.get("deskewAngleDeg", 8.55))
    rgba = rotate_image_bilinear(raw, deskew_deg)

    hue, sat, val = rgb_to_hsv_np(rgba[:, :, :3])
    zone_grid = np.zeros((h, w), dtype=np.uint8)

    for zone in legend["zones"]:
        code = int(zone["code"])
        z_mask = np.zeros((h, w), dtype=bool)
        for rule in zone["hsvRules"]:
            h_min, h_max = rule["hueDeg"]
            s_min = rule["minSaturation"]
            v_min, v_max = rule["valueRange"]
            m = (hue >= h_min) & (hue <= h_max) & (sat >= s_min) & (val >= v_min) & (val <= v_max)
            z_mask |= m
        zone_grid[z_mask] = code

    regularized_grid, site_mask = build_clean_architectural_grid(zone_grid)

    sy, sx = np.where(site_mask)
    min_px_x, max_px_x = int(np.min(sx)), int(np.max(sx))
    min_px_y, max_px_y = int(np.min(sy)), int(np.max(sy))

    cropped_grid = regularized_grid[min_px_y : max_px_y + 1, min_px_x : max_px_x + 1]
    crop_h, crop_w = cropped_grid.shape

    ref_span_m = float(config.get("referenceLongestSpanM", 800.0))
    meters_per_pixel = ref_span_m / float(crop_h)

    world_width_m = round(crop_w * meters_per_pixel, 3)
    world_depth_m = round(crop_h * meters_per_pixel, 3)

    py, px = np.where(cropped_grid == PAVING_CODE)
    if px.size > 0:
        spawn_px_x = float(np.median(px))
        spawn_px_y = float(np.median(py))
    else:
        spawn_px_x = crop_w * 0.5
        spawn_px_y = crop_h * 0.9

    spawn_wx = round((spawn_px_x - crop_w * 0.5) * meters_per_pixel, 3)
    spawn_wz = round((spawn_px_y - crop_h * 0.5) * meters_per_pixel, 3)

    upscale = int(config.get("textureUpscaleFactor", 2))
    while max(crop_w * upscale, crop_h * upscale) > 2048 and upscale > 1:
        upscale -= 1

    surface_rgba = render_abeto_surface_image(cropped_grid, legend, upscale=upscale)
    surface_out = os.path.join(map_dir, "surface.png")
    preview_out = os.path.join(preview_dir, "surface_preview.png")
    editable_out = os.path.join(preview_dir, "editable_flat.png")
    save_rgba_png(surface_out, surface_rgba)
    save_rgba_png(preview_out, surface_rgba)
    save_rgba_png(editable_out, render_editable_flat_png(cropped_grid, legend, upscale=upscale))

    z_y0, z_y1 = int(crop_h * 0.60 * upscale), int(crop_h * 0.94 * upscale)
    z_x0, z_x1 = 0, int(crop_w * 0.54 * upscale)
    detail_rgba = surface_rgba[z_y0:z_y1, z_x0:z_x1]
    save_rgba_png(os.path.join(preview_dir, "detail_preview.png"), detail_rgba)

    ds = int(config.get("zoneGridDownsample", 2))
    ds_grid = cropped_grid[::ds, ::ds]
    ds_h, ds_w = ds_grid.shape
    zone_rows_rle = [
        "".join("9" if int(v) == VOID_CODE else str(int(v)) for v in row) for row in ds_grid
    ]

    valid_px = float(np.sum(cropped_grid != VOID_CODE))
    stats = {
        "grassPct": round(float(np.sum(cropped_grid == GRASS_CODE)) * 100.0 / valid_px, 2),
        "asphaltRoadPct": round(float(np.sum(cropped_grid == ASPHALT_CODE)) * 100.0 / valid_px, 2),
        "pavingRoadPct": round(float(np.sum(cropped_grid == PAVING_CODE)) * 100.0 / valid_px, 2),
        "emptyLotPct": round(float(np.sum(cropped_grid == EMPTY_LOT_CODE)) * 100.0 / valid_px, 2),
    }

    map_data = {
        "id": config["id"],
        "name": config["name"],
        "version": 2,
        "imageWidthPx": crop_w,
        "imageHeightPx": crop_h,
        "referencePersonHeightM": float(config.get("referencePersonHeightM", 1.5)),
        "metersPerPixel": round(meters_per_pixel, 6),
        "worldWidthM": world_width_m,
        "worldDepthM": world_depth_m,
        "activeSiteBoundsM": {
            "minX": round(-world_width_m * 0.5, 2),
            "maxX": round(world_width_m * 0.5, 2),
            "minZ": round(-world_depth_m * 0.5, 2),
            "maxZ": round(world_depth_m * 0.5, 2),
            "widthM": round(world_width_m, 2),
            "depthM": round(world_depth_m, 2),
        },
        "spawnPoint": {
            "x": spawn_wx,
            "z": spawn_wz,
            "yawRad": 0.0,
        },
        "surfaceTexturePath": f"/content/maps/{config['id']}/surface.png",
        "zoneGrid": {
            "cols": ds_w,
            "rows": ds_h,
            "rowsData": zone_rows_rle,
        },
        "colliders": [],
        "coverageStats": stats,
    }

    data_out = os.path.join(map_dir, "map.data.json")
    with open(data_out, "w", encoding="utf-8") as f:
        json.dump(map_data, f, indent=2)

    print(
        f"[map-builder] Built deskewed & regularized '{config['id']}' "
        f"({world_width_m}m x {world_depth_m}m, stats={stats})"
    )


if __name__ == "__main__":
    main()
