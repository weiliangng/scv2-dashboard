import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps


ROOT = Path(__file__).resolve().parents[1]


def generate_hud_wiring_layer(
    assets_dir: str | Path = ROOT / "scripts" / "wiring_assets",
    out_path: str | Path = ROOT / "assets" / "system-wiring.png",
):
    assets = Path(assets_dir)

    im_pcb_t = Image.open(assets / "SMT2611195641_T.png").convert("RGBA")
    im_cap_b_raw = Image.open(assets / "SMT2611050081_B_cropped_transparent.png").convert("RGBA")
    im_m3508_raw = Image.open(assets / "M3508_P19_motor_transparent.png").convert("RGBA")
    im_m600_raw = Image.open(assets / "M600_battery_transparent.png").convert("RGBA")

    xt30_male_head = Image.open(assets / "xt30_male_head_easyeda.png").convert("RGBA")
    xt30_female_head = Image.open(assets / "xt30_female_head_easyeda.png").convert("RGBA")

    im_cap_b = im_cap_b_raw.rotate(-90, expand=True)

    # Erase EasyEDA watermarks from PCB U1, Cap Bank XT30, and xt30_male_head
    def clean_yellow_watermark(arr, x0, x1, y0, y1, ref_slice, axis=0):
        sub = arr[y0:y1, x0:x1]
        dark = (sub[:, :, 3] > 180) & ((sub[:, :, 0] < 220) | (sub[:, :, 1] < 200))
        if axis == 0:
            ref = np.median(arr[ref_slice[0]:ref_slice[1], x0:x1], axis=0).astype(np.uint8)
            for dy in range(y1 - y0):
                mask = dark[dy]
                sub[dy, mask] = ref[mask]
        else:
            ref = np.median(arr[y0:y1, ref_slice[0]:ref_slice[1]], axis=1).astype(np.uint8)
            for dx in range(x1 - x0):
                mask = dark[:, dx]
                sub[mask, dx] = ref[mask]

    arr_pcb = np.array(im_pcb_t)
    clean_yellow_watermark(arr_pcb, 3600, 3715, 740, 970, (705, 730), axis=0)
    im_pcb_t = Image.fromarray(arr_pcb, mode="RGBA")

    arr_cap = np.array(im_cap_b)
    clean_yellow_watermark(arr_cap, 245, 370, 1350, 1585, (1315, 1340), axis=0)
    im_cap_b = Image.fromarray(arr_cap, mode="RGBA")

    arr_xm = np.array(xt30_male_head)
    clean_yellow_watermark(arr_xm, 85, 310, 260, 380, (40, 75), axis=1)
    xt30_male_head = Image.fromarray(arr_xm, mode="RGBA")

    arr_m3 = np.array(im_m3508_raw)
    for y in range(555, 905):
        x_edge = int(round(648.5 - (y - 560) * (4.0 / 330.0)))
        arr_m3[y, x_edge - 3 : x_edge + 2] = arr_m3[552, 645:650]
        arr_m3[y, x_edge + 2 :] = [0, 0, 0, 0]

    r3 = arr_m3[:, :, 0].astype(np.float32)
    g3 = arr_m3[:, :, 1].astype(np.float32)
    b3 = arr_m3[:, :, 2].astype(np.float32)
    a3 = arr_m3[:, :, 3]

    warm_mask = (a3 > 20) & ((r3 - b3) > 12.0)
    lum3 = 0.299 * r3 + 0.587 * g3 + 0.114 * b3
    dark_val = np.clip(lum3 * 0.34 + 6.0, 10.0, 62.0)
    arr_m3[warm_mask, 0] = dark_val[warm_mask].astype(np.uint8)
    arr_m3[warm_mask, 1] = (dark_val[warm_mask] * 1.02).clip(0, 255).astype(np.uint8)
    arr_m3[warm_mask, 2] = (dark_val[warm_mask] * 1.08).clip(0, 255).astype(np.uint8)
    im_m3508 = Image.fromarray(arr_m3[:, :680, :], mode="RGBA")

    im_m600_mir = ImageOps.mirror(im_m600_raw)
    arr_m6 = np.array(im_m600_mir)
    r6 = arr_m6[:, :, 0].astype(np.float32)
    g6 = arr_m6[:, :, 1].astype(np.float32)
    b6 = arr_m6[:, :, 2].astype(np.float32)
    a6 = arr_m6[:, :, 3]

    led_mask = (a6 > 20) & ((g6 - r6) > 18.0) & ((g6 - b6) > 18.0)
    casing_mask = (a6 > 20) & (~led_mask)
    lum6 = 0.299 * r6 + 0.587 * g6 + 0.114 * b6
    norm6 = np.clip(lum6 / 255.0, 0.0, 1.0)
    new_lum6 = 10.0 + 64.0 * (norm6 ** 1.65)
    arr_m6[casing_mask, 0] = new_lum6[casing_mask].astype(np.uint8)
    arr_m6[casing_mask, 1] = (new_lum6[casing_mask] * 1.03).clip(0, 255).astype(np.uint8)
    arr_m6[casing_mask, 2] = (new_lum6[casing_mask] * 1.09).clip(0, 255).astype(np.uint8)
    im_m600 = Image.fromarray(arr_m6, mode="RGBA")

    W, H = 3120, 1400
    SS = 2
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    def prepare_sprite(asset_im, x, y, target_w=None, target_h=None):
        ow, oh = asset_im.size
        scale = (target_w / ow) if target_w else ((target_h / oh) if target_h else 1.0)
        nw, nh = round(ow * scale), round(oh * scale)
        resized = asset_im.resize((nw, nh), Image.Resampling.LANCZOS)
        alpha = resized.split()[3]
        sh = Image.new("RGBA", (nw + 28, nh + 28), (0, 0, 0, 0))
        sh.paste((5, 8, 14, 255), (14, 18), alpha.point(lambda p: int(p * 0.45)))
        sh_blur = sh.filter(ImageFilter.GaussianBlur(9))
        return resized, sh_blur, (round(x), round(y)), (round(x - 14), round(y - 10)), scale

    def composite_sprite(base_img, sprite_tuple):
        resized, sh_blur, pos_xy, sh_xy, _ = sprite_tuple
        base_img.alpha_composite(sh_blur, sh_xy)
        base_img.alpha_composite(resized, pos_xy)

    pcb_x, pcb_y = 40, 45
    sp_pcb = prepare_sprite(im_pcb_t, pcb_x, pcb_y, target_w=1280)
    s_t = sp_pcb[4]

    pt_cn1_shoulder = (pcb_x + 3750.0 * s_t, pcb_y + 311.5 * s_t)
    pt_u1_shoulder = (pcb_x + 3750.0 * s_t, pcb_y + 857.0 * s_t)
    pt_cn2_shoulder = (pcb_x + 3750.0 * s_t, pcb_y + 1402.0 * s_t)

    # Group 1 left: Supercap Bank (y = 42..582, center y = 312)
    bank_x, bank_y = 1695, 42
    sp_bank = prepare_sprite(im_cap_b, bank_x, bank_y, target_h=540)
    s_b = sp_bank[4]
    pt_bank_shoulder = (bank_x + 222.0 * s_b, bank_y + 1467.0 * s_b)

    # Group 3 top: M3508 Motor horizontally centered at x = 2870 (w = 287 -> x = 2727)
    m3_x, m3_y = 2727, 50
    sp_motor = prepare_sprite(im_m3508, m3_x, m3_y, target_h=620)
    s_m3 = sp_motor[4]
    pt_motor_side_pos = (m3_x + 42 * s_m3, m3_y + 1065 * s_m3)
    pt_motor_side_neg = (m3_x + 42 * s_m3, m3_y + 1105 * s_m3)

    # Group 2 left: M600 Battery (y = 770..1335, center y = 1052)
    bat_x, bat_y = 1715, 770
    sp_bat = prepare_sprite(im_m600, bat_x, bat_y, target_h=565)
    s_m6 = sp_bat[4]
    pt_bat_overhang_pos = (bat_x + 145 * s_m6, bat_y + 556 * s_m6)
    pt_bat_overhang_neg = (bat_x + 165 * s_m6, bat_y + 586 * s_m6)

    composite_sprite(canvas, sp_pcb)
    composite_sprite(canvas, sp_bank)

    wire_ss = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    wdraw = ImageDraw.Draw(wire_ss, "RGBA")
    xt30_male_layers = []
    xt30_female_layers = []

    def transform_pt(lx, ly, cx, cy, angle, scale):
        rad = math.radians(angle)
        sx, sy = lx * scale, ly * scale
        return (cx + sx * math.cos(rad) - sy * math.sin(rad), cy + sx * math.sin(rad) + sy * math.cos(rad))

    def transform_dir(ldx, ldy, angle):
        rad = math.radians(angle)
        return (ldx * math.cos(rad) - ldy * math.sin(rad), ldx * math.sin(rad) + ldy * math.cos(rad))

    def cubic_bezier(p0, c0, c1, p1, steps=420):
        return [
            (
                ((1 - t) ** 3) * p0[0] + 3 * ((1 - t) ** 2) * t * c0[0] + 3 * (1 - t) * (t ** 2) * c1[0] + (t ** 3) * p1[0],
                ((1 - t) ** 3) * p0[1] + 3 * ((1 - t) ** 2) * t * c0[1] + 3 * (1 - t) * (t ** 2) * c1[1] + (t ** 3) * p1[1],
            )
            for i in range(steps + 1)
            for t in [i / steps]
        ]

    def multi_bezier(nodes, steps_per_seg=340):
        pts = []
        for i in range(len(nodes) - 1):
            p0, _, d0_out, h0 = nodes[i]
            p1, d1_in, _, h1 = nodes[i + 1]
            seg = cubic_bezier(
                p0,
                (p0[0] + d0_out[0] * h0, p0[1] + d0_out[1] * h0),
                (p1[0] - d1_in[0] * h1, p1[1] - d1_in[1] * h1),
                p1,
                steps=steps_per_seg,
            )
            pts.extend(seg[1:] if i > 0 else seg)
        return pts

    def draw_ribbon(draw, pts, width, rgba):
        r = width / 2.0
        if len(pts) >= 2:
            draw.line(pts, fill=rgba, width=max(1, round(width)))
        for px, py in pts[::2]:
            draw.ellipse([px - r, py - r, px + r, py + r], fill=rgba)

    def draw_wire_strand(pts, gauge, c_border, c_core, c_hi):
        pts_ss = [(x * SS, y * SS) for x, y in pts]
        draw_ribbon(wdraw, pts_ss, (gauge + 5.0) * SS, c_border)
        draw_ribbon(wdraw, pts_ss, gauge * SS, c_core)
        draw_ribbon(wdraw, pts_ss, (gauge * 0.24) * SS, c_hi)

    def build_mated_easyeda_xt30(kind, shoulder_x, shoulder_y, angle, scale, flip_polarity=False):
        head_im = xt30_male_head if kind == "male" else xt30_female_head
        hw, hh = head_im.size
        seam_ly = 235.0 if kind == "male" else 0.0
        dir_x, dir_y = transform_dir(0.0, 1.0, angle)
        cx = shoulder_x - dir_x * (seam_ly * scale)
        cy = shoulder_y - dir_y * (seam_ly * scale)

        pin_offset = 88.0
        hs_len1, hs_len2 = 82.0, 90.0
        total_hs = hs_len1 + hs_len2 - 8.0
        pol = -1.0 if flip_polarity else 1.0

        for side, base_col in [
            (-pol, (32, 34, 42, 255)),
            (pol, (214, 42, 42, 255)),
        ]:
            px = side * pin_offset
            p0 = tuple(v * SS for v in transform_pt(px, hh - 4, cx, cy, angle, scale))
            pm = tuple(v * SS for v in transform_pt(px, hh + hs_len1 - 6, cx, cy, angle, scale))
            p1 = tuple(v * SS for v in transform_pt(px, hh + total_hs, cx, cy, angle, scale))
            draw_ribbon(wdraw, [p0, pm], 64.0 * scale * SS, (12, 14, 18, 255))
            draw_ribbon(wdraw, [p0, pm], 58.0 * scale * SS, base_col)
            draw_ribbon(wdraw, [pm, p1], 56.0 * scale * SS, (12, 14, 18, 255))
            draw_ribbon(wdraw, [pm, p1], 50.0 * scale * SS, base_col)

        sw, sh = round(hw * scale), round(hh * scale)
        head_scaled = head_im.resize((sw, sh), Image.Resampling.LANCZOS)
        pad = max(sw, sh) + 20
        tmp = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
        tmp.paste(head_scaled, (pad - sw // 2, pad))
        head_layer = tmp.rotate(-angle, resample=Image.Resampling.BICUBIC, center=(pad, pad))
        item = (head_layer, (round(cx - pad), round(cy - pad)))
        if kind == "male":
            xt30_male_layers.append(item)
        else:
            xt30_female_layers.append(item)

        return {
            "neg_pt": transform_pt(-pol * pin_offset, hh + total_hs - 4, cx, cy, angle, scale),
            "pos_pt": transform_pt(pol * pin_offset, hh + total_hs - 4, cx, cy, angle, scale),
        }

    c_cn1 = build_mated_easyeda_xt30("male", pt_cn1_shoulder[0], pt_cn1_shoulder[1], angle=-90, scale=(376.0 / 389.0) * s_t, flip_polarity=False)
    c_bnk = build_mated_easyeda_xt30("female", pt_bank_shoulder[0], pt_bank_shoulder[1], angle=90, scale=(373.0 / 390.0) * s_b, flip_polarity=True)
    c_u1 = build_mated_easyeda_xt30("female", pt_u1_shoulder[0], pt_u1_shoulder[1], angle=-90, scale=(373.0 / 390.0) * s_t, flip_polarity=False)
    c_cn2 = build_mated_easyeda_xt30("male", pt_cn2_shoulder[0], pt_cn2_shoulder[1], angle=-90, scale=(375.0 / 389.0) * s_t, flip_polarity=False)

    # A. CAP (CN1) <-> Supercap Bank
    for key, cb, cc, ch in [
        ("neg_pt", (10, 12, 16, 255), (34, 37, 46, 255), (112, 118, 134, 175)),
        ("pos_pt", (95, 14, 14, 255), (220, 42, 42, 255), (255, 148, 148, 180)),
    ]:
        p0, p1 = c_cn1[key], c_bnk[key]
        h = abs(p1[0] - p0[0]) * 0.48
        pts = cubic_bezier(p0, (p0[0] + h, p0[1]), (p1[0] - h, p1[1]), p1, steps=400)
        draw_wire_strand(pts, gauge=15.0, c_border=cb, c_core=cc, c_hi=ch)

    # B. LOAD (U1) -> M3508 Motor centered at y=675 (exact midpoint between Group 1 y=605 and Group 2 y=745)
    for key, end_pt, y_corridor, x_rise, cb, cc, ch in [
        ("pos_pt", pt_motor_side_pos, 666, 2612, (95, 14, 14, 255), (220, 42, 42, 255), (255, 148, 148, 180)),
        ("neg_pt", pt_motor_side_neg, 684, 2630, (10, 12, 16, 255), (34, 37, 46, 255), (112, 118, 134, 175)),
    ]:
        p0, p1 = c_u1[key], end_pt
        pts = multi_bezier([
            (p0, (1, 0), (1, 0), 120),
            ((1750, y_corridor), (1, 0), (1, 0), 120),
            ((2520, y_corridor), (1, 0), (1, 0), 45),
            ((x_rise, (y_corridor + p1[1]) * 0.5), (0, -1), (0, -1), 40),
            (p1, (1, 0), (1, 0), 45),
        ])
        draw_wire_strand(pts, gauge=14.5, c_border=cb, c_core=cc, c_hi=ch)

    # C. BUS (CN2) <-> M600 Battery
    for key, end_pt, off, cb, cc, ch in [
        ("pos_pt", pt_bat_overhang_pos, 13, (95, 14, 14, 255), (220, 42, 42, 255), (255, 148, 148, 180)),
        ("neg_pt", pt_bat_overhang_neg, -13, (10, 12, 16, 255), (34, 37, 46, 255), (112, 118, 134, 175)),
    ]:
        p0, p1 = c_cn2[key], end_pt
        pts = multi_bezier([
            (p0, (1, 0), (1, 0), 110),
            ((1540 + off, 765), (0.48, 0.88), (0.52, 0.85), 120),
            (p1, (0.94, 0.34), (0.94, 0.34), 100),
        ])
        draw_wire_strand(pts, gauge=16.0, c_border=cb, c_core=cc, c_hi=ch)

    canvas.alpha_composite(wire_ss.resize((W, H), Image.Resampling.LANCZOS), (0, 0))
    for head_layer, paste_xy in xt30_male_layers:
        canvas.alpha_composite(head_layer, dest=paste_xy)
    for head_layer, paste_xy in xt30_female_layers:
        canvas.alpha_composite(head_layer, dest=paste_xy)

    cn1_crop = (round(pcb_x + 3395 * s_t), round(pcb_y + 120 * s_t), round(pcb_x + 3752 * s_t), round(pcb_y + 502 * s_t))
    canvas.alpha_composite(sp_pcb[0].crop((cn1_crop[0] - pcb_x, cn1_crop[1] - pcb_y, cn1_crop[2] - pcb_x, cn1_crop[3] - pcb_y)), (cn1_crop[0], cn1_crop[1]))

    cn2_crop = (round(pcb_x + 3395 * s_t), round(pcb_y + 1212 * s_t), round(pcb_x + 3752 * s_t), round(pcb_y + 1592 * s_t))
    canvas.alpha_composite(sp_pcb[0].crop((cn2_crop[0] - pcb_x, cn2_crop[1] - pcb_y, cn2_crop[2] - pcb_x, cn2_crop[3] - pcb_y)), (cn2_crop[0], cn2_crop[1]))

    composite_sprite(canvas, sp_motor)
    composite_sprite(canvas, sp_bat)

    canvas.save(out_path, format="PNG")
    print(f"Generated {out_path} ({canvas.size})")


if __name__ == "__main__":
    generate_hud_wiring_layer()
