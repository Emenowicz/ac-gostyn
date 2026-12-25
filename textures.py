"""Procedural, tileable surface textures with normal maps (numpy only - runs in Blender's bundled Python).

Every texture is built from white noise filtered in the frequency domain, so it wraps at its edges and tiles
without seams; fixed seeds make every build write the same images. Arrays are row 0 = bottom (Blender's pixel
order), x = texture u, y = texture v. Each maker returns (albedo (h, w, 3), height (h, w)); normal_map() turns the
height into a tangent-space normal map (OpenGL convention: green = +v).

Texel sizes match the UVs written by trackgen (UV_M = 4 m per tile, ROAD_UV_M = 8 m for asphalt): asphalt 2048 px
per 8 m and concrete 1024 px per 4 m (4 mm/px), kerbs 256 px across the kerb (u 0..1) x 1024 px per 4 m along it.
"""
import functools
import math
import os
import re

import numpy as np

RED, YELLOW, WHITE = (0.72, 0.07, 0.06), (0.93, 0.72, 0.08), (0.92, 0.92, 0.90)
ASPHALT, CONCRETE = (0.40, 0.41, 0.41), (0.62, 0.61, 0.58)
RUBBER, DIRT = (0.08, 0.08, 0.08), (0.36, 0.31, 0.22)


def noise(shape, sigma_px, seed):
    """Tileable Gaussian-filtered noise, zero mean, unit variance; sigma_px = feature size in pixels."""
    white = np.random.default_rng(seed).standard_normal(shape)
    fy, fx = np.fft.fftfreq(shape[0])[:, None], np.fft.fftfreq(shape[1])[None, :]
    out = np.real(np.fft.ifft2(np.fft.fft2(white) * np.exp(-2 * (np.pi * sigma_px) ** 2 * (fx ** 2 + fy ** 2))))
    return (out - out.mean()) / (out.std() + 1e-12)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def mix(a, b, t):
    """Blend colour arrays/tuples a -> b by t (h, w)."""
    return np.asarray(a) * (1 - t[..., None]) + np.asarray(b) * t[..., None]


def normal_map(height, strength):
    """Tangent-space normal map (0..1 RGB) from a height field; wraps at the edges like the textures."""
    dx = (np.roll(height, -1, 1) - np.roll(height, 1, 1)) / 2
    dy = (np.roll(height, -1, 0) - np.roll(height, 1, 0)) / 2
    n = np.dstack((-dx * strength, -dy * strength, np.ones_like(height)))
    return n / np.linalg.norm(n, axis=2, keepdims=True) * 0.5 + 0.5


def asphalt(size=2048, seed=10):
    """Asphalt concrete, 8 m tile (ROAD_UV_M) at 4 mm/px: fine grain, light and dark aggregate, a faint mottle.
    Nothing bigger than ~15 cm and nothing that stands out: across 800 m of track a 0.5 m blotch or a repair patch
    in the tile shows up as a regular grid; uniform fine texture doesn't."""
    s = (size, size)
    grain, stones, mottle = (noise(s, sig, seed + k) for k, sig in enumerate((0.8, 1.6, 35)))
    light, dark = smoothstep(1.3, 2.2, stones), smoothstep(1.5, 2.5, -stones)
    v = 0.035 * grain + 0.10 * light - 0.08 * dark + 0.008 * mottle
    albedo = np.clip(np.asarray(ASPHALT) + v[..., None], 0, 1)
    return albedo, 0.5 * grain + 1.5 * light - 0.8 * dark


def concrete(size=(1024, 1024), base=CONCRETE, seed=20):
    """Cast concrete: fine grain, small dark pores, broad tonal variation and faint stains. size = (h, w)."""
    grain, pores, mottle, stain = (noise(size, sig, seed + k) for k, sig in enumerate((0.8, 1.0, 50, 180)))
    pore = smoothstep(2.2, 3.0, -pores)
    v = 0.03 * grain - 0.12 * pore + 0.035 * mottle
    albedo = mix(np.clip(np.asarray(base) + v[..., None], 0, 1), DIRT, 0.25 * smoothstep(0.8, 1.6, stain))
    return albedo, 0.4 * grain - 1.2 * pore


def _kerb_wear(albedo, h, w, seed, rubber=0.55):
    """Shared kerb ageing: worn paint, tyre rubber on the asphalt side, dirt thrown up on the outer edge."""
    u = (np.arange(w)[None, :] + 0.5) / w * np.ones((h, 1))
    wear = smoothstep(0.9, 1.9, noise((h, w), 5, seed))
    smudge = smoothstep(-0.3, 1.2, noise((h, w), 22, seed + 1)) * smoothstep(0.55, 0.05, u)
    dirt = smoothstep(0.78, 1.0, u) * smoothstep(-0.8, 0.8, noise((h, w), 10, seed + 2))
    albedo = mix(albedo, (0.55, 0.53, 0.50), 0.55 * wear)  # paint worn down to the concrete
    albedo = mix(albedo, RUBBER, rubber * smudge)
    return mix(albedo, DIRT, 0.6 * dirt), wear


def kerb_stripes(w=256, h=1024, stripes=8, seed=30, lip=0.84):
    """Red/yellow kerb, `stripes` stripes per 4 m tile along v (0.5 m), worn, rubbered, dirty; the raised outer
    edge (u > lip, the peak of the profile by the grass) is one continuous red band (photos of the track)."""
    y = np.arange(h)[:, None] * np.ones((1, w))
    u = (np.arange(w)[None, :] + 0.5) / w * np.ones((h, 1))
    stripe = ((y * stripes // h) % 2).astype(float) * (u < lip)
    grain = noise((h, w), 1.0, seed + 5)
    albedo = mix(np.full((h, w, 3), RED), YELLOW, stripe) * (1 + 0.05 * grain[..., None])
    albedo, wear = _kerb_wear(np.clip(albedo, 0, 1), h, w, seed)
    return np.clip(albedo, 0, 1), 0.5 * grain - 1.0 * wear


APRON_RED, APRON_BLUE = (0.74, 0.27, 0.24), (0.38, 0.48, 0.74)  # faded paint (orthophoto, ground photos 2025)


def kerb_apron(w=256, h=1024, red_end=0.46, blue_end=0.90, seed=40):
    """Painted concrete pour, across from the asphalt: a red band, a blue band, a thin white border by the grass
    (orthophoto 2026-04 and ground photos 2025-10 of all three red pours); concrete texture, rubber and dirt."""
    base, height = concrete((h, w), CONCRETE, seed)
    u = (np.arange(w)[None, :] + 0.5) / w * np.ones((h, 1))
    tone = base / np.asarray(CONCRETE)  # keep the concrete's light/dark variation, recoloured
    paint = np.where((u < red_end)[..., None], APRON_RED, np.where((u < blue_end)[..., None], APRON_BLUE, WHITE))
    albedo = np.clip(tone * paint, 0, 1)
    albedo, _ = _kerb_wear(albedo, h, w, seed + 3, rubber=0.4)
    return np.clip(albedo, 0, 1), height


def kerb_concrete(w=256, h=1024, seed=50):
    """Grey concrete pour beside the asphalt, same texel density as the kerbs."""
    albedo, height = concrete((h, w), CONCRETE, seed)
    albedo, _ = _kerb_wear(albedo, h, w, seed + 3, rubber=0.35)
    return np.clip(albedo, 0, 1), height


def paint_white(size=256, seed=60, colour=WHITE):
    """Painted line: off-white (or `colour`) with fine grain and a little grime."""
    grain, grime = noise((size, size), 1.0, seed), smoothstep(0.8, 1.8, noise((size, size), 12, seed + 1))
    albedo = mix(np.clip(np.asarray(colour) + 0.03 * grain[..., None], 0, 1), (0.55, 0.55, 0.52), 0.35 * grime)
    return albedo, 0.3 * grain


def paint_worn(w=128, h=2048, seed=290):
    """Old white lines nearly gone, RGBA, a 4 m tile along v; left half worn, right half faint: the paint is left on the
    stones' tops only, in patches, with ragged edges (the manoeuvring yard's markings under the car park, 5 cm photo)."""
    half = w // 2
    x = (np.arange(half) + 0.5) / half - 0.5
    edge = smoothstep(0.5, 0.36, np.abs(x)[None, :] + 0.05 * noise((h, half), 3, seed))
    grain, patch = noise((h, half), 1.2, seed + 1), noise((h, half), 40, seed + 2)
    out = np.zeros((h, w, 4))
    out[..., :3] = np.asarray(WHITE) * 0.92
    for k, (cover, bare) in enumerate(((0.45, 0.2), (0.26, -0.1))):
        out[:, k * half:(k + 1) * half, 3] = np.clip(edge * cover * smoothstep(-0.9, 0.9, grain + 0.6 * patch + bare), 0, 1)
    return out


def chequer(w=128, h=512, rows=3, squares=16, seed=90):
    """Chequered start/finish band: `rows` squares across the band (u), `squares` per 4 m tile along the line (v)."""
    u = (np.arange(w)[None, :] + 0.5) / w * np.ones((h, 1))
    v = (np.arange(h)[:, None] + 0.5) / h * np.ones((1, w))
    black = ((np.floor(u * rows) + np.floor(v * squares)) % 2).astype(float)
    grain, worn = noise((h, w), 1.0, seed), smoothstep(1.0, 2.0, noise((h, w), 6, seed + 1))
    albedo = mix(np.full((h, w, 3), WHITE), (0.07, 0.07, 0.07), black * (1 - 0.6 * worn))
    albedo = mix(albedo, ASPHALT, 0.5 * worn * (1 - black))  # worn white shows the asphalt
    return np.clip(albedo * (1 + 0.04 * grain[..., None]), 0, 1), 0.3 * grain


TREAD_BLOCKS = 64  # tread blocks round a 0.6 m tyre (~3 cm each)


def tyre(colour, painted=True, w=1024, h=512, seed=70):
    """A tyre stack's texture, in the rows of trackgen.TYRE_V (u = once round, 1.8 mm/px; v = the rows):
    - "bottom" / "side": one tyre's outside from the groove below it to the groove above (f = 0..1, trackgen's
      TYRE_SIDE): sidewall, shoulder, tread (two grooves round it, slanted blocks), shoulder, sidewall. Shaded
      darker into the grooves, where the next tyre's sidewall shades it. The bottom tyre also has mud and grass
      stains thrown up from the ground;
    - "top": the top tyre's upper sidewall seen from above, outer edge (0) to the bead (1): fine rings round it,
      a band of raised lettering, dust and bits of leaves lying on it;
    - "hole": the inside of the bead going down, unpainted rubber getting dark; "floor": nearly black.
    Painted tyres (red / yellow): brushed paint, chipped and rubbed down to the black rubber on the tread blocks'
    edges; unpainted ones ("black"): dusty, sun-greyed rubber."""
    from trackgen import TYRE_V
    s = (h, w)
    v = (np.arange(h)[:, None] + 0.5) / h * np.ones((1, w))
    u = (np.arange(w)[None, :] + 0.5) / w * np.ones((h, 1))
    grain, chips, grime, mud_n = (noise(s, sig, seed + k) for k, sig in enumerate((1.0, 2.5, 25.0, 12.0)))
    brush = noise_dir(s, 60, 1.2, 0.0, seed + 4)  # brush strokes along u
    rubber = mix(np.full(s + (3,), RUBBER), (0.16, 0.15, 0.14), 0.5 * smoothstep(-0.5, 1.5, grime))  # sun, dust
    paint = np.asarray(colour) * (1 + 0.06 * brush + 0.03 * grain)[..., None]
    albedo, height = np.zeros(s + (3,)), np.zeros(s)

    def region(name):
        v0, v1 = TYRE_V[name]
        return (v >= v0) & (v < v1), (v - v0) / (v1 - v0)

    for name in ("bottom", "side"):
        m, f = region(name)
        tread = smoothstep(0.17, 0.25, f) * smoothstep(0.83, 0.75, f)
        rib = np.minimum(np.abs(f - 0.38), np.abs(f - 0.62)) < 0.03  # the two grooves round the tread
        block = ((u * TREAD_BLOCKS + 1.5 * (f - 0.5)) % 1.0) < 0.22  # slanted grooves across it, beside the ribs
        groove = (tread > 0.5) & (rib | (block & (np.abs(f - 0.5) > 0.12)))
        side_ring = 0.15 * np.sin(2 * np.pi * f * 14) * (1 - tread)  # moulded rings on the sidewalls
        hgt = tread * 0.6 + side_ring - 1.0 * groove
        shade = (0.45 + 0.55 * smoothstep(0.0, 0.22, f) * smoothstep(1.0, 0.78, f)) * np.where(groove, 0.55, 1.0)
        if painted:  # chipped, more where the tread sticks out; bare rubber deep in the grooves between tyres
            rub = smoothstep(1.5, 2.3, chips + 0.5 * tread * (~groove))
            col = mix(paint, rubber, np.clip(rub + smoothstep(0.08, 0.0, np.minimum(f, 1 - f)), 0, 1))
        else:
            col = mix(rubber, (0.20, 0.19, 0.18), 0.35 * tread * (~groove) * smoothstep(-1.0, 1.0, grain))
        col = col * shade[..., None]
        if name == "bottom":  # black streaks where karts rubbed along; mud and grass stains up from the ground
            marks = smoothstep(1.3, 2.4, noise_dir(s, 90, 2.0, 0.0, seed + 6)) * tread
            col = mix(col, RUBBER, 0.8 * marks)
            mud = smoothstep(0.6, 0.05, f + 0.15 * mud_n) * smoothstep(-1.2, 0.5, mud_n)
            col = mix(col, DIRT, 0.7 * mud)
            col = mix(col, (0.16, 0.22, 0.08), 0.25 * smoothstep(0.3, 0.0, f) * smoothstep(0.0, 1.5, chips))
            hgt = hgt + 0.3 * mud
        albedo[m], height[m] = col[m], hgt[m]
    m, f = region("top")
    letters = (np.abs(f - 0.45) < 0.12) & (noise(s, 2.0, seed + 5) > 0.9) & ((u * 24) % 1.0 < 0.8)
    hgt = 0.2 * np.sin(2 * np.pi * f * 10) + 0.8 * letters
    col = mix(paint, rubber, smoothstep(1.3, 2.0, chips) + 0.6 * smoothstep(0.75, 1.0, f)) if painted else rubber
    col = mix(col * (1 - 0.35 * f)[..., None], (0.42, 0.37, 0.28), 0.3 * smoothstep(0.5, 2.0, grime + grain))
    albedo[m], height[m] = col[m], hgt[m]
    m, f = region("hole")
    col = mix(rubber, paint, (0.6 * smoothstep(0.2, 0.0, f)) if painted else 0 * f) * (1 - 0.75 * f)[..., None]
    albedo[m], height[m] = col[m], 0.1 * grain[m]
    m, f = region("floor")
    albedo[m] = mix(np.full(s + (3,), 0.025), (0.09, 0.07, 0.04), 0.5 * smoothstep(0.5, 2.0, grime))[m]
    height[m] = 0.0
    return np.clip(albedo, 0, 1), height


def noise_dir(shape, sig_along, sig_across, angle, seed):
    """Tileable noise stretched along `angle` (radians from +x): streaks sig_along long, sig_across wide (pixels)."""
    white = np.random.default_rng(seed).standard_normal(shape)
    fy, fx = np.fft.fftfreq(shape[0])[:, None], np.fft.fftfreq(shape[1])[None, :]
    fa, fc = fx * np.cos(angle) + fy * np.sin(angle), -fx * np.sin(angle) + fy * np.cos(angle)
    out = np.real(np.fft.ifft2(np.fft.fft2(white) * np.exp(-2 * np.pi ** 2 * ((sig_along * fa) ** 2 + (sig_across * fc) ** 2))))
    return (out - out.mean()) / (out.std() + 1e-12)


# Detail textures for the orthophoto (ksMultilayer in AC): grey-ish multipliers around DETAIL_MEAN, tiled every
# tile_m metres over the photo, chosen per pixel by the photo's mask (R = grass, G = bare soil). The photo keeps the
# colour; the detail only adds what 5 cm pixels can't show close up (blades, clods, pebbles).
DETAIL_MEAN = 0.8


def grass_detail(size=512, seed=100):
    """Short grass seen from a kart: blades in all directions, darker gaps, light dry tips (1.5 m tile, 3 mm/px)."""
    s = (size, size)
    blades = sum(noise_dir(s, 9, 0.9, a, seed + k) for k, a in enumerate((0.3, 1.2, 2.0, 2.7))) / 2
    clumps, gaps = noise(s, 18, seed + 10), noise(s, 3, seed + 11)
    tips = smoothstep(1.2, 2.2, blades)
    v = 0.18 * blades + 0.06 * clumps - 0.12 * smoothstep(1.0, 2.0, -gaps)
    tint = mix(np.full(s + (3,), (0.97, 1.03, 0.96)), (1.08, 1.04, 0.86), 0.6 * tips)  # dry tips a bit yellow
    albedo = np.clip(DETAIL_MEAN * (1 + v)[..., None] * tint, 0, 1)
    return albedo, blades + 0.5 * clumps - 1.0 * smoothstep(1.0, 2.0, -gaps)


def soil_detail(size=512, seed=110):
    """Bare dry soil / worn verge: clods, small pebbles, fine sand, shallow ruts (2 m tile, 4 mm/px)."""
    s = (size, size)
    grain, clods, pebbles, ruts = noise(s, 0.9, seed), noise(s, 7, seed + 1), noise(s, 1.6, seed + 2), \
        noise_dir(s, 90, 6, 0.4, seed + 3)
    stone = smoothstep(1.8, 2.6, pebbles)
    v = 0.06 * grain + 0.10 * clods + 0.22 * stone - 0.08 * smoothstep(0.8, 1.8, -ruts)
    tint = mix(np.full(s + (3,), (1.02, 1.0, 0.97)), (0.96, 0.97, 1.03), stone)  # pebbles a little greyer
    albedo = np.clip(DETAIL_MEAN * (1 + v)[..., None] * tint, 0, 1)
    return albedo, 0.4 * grain + 0.8 * clods + 1.5 * stone - 0.6 * smoothstep(0.8, 1.8, -ruts)


def long_grass(size=256, variants=4, seed=120):
    """Tufts of uncut grass, RGBA, `variants` side by side (trackgen.TUFT_VARIANTS): curved blades fanning out of the
    foot, darker there, some dry; the last variant mostly dry stalks."""
    out = []
    for k in range(variants):
        rng = np.random.default_rng(seed + k)
        yy, xx = np.mgrid[0:size, 0:size].astype(float) / size
        img, alpha = np.ones((size, size, 3)) * (0.17, 0.24, 0.10), np.zeros((size, size))
        for _ in range(75):
            x0, tall, lean = 0.5 + rng.normal(0, 0.13), rng.uniform(0.35, 0.97), rng.normal(0, 0.20)
            t = np.clip(yy / tall, 0, 1)
            half = 0.011 * rng.uniform(0.7, 1.3) * (1 - t ** 2) + 0.002
            cx = np.clip(x0, 0.2, 0.8) + np.clip(lean, -0.28, 0.28) * t ** 1.7
            cover = np.clip((half - np.abs(xx - cx)) * size + 0.5, 0, 1) * (yy < tall)
            dry = rng.random() < (0.55 if k == variants - 1 else 0.13)
            tone = np.asarray((0.42, 0.37, 0.20) if dry else (0.20, 0.30, 0.11)) * rng.uniform(0.75, 1.25)
            img = mix(img, np.clip(tone * (0.5 + 0.65 * t)[..., None], 0, 1), cover)
            alpha = np.maximum(alpha, cover)
        alpha[:, [0, -1]] = 0
        alpha[-1] = 0
        out.append(np.dstack((img, alpha)))
    return np.concatenate(out, axis=1)


# name -> (maker, normal-map strength, tile in metres)
DETAILS = {"grass_detail": (grass_detail, 3.0, 1.5), "soil_detail": (soil_detail, 3.0, 2.0)}


def _box_blur(a, r):
    """Box blur of radius r pixels along both axes (cumulative sums, edges clamped)."""
    for axis in (0, 1):
        pad = [(0, 0)] * a.ndim
        pad[axis] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis)
        a = (np.take(c, range(2 * r + 1, c.shape[axis]), axis) - np.take(c, range(0, c.shape[axis] - 2 * r - 1), axis)) / (2 * r + 1)
    return a


def ortho_mask(rgb, blur_px=2):
    """Detail mask for an orthophoto (h, w, 3, 0..1): R = grass (clearly green), G = no grass (bare soil, sand, dry
    worn verge, gravel - also asphalt, hidden under the track anyway), B = A = 0 (unused). Soft edges."""
    greenness = rgb[..., 1] - np.maximum(rgb[..., 0], rgb[..., 2])
    grass = smoothstep(0.004, 0.035, greenness)
    for _ in range(2):  # two box passes ~ a Gaussian
        grass = _box_blur(grass, blur_px)
    z = np.zeros_like(grass)
    return np.dstack((grass, 1 - grass, z, z))


MACRO_GAIN = 1.5  # the photo's rubbered lines and sand streaks, stretched: haze and averaging flattened them


def asphalt_macro(rgb, ref_px=None, radius_px=2, clip=(0.82, 1.3), shadows=None, track=None):
    """Brightness map of the asphalt on an orthophoto (h, w, 3, 0..1) -> (h, w) multiplier around 1: the rubbered
    racing line, streaks of sand, darker and lighter sections, their contrast x MACRO_GAIN (clipped: deeper is shadow).
    Only plain asphalt counts (grey, neither white paint - nor the 2 px of blur around
    it - nor dark tyres or shadows, no grass or kerb colour); the gaps are filled from the asphalt
    around (normalised box blur, which also smooths away the pixel noise). 1 = the median of the pixels ref_px
    ((rows, cols): the track's own asphalt; default all of it), clipped. shadows: (h, w) mask of the places where trees
    shade the asphalt on the photo - there anything darker than 0.93 takes the brightness of the sunny asphalt around, looked for
    in the mask track (h, w) only (default everywhere)."""
    lum = rgb.mean(axis=2)
    sat = rgb.max(axis=2) - rgb.min(axis=2)
    # white paint, and thin lines brighter than their surroundings: the faded yellow ones, which the model paints itself
    near_paint = _box_blur(((lum > 0.62) | (lum - _box_blur(lum, 10) > 0.045)).astype(float), 2) > 0
    valid = ((sat < 0.08) & (lum > 0.12) & (lum < 0.62) & ~near_paint).astype(float)
    num, den = lum * valid, valid
    for _ in range(2):
        num, den = _box_blur(num, radius_px), _box_blur(den, radius_px)
    ratio = np.where(den > 0.05, num / np.maximum(den, 1e-6), np.nan)
    ref = ratio[ref_px] if ref_px is not None else ratio
    ref = np.nanmedian(ref) if np.isfinite(ref).any() else 1.0
    ratio = ratio / ref
    if shadows is not None and shadows.any():
        known = np.isfinite(ratio) & (True if track is None else track)
        ratio = np.nan_to_num(ratio, nan=1.0)
        dark = _box_blur((shadows & known & (ratio < 0.93)).astype(float), 12) > 1e-6
        sunny = (known & ~dark).astype(float)
        fill = np.ones_like(sunny)
        for r in (192, 96, 48, 24):  # the nearest sunny asphalt wins
            num, den = ratio * sunny, sunny
            for _ in range(2):
                num, den = _box_blur(num, r), _box_blur(den, r)
            near = np.clip(den / 0.15, 0, 1)
            fill = fill * (1 - near) + num / np.maximum(den, 1e-6) * near
        soft = _box_blur(dark.astype(float), 8)
        ratio = np.where(dark, fill, ratio) * (1 - soft) + fill * soft
    return np.clip(1 + MACRO_GAIN * (np.nan_to_num(ratio, nan=1.0) - 1), *clip)


TREE_KINDS = [  # (leaf colour, crown centre height, crown half-width, half-height) as fractions of the sprite
    ((0.20, 0.31, 0.10), 0.62, 0.40, 0.36),  # broadleaf, round
    ((0.25, 0.34, 0.12), 0.66, 0.36, 0.32),  # lighter, higher crown
    ((0.17, 0.27, 0.11), 0.58, 0.44, 0.40),  # dark, wide
    ((0.11, 0.21, 0.12), None, 0.36, None),  # conifer: a cone from 12 % up to the top
    ((0.27, 0.36, 0.13), 0.60, 0.38, 0.38),  # birch
    ((0.20, 0.30, 0.11), 0.57, 0.40, 0.41),  # ash
    ((0.13, 0.22, 0.09), None, 0.40, None),  # hornbeam, dense, pointed
    ((0.20, 0.29, 0.11), 0.52, 0.42, 0.46),  # shrub
]


def tree_atlas(w=512, h=1024, seed=120):
    """Tree sprites side by side (trackgen.TREE_VARIANTS = len(TREE_KINDS)), RGBA, row 0 = bottom, alpha 0 / 1 for
    the alpha test: a trunk, and a crown made of leaf clusters (random discs inside the crown's outline) with a ragged
    edge, lit from above and darker inside. Transparent pixels carry the crown colour, so mipmaps don't fringe dark."""
    rng = np.random.default_rng(seed)
    out = []
    for kind, (leaf, cy, rx, ry) in enumerate(TREE_KINDS):
        y, x = np.mgrid[0:h, 0:w]
        u, v = (x + 0.5) / w, (y + 0.5) / h * (h / w)  # v in sprite widths, so discs stay round
        top = h / w
        if cy is None:  # cone
            frac = np.clip((v / top - 0.12) / 0.88, 0, 1)
            outline = (np.abs(u - 0.5) < rx * (1 - frac) + 0.03) & (v / top > 0.12)
        else:
            outline = ((u - 0.5) / rx) ** 2 + ((v / top - cy) * top / (ry * top)) ** 2 < 1
        crown = np.zeros((h, w), bool)
        shade = np.zeros((h, w))
        conifer = cy is None
        # cluster centres well inside the outline (eroded by the cluster size), so the silhouette stays compact
        count, (rmin, rmax) = (420, (0.025, 0.05)) if conifer else (320, (0.035, 0.07))
        inner = outline.copy()
        k = int(rmax * w * 0.7)
        for di, dj in ((k, 0), (-k, 0), (0, k), (0, -k)):
            inner &= np.roll(np.roll(outline, di, 0), dj, 1)
        cand = np.argwhere(inner if inner.any() else outline)
        edge_noise = noise((h, w), 1.2, seed + kind)
        for _ in range(count):
            i, j = cand[rng.integers(len(cand))]
            r = rng.uniform(rmin, rmax) * w
            d = np.hypot(x - j, y - i) / r
            # solid core, leafy (ragged) rim: holes only in the outer 25 % of each cluster
            disc = (d < 0.75) | ((d < 1) & (edge_noise > (d - 0.75) * 8 - 1.0))
            crown |= disc
            shade = np.maximum(shade, np.where(disc, 1 - 0.5 * d + 0.25 * (y - i) / r, 0))  # each cluster lit from above
        grain = noise((h, w), 1.5, seed + 10 + kind)
        height_light = 0.70 + 0.35 * np.clip(v / top, 0, 1)
        # darker deep inside the crown (self-shadow), lighter on the clusters' sunny tops, a little hue variation
        depth = np.clip(1 - np.hypot((u - 0.5) / rx, (v / top - (cy if cy else 0.5)) / 0.4), 0, 1)
        hue = 1 + 0.08 * noise((h, w), 25, seed + 30 + kind)[..., None] * np.array([1.0, 0.4, -0.6])
        col = np.asarray(leaf) * hue * (height_light * (0.70 + 0.40 * np.clip(shade, 0, 1)) * (1 - 0.25 * depth)
                                        * (1 + 0.12 * grain))[..., None]
        trunk = (np.abs(u - 0.5) < 0.035 - 0.015 * v / top) & (v / top < (0.5 if cy is None else cy))
        bark = np.asarray((0.30, 0.23, 0.16)) * (0.8 + 0.2 * noise((h, w), 1.0, seed + 20 + kind))[..., None]
        rgb = np.where(crown[..., None], col, np.where(trunk[..., None], bark, np.asarray(leaf)))
        alpha = (crown | trunk).astype(float)
        out.append(np.dstack((np.clip(rgb, 0, 1), alpha)))
    return np.concatenate(out, axis=1)


def bench_atlas(w=512, h=256, seed=140):
    """Spectator benches: u 0..0.25 red-painted planks, u 0.25..0.5 yellow ones (the pairs alternate, project author /
    drone photos), both with grain, joints between the three planks and wear to bare wood; u 0.5..1 the dark metal of
    the frames."""
    y, x = np.mgrid[0:h, 0:w]
    wood, yellow = x < w // 2, x >= w // 4
    grain = noise((h, w), 0.8, seed) + 0.6 * noise((h, w), 3.0, seed + 1)
    joint = (y % (h // 3)) < 3
    paint = np.where(yellow[..., None], np.asarray((0.78, 0.62, 0.16)), np.asarray((0.52, 0.14, 0.09)))
    paint = paint * (1 + 0.10 * grain[..., None])
    paint = mix(paint, (0.42, 0.32, 0.26), 0.25 * smoothstep(1.0, 2.2, noise((h, w), 6, seed + 2)))  # worn
    metal = np.asarray((0.11, 0.11, 0.12)) * (1 + 0.15 * noise((h, w), 1.0, seed + 3)[..., None])
    albedo = np.where(wood[..., None], np.where(joint[..., None], np.asarray((0.12, 0.08, 0.05)), paint), metal)
    height = np.where(wood, 0.6 * grain - 2.0 * joint, 0.3 * noise((h, w), 1.0, seed + 4))
    return np.clip(albedo, 0, 1), height


def fence_wire(w=256, h=180, seed=155):
    """A plain wire fence, one 2 m x 1.4 m panel: five horizontal wires (alpha test), rusty grey."""
    img = np.zeros((h, w, 4))
    img[..., :3] = (0.45, 0.43, 0.40)
    for z in np.linspace(0.12, 0.97, 5):
        r = int(z * h)
        img[r - 1:r + 1, :, 3] = 1.0
    return img


def fence_mesh(w=1024, h=768, seed=150):
    """Welded panel fence, one 2.5 m x 1.8 m tile (trackgen.FENCE uv_m x uv_h), RGBA: upright wires every ~5 cm and
    stronger double bars across every 20 cm, dull galvanised (photos of the stands and the paddock, kartodrom-gostyn.pl,
    July / September 2026). The alpha is blended (persistence.BLENDED), so from afar the mipmaps turn the wires into a
    faint veil instead of glittering grain. No frame: the tile repeats up the fence."""
    x, y = (np.arange(w) + 0.5) / w * 50, (np.arange(h) + 0.5) / h * 9  # wires, bars
    away = lambda t, px: np.abs((t % 1.0) - 0.5) * px  # px to the nearest wire
    up = np.clip(2.0 / 2 + 0.5 - away(x, w / 50), 0, 1)[None, :]
    bars = np.clip(5.0 / 2 + 0.5 - away(y, h / 9), 0, 1)[:, None]
    alpha = np.maximum(0.9 * up, bars)
    tone = 0.40 + 0.03 * noise((h, w), 6.0, seed)  # the same colour between the wires: no dark fringes in the mipmaps
    return np.dstack((np.clip(np.dstack((tone, tone + 0.01, tone + 0.025)), 0, 1), alpha))


GLYPHS = {  # 5 x 7 block letters for the club sign (rows top to bottom)
    "N": ["10001", "11001", "11001", "10101", "10011", "10011", "10001"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Ń": ["00010", "10101", "11001", "10101", "10011", "10001", "10001"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "J": ["00111", "00010", "00010", "00010", "00010", "10010", "01100"],
    "a": ["00000", "00000", "01110", "00001", "01111", "10001", "01111"],
    "r": ["00000", "00000", "10110", "11001", "10000", "10000", "10000"],
    "t": ["01000", "01000", "11100", "01000", "01000", "01001", "00110"],
    "o": ["00000", "00000", "01110", "10001", "10001", "10001", "01110"],
    "d": ["00001", "00001", "01101", "10011", "10001", "10001", "01111"],
    "m": ["00000", "00000", "11010", "10101", "10101", "10101", "10101"],
    "s": ["00000", "00000", "01111", "10000", "01110", "00001", "11110"],
    "y": ["00000", "10001", "10001", "10001", "01111", "00001", "01110"],
    "ń": ["00010", "00100", "10110", "11001", "10001", "10001", "10001"],
    " ": ["00000"] * 7,
}


def _text(img, text, x0, y0, cell, colour):
    """Block letters into img (row 0 = bottom): top-left of the first letter at pixel (x0, y0 from the top)."""
    h = img.shape[0]
    for k, ch in enumerate(text):
        for r, row in enumerate(GLYPHS[ch]):
            for c, bit in enumerate(row):
                if bit == "1":
                    x, y = x0 + (k * 6 + c) * cell, y0 + r * cell
                    img[h - y - cell:h - y, x:x + cell] = colour


def _facade_base(w, h, colour, seed, grain=0.03):
    tone = noise((h, w), 1.5, seed) * grain + noise((h, w), 20, seed + 1) * grain * 0.8
    return np.clip(np.asarray(colour) * (1 + tone[..., None]), 0, 1), 0.08 * noise((h, w), 1.0, seed + 2)


def _rect(img, height, ppm, x0, x1, z0, z1, colour, depth=-1.0):
    """A wall feature in metres (x along the tile, z up) into albedo img and height map (row 0 = bottom)."""
    j0, j1, i0, i1 = int(x0 * ppm), int(x1 * ppm), int(z0 * ppm), int(z1 * ppm)
    img[max(0, i0):i1, max(0, j0):j1] = colour
    height[max(0, i0):i1, max(0, j0):j1] = depth


def _windows(img, height, ppm, xs, zs, size, glass=(0.10, 0.12, 0.15), frame=(0.92, 0.92, 0.90)):
    for x in xs:
        for z in zs:
            _rect(img, height, ppm, x - 0.06, x + size[0] + 0.06, z - 0.06, z + size[1] + 0.06, frame, 0.3)
            _rect(img, height, ppm, x, x + size[0], z, z + size[1], glass, -1.0)


def _chequer(img, height, ppm, x0, x1, z0, z1, sq, green=(0.08, 0.42, 0.20)):
    h = img.shape[0]
    for i in range(int((z1 - z0) / sq + 0.5)):
        for j in range(int((x1 - x0) / sq + 0.5)):
            if (i + j) % 2 == 0:
                _rect(img, height, ppm, x0 + j * sq, x0 + (j + 1) * sq, z0 + i * sq, z0 + (i + 1) * sq, green, 0.0)


def club_facade(seed=200, ppm=64):
    """The main club building, one 6 m x 7.5 m tile (trackgen FACADE_TILE_M): plain smooth render, a pair of narrow
    vertical windows high up with sills, a light grey plinth (photo of the building from the paddock, 2026), a metal
    flashing along the roof's edge, faint rain streaks below the sills and splashes above the plinth."""
    w, h = int(6.0 * ppm), int(7.5 * ppm)
    img, ht = _facade_base(w, h, CLUB_WHITE, seed, grain=0.006)
    ht *= 0.3
    z = ((np.arange(h) + 0.5) / ppm)[:, None] * np.ones((1, w))
    x = ((np.arange(w) + 0.5) / ppm)[None, :] * np.ones((h, 1))
    streaks = np.clip(noise_dir((h, w), 60, 2.5, np.pi / 2, seed + 5), 0, 2)
    under = sum(((x > x0 - 0.08) & (x < x0 + 0.53)).astype(float) for x0 in (2.2, 3.2)) * smoothstep(3.0, 4.6, z) * (z < 4.65)
    dirt = 0.07 * streaks * under + 0.10 * smoothstep(1.0, 0.3, z) * (0.7 + 0.3 * streaks)
    img = img * (1 - dirt)[..., None]
    _windows(img, ht, ppm, (2.2, 3.2), (4.7,), (0.45, 1.3))
    for x0 in (2.2, 3.2):
        _rect(img, ht, ppm, x0 - 0.1, x0 + 0.55, 4.58, 4.64, (0.60, 0.60, 0.58), 0.5)
        _rect(img, ht, ppm, x0, x0 + 0.45, 5.55, 6.0, (0.22, 0.26, 0.31), -1.0)  # the sky in the upper pane
        _rect(img, ht, ppm, x0, x0 + 0.45, 5.50, 5.55, (0.88, 0.88, 0.86), 0.2)
    _rect(img, ht, ppm, 0, 6.0, 0, 0.3, (0.62, 0.62, 0.60), 0.2)
    _rect(img, ht, ppm, 0, 6.0, 7.34, 7.5, (0.33, 0.34, 0.36), 0.5)
    return np.clip(img, 0, 1), ht


# the big club building is white (project author, 2026-12-23)
CLUB_WHITE = (0.84, 0.84, 0.82)
# annex and booth repainted in the track's colours (project author, 2026): yellow walls, red accents where
# the green squares / bands / panels were
WALL_YELLOW, ACCENT_RED = (0.92, 0.75, 0.32), (0.70, 0.10, 0.09)
ANNEX_PINK, ANNEX_GREEN = (0.62, 0.12, 0.09), ACCENT_RED  # plinth, accents
ANNEX_H, FASCIA = 4.7, 0.6  # the annex (trackgen footprint height) and the black sheet edge under its roof


def _fill(img, ht, ppm, pts, colour, depth=0.0):
    """A painted polygon, corners in metres (x along the wall, z up), into albedo and height map (row 0 = bottom)."""
    h, w = img.shape[:2]
    j0, j1 = max(0, int(min(p[0] for p in pts) * ppm)), min(w, int(max(p[0] for p in pts) * ppm) + 1)
    i0, i1 = max(0, int(min(p[1] for p in pts) * ppm)), min(h, int(max(p[1] for p in pts) * ppm) + 1)
    if j0 >= j1 or i0 >= i1:
        return
    x, z = np.meshgrid((np.arange(j0, j1) + 0.5) / ppm, (np.arange(i0, i1) + 0.5) / ppm)
    inside = np.zeros(x.shape, bool)
    for (ax, az), (bx, bz) in zip(pts, list(pts[1:]) + [pts[0]]):
        if az != bz:
            inside ^= ((az > z) != (bz > z)) & (x < (bx - ax) * (z - az) / (bz - az) + ax)
    img[i0:i1, j0:j1][inside] = colour
    ht[i0:i1, j0:j1][inside] = depth


def _slab(img, ht, ppm, x, z, w, h, colour, slant=0.4):
    """The track's pattern: a parallelogram, bottom left at (x, z), leaning right by slant x its height."""
    _fill(img, ht, ppm, [(x, z), (x + w, z), (x + w + slant * h, z + h), (x + slant * h, z + h)], colour)


def _letters(img, text, x, z, cw, ch, colour, ppm, slant=0.0):
    """Block letters, bottom left at (x, z) m, dots cw x ch m (5 x 7 a letter, 6 dots apart)."""
    dummy = np.zeros(img.shape[:2])
    for k, c in enumerate(text):
        if c == "Ń":  # a full-height N, the accent above the line
            c, a, b = "N", x + (6 * k + 2) * cw, z + 7.6 * ch
            _fill(img, dummy, ppm, [(a + slant * 7 * ch, b), (a + cw + slant * 7 * ch, b), (a + 2.2 * cw + slant * 9 * ch, b + 1.6 * ch),
                                    (a + 1.2 * cw + slant * 9 * ch, b + 1.6 * ch)], colour)
        for r, row in enumerate(GLYPHS[c]):
            for run in re.finditer("1+", row):
                z0 = z + (6 - r) * ch
                x0 = x + (6 * k + run.start()) * cw + slant * (6 - r) * ch
                w = (run.end() - run.start()) * cw
                _fill(img, dummy, ppm, [(x0, z0), (x0 + w, z0), (x0 + w + slant * ch, z0 + ch), (x0 + slant * ch, z0 + ch)], colour)


def _annex_base(w, h, ppm, length, seed):
    img, ht = _facade_base(w, h, WALL_YELLOW, seed, grain=0.02)
    _rect(img, ht, ppm, 0, length, ANNEX_H - FASCIA, ANNEX_H, (0.05, 0.05, 0.06), 0.4)  # black ribbed sheet
    ribs = (np.arange(w) % max(4, int(0.2 * ppm))) < max(1, int(0.03 * ppm))
    img[int((ANNEX_H - FASCIA) * ppm):, ribs] = (0.10, 0.10, 0.12)
    _rect(img, ht, ppm, 0, length, 0, 0.4, ACCENT_RED, 0.0)  # red plinth
    return img, ht


def annex_facade(seed=205, ppm=64):
    """The single-storey annex in front of the club building, one 4 m x ANNEX_H tile of its plain sides: yellow, red
    slabs staggered under the roof, a red plinth (project author's photos, 2026)."""
    img, ht = _annex_base(int(4.0 * ppm), int(ANNEX_H * ppm), ppm, 4.0, seed)
    for x, z in ((0.2, 3.45), (1.55, 3.45), (2.35, 2.95)):
        _slab(img, ht, ppm, x, z, 0.8, 0.42, ACCENT_RED)
    return img, ht


def _banner_wall(img, ht, ppm, x0, x1, z0, z1, seed):
    """The big vinyl banner on the annex: torn red streaks on yellow, GOKARTY !, the track's name and logo (the
    sponsors' logos on the real one are left out)."""
    h, w = img.shape[:2]
    x, z = np.meshgrid((np.arange(w) + 0.5) / ppm, (np.arange(h) + 0.5) / ppm)
    on = (x > x0) & (x < x1) & (z > z0) & (z < z1)
    edge = 0.35 * (noise((h, w), 14, seed) + 0.6 * noise((h, w), 4, seed + 1))
    streaks = np.sin((x - x0 - 0.18 * (z - z0)) / (x1 - x0) * 2 * np.pi * 3.5 + edge) > 0.15
    img[on & ~streaks] = (0.90, 0.84, 0.16)
    img[on & streaks] = (0.82, 0.13, 0.08)
    ht[on] = 0.3
    mid = (x0 + x1) / 2
    _letters(img, "GOKARTY!", mid - 47 * 0.042 / 2 - 0.1, z1 - 0.72, 0.042, 0.078, (0.05, 0.05, 0.07), ppm, 0.2)
    _letters(img, "KARTODROM GOSTYŃ", mid - 95 * 0.019 / 2, z1 - 1.05, 0.019, 0.03, (0.05, 0.05, 0.07), ppm, 0.15)
    if os.path.exists(LOGO_PNG):
        logo = read_png(LOGO_PNG)
        for cx, cz, lh in ((x0 + 0.45, z1 - 0.32, 0.36), (x1 - 0.45, z1 - 0.32, 0.36), (mid, z0 + 0.65, 0.75)):
            ph = int(lh * ppm)
            pw = int(ph * logo.shape[1] / logo.shape[0])
            small = _resample(logo, ph, pw)
            i, j = int((cz - lh / 2) * ppm), int(cx * ppm) - pw // 2
            a = small[..., 3:4]
            img[i:i + ph, j:j + pw] = img[i:i + ph, j:j + pw] * (1 - a) + small[..., :3] * a


def annex_sign(length=11.3, seed=215, ppm=100):
    """The annex's front to the paddock, mapped once across the wall (`length` x ANNEX_H m), traced from the project
    author's photo taken straight at it (2026): the white "Kartodrom Gostyń" panel with its red border, two windows
    with dark shutter boxes, red slabs and fields, the GOKARTY banner, a red plinth; the door north of the banner."""
    img, ht = _annex_base(int(length * ppm), int(ANNEX_H * ppm), ppm, length, seed)

    def q(x, y):  # photo pixels (2048 wide) -> metres on the wall: its scale grows from 260 to 317 px/m to the right
        return 0.2 + math.log(1 + 0.028 * x / 260) / 0.028, (1135 + 0.012 * x - y) / (260 + 0.028 * x)
    fill = lambda pts, colour, depth=0.0: _fill(img, ht, ppm, [q(*p) for p in pts], colour, depth)
    for pts in ([(145, 502), (283, 497), (311, 422), (172, 430)], [(218, 603), (365, 598), (400, 497), (258, 503)],
                [(50, 703), (180, 698), (207, 627), (80, 632)], [(118, 828), (365, 822), (400, 700), (165, 705)],
                [(0, 902), (75, 900), (105, 829), (0, 832)], [(243, 937), (400, 935), (400, 830), (285, 832)],
                [(1805, 100), (1965, 90), (1998, 14), (1845, 24)], [(1893, 216), (2150, 205), (2200, 75), (1957, 90)],
                # the field between and beside the windows, stepping up to the right one
                [(850, 480), (850, 340), (1322, 308), (1362, 226), (1610, 208), (1590, 250), (1930, 268), (2400, 240),
                 (2400, 1170), (1500, 1150), (1500, 480)]):
        fill(pts, ACCENT_RED)
    fill([(948, 453), (1100, 446), (1140, 367), (982, 379)], WALL_YELLOW)
    border = [(50, 290), (112, 166), (398, 145), (410, 130), (448, 127), (462, 155), (670, 138), (700, 100), (1108, 70),
              (1045, 222), (958, 230), (942, 258), (880, 260), (890, 240)]
    fill(border, ACCENT_RED)
    fill([(68, 280), (122, 176), (402, 155), (415, 140), (440, 138), (456, 165), (676, 148), (706, 111), (1090, 84),
          (1035, 212), (950, 220), (934, 246), (897, 248), (906, 228)], (0.93, 0.93, 0.92))
    (tx, tz), (te, _) = q(128, 262), q(1030, 200)
    _letters(img, "Kartodrom Gostyń", tx, tz, (te - tx) / 95, 0.052, (0.13, 0.14, 0.16), ppm)
    for x0, x1, y0, y1 in ((405, 850, 320, 560), (1420, 1932, 252, 540)):  # windows: shutter box, frame, two panes
        (a, top), (b, _), (_, sill) = q(x0, y0), q(x1, y0), q(x0, y1)
        top = 3.13
        _rect(img, ht, ppm, a, b, top - 0.2, top, (0.13, 0.12, 0.13), 1.0)
        _rect(img, ht, ppm, a + 0.05, b - 0.05, sill, top - 0.2, (0.90, 0.91, 0.91), 0.2)
        m = (a + b) / 2
        for c, d in ((a + 0.13, m - 0.05), (m + 0.05, b - 0.13)):
            _rect(img, ht, ppm, c, d, sill, top - 0.28, (0.30, 0.40, 0.52), -0.6)
    b0, b1 = q(368, 490)[0], q(1982, 430)[0]
    _banner_wall(img, ht, ppm, b0, b1, 0.05, 2.42, seed + 3)
    _rect(img, ht, ppm, 8.5, 9.5, 0.05, 2.15, (0.74, 0.75, 0.76), -0.4)  # door
    _rect(img, ht, ppm, 8.62, 9.38, 1.1, 2.0, (0.16, 0.19, 0.22), -0.6)
    for x, z in ((8.4, 2.75), (9.9, 2.3), (9.5, 3.2), (10.4, 1.5)):  # slabs towards the north corner
        _slab(img, ht, ppm, x, z, 0.65, 0.42, WALL_YELLOW if z < 2.9 and x < 9 else ACCENT_RED)
    return np.clip(img, 0, 1), ht


BANNER_M = (3.0, 0.9)  # the vinyl banners on the fences: length x height (trackgen maps them once)


# the official logo (kartodrom-gostyn.pl, logo_kartodrom_full.png, 2026-11-05): cropped to the oval, its black
# background made transparent, 300 px high
LOGO_PNG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "logo_kartodrom.png")


@functools.lru_cache(maxsize=4)
def read_png(path):
    """8-bit RGB / RGBA PNG (non-interlaced) -> (h, w, 4) float 0..1, row 0 = bottom (as the makers here)."""
    import struct
    import zlib
    with open(path, "rb") as f:
        data = f.read()
    assert data[:8] == bytes([137, 80, 78, 71, 13, 10, 26, 10]), path
    pos, idat, w = 8, b"", None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            assert depth == 8 and ctype in (2, 6) and not interlace, (path, depth, ctype, interlace)
            ch = 4 if ctype == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = np.frombuffer(zlib.decompress(idat), np.uint8).reshape(h, 1 + w * ch)
    out = np.zeros((h, w * ch), np.int32)
    prev = np.zeros(w * ch, np.int32)
    for r in range(h):  # undo the per-row filters (None, Sub, Up, Average, Paeth)
        kind, line = raw[r, 0], raw[r, 1:].astype(np.int32)
        cur = np.zeros(w * ch, np.int32)
        if kind == 0:
            cur = line
        elif kind == 2:
            cur = (line + prev) & 255
        else:
            for i in range(w * ch):
                left = cur[i - ch] if i >= ch else 0
                if kind == 1:
                    cur[i] = (line[i] + left) & 255
                elif kind == 3:
                    cur[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
                else:
                    ul = prev[i - ch] if i >= ch else 0
                    p = left + prev[i] - ul
                    pa, pb, pc = abs(p - left), abs(p - prev[i]), abs(p - ul)
                    cur[i] = (line[i] + (left if pa <= pb and pa <= pc else prev[i] if pb <= pc else ul)) & 255
        out[r], prev = cur, cur
    img = out.reshape(h, w, ch) / 255.0
    if ch == 3:
        img = np.dstack((img, np.ones((h, w))))
    return img[::-1]


def _resample(img, h, w):
    """Box-filtered resize (h, w) - for shrinking a picture onto a texture."""
    ys = np.linspace(0, img.shape[0], h + 1).astype(int)
    xs = np.linspace(0, img.shape[1], w + 1).astype(int)
    cy = np.add.reduceat(img, ys[:-1], axis=0) / np.diff(ys)[:, None, None]
    return np.add.reduceat(cy, xs[:-1], axis=1) / np.diff(xs)[None, :, None]


def banner(seed=260, ppm=300):
    """A vinyl banner: white, the official Kartodrom Gostyń logo in the middle (data/logo_kartodrom.png, from
    kartodrom-gostyn.pl; without it "KARTODROM" / "GOSTYŃ" in block letters), red / yellow kerb-stripe bands top and
    bottom, chequered flag blocks on both sides, grommets in the corners."""
    w, h = int(BANNER_M[0] * ppm), int(BANNER_M[1] * ppm)
    img = np.ones((h, w, 3)) * np.asarray(WHITE)
    ht = 0.1 * noise((h, w), 1.0, seed)
    band, stripe = int(0.1 * ppm), int(0.25 * ppm)
    cols = np.where(((np.arange(w) // stripe) % 2 == 0)[None, :, None], RED, YELLOW)
    img[:band] = cols[0]
    img[h - band:] = cols[0]
    inner = h - 2 * band - int(0.06 * ppm)  # free height between the bands
    sq = inner // 6
    for x0 in (int(0.15 * ppm), w - int(0.15 * ppm) - 5 * sq):  # chequered blocks, 5 x 6 squares
        for i in range(6):
            for j in range(5):
                c = (0.05, 0.05, 0.05) if (i + j) % 2 == 0 else WHITE
                y = band + int(0.03 * ppm) + i * sq
                img[y:y + sq, x0 + j * sq:x0 + (j + 1) * sq] = c
    if os.path.exists(LOGO_PNG):
        logo = read_png(LOGO_PNG)
        lh = inner
        lw = int(round(lh * logo.shape[1] / logo.shape[0]))
        small = _resample(logo, lh, lw)
        x0, y0 = (w - lw) // 2, band + int(0.03 * ppm)
        a_ = small[..., 3:4]
        img[y0:y0 + lh, x0:x0 + lw] = img[y0:y0 + lh, x0:x0 + lw] * (1 - a_) + small[..., :3] * a_
    else:
        span = w - 2 * (int(0.15 * ppm) + 5 * sq) - int(0.16 * ppm)
        gap = int(0.06 * ppm)
        cell = min(span // (9 * 6 - 1), (inner - gap) // 14)
        top = (h - (14 * cell + gap)) // 2
        for k, (text, colour) in enumerate((("KARTODROM", RED), ("GOSTYŃ", (0.06, 0.06, 0.06)))):
            _text(img, text, (w - cell * (len(text) * 6 - 1)) // 2, top + k * (7 * cell + gap), cell, colour)
    yy, xx = np.ogrid[:h, :w]
    for gx in (int(0.04 * ppm), w - int(0.04 * ppm)):  # grommets
        for gy in (int(0.04 * ppm), h - int(0.04 * ppm)):
            img[np.abs(np.hypot(xx - gx, yy - gy) - 0.012 * ppm) < 0.006 * ppm] = (0.6, 0.6, 0.58)
    tone = noise((h, w), 30, seed + 1) * 0.02
    return np.clip(img * (1 + tone[..., None]), 0, 1), ht


def red_roof(size=256, seed=245, colour=(0.62, 0.20, 0.15)):
    """Roof sheet of the dark shed north of the annex, red, 8 m tile."""
    g = noise((size, size), 1.0, seed) * 0.05
    rib = (((np.arange(size) + 8) % 16) < 3)[None, :] * np.ones((size, 1))  # ribs clear of the tile edge
    img = np.asarray(colour) * ((1 + g) * np.where(rib > 0, 0.85, 1.0))[..., None]
    return np.clip(img, 0, 1), rib + 0.2 * g


BOOTH_H, BOOTH_W = 5.8, 4.2  # the booth: floor of the door to the roof's front edge, and its width (surface model)
BOOTH_FLOOR = 2.08  # the upper storey's underside; it juts out over the lower one


def _booth_wall(ppm, seed):
    img, ht = _facade_base(int(BOOTH_W * ppm), int(BOOTH_H * ppm), WALL_YELLOW, seed, grain=0.02)
    return img, ht


def booth_facade(seed=220, ppm=80):
    """Race control booth, its plain sides (BOOTH_W x BOOTH_H, once per wall): yellow, red slabs stepping up."""
    img, ht = _booth_wall(ppm, seed)
    for k in range(7):
        for x in ((1.9, 2.75) if k % 2 else (2.3,)):
            _slab(img, ht, ppm, x + 0.05 * k, BOOTH_FLOOR + 0.05 + 0.42 * k, 0.42, 0.42, ACCENT_RED, 0.25)
    return img, ht


def booth_side(seed=221, ppm=80):
    """The booth's north wall: as the plain ones, with the upper storey's door near the front corner (right)."""
    img, ht = booth_facade(seed, ppm)
    _rect(img, ht, ppm, 2.95, 3.85, BOOTH_FLOOR + 0.05, 4.35, WALL_YELLOW, 0.3)
    _rect(img, ht, ppm, 3.0, 3.8, BOOTH_FLOOR + 0.1, 4.3, (0.80, 0.62, 0.22), -0.4)
    _rect(img, ht, ppm, 3.12, 3.68, 3.75, 4.2, (0.28, 0.33, 0.38), -0.7)
    return img, ht


def booth_sign(seed=225, ppm=120):
    """The booth's front to the track, mapped once across the wall (BOOTH_W x BOOTH_H), traced from the project
    author's photo (autumn 2026): yellow brick pilasters, three big panes in white frames, the red field with the
    track's slanted pattern, the red double door below. The tiled mansard over the windows is geometry (awning)."""
    img, ht = _booth_wall(ppm, seed)
    q = lambda x, y: ((x - 690) / 725 * BOOTH_W, (1375 - y) / 180)  # photo pixels -> metres
    fill = lambda pts, colour, depth=0.0: _fill(img, ht, ppm, [q(*p) for p in pts], colour, depth)
    fill([(770, 1000), (1410, 1000), (1410, 965), (1358, 965), (1358, 785), (770, 785)], ACCENT_RED)
    fill([(690, 1000), (1305, 1000), (1326, 940), (1185, 937), (1212, 865), (1030, 862), (1003, 932), (690, 928)], WALL_YELLOW)
    fill([(770, 898), (883, 898), (904, 840), (786, 840)], WALL_YELLOW)
    for x0, x1 in ((690, 770), (1358, 1415)):  # brick pilasters: joints every 8 cm
        (a, z0), (b, z1) = q(x0, 965), q(x1, 540)
        z = np.arange(img.shape[0]) / ppm
        rows = (z > z0) & (z < z1)
        ja, jb = max(0, int(a * ppm)), int(b * ppm)
        ht[rows, ja:jb] = 0.7
        joint = rows & ((z % 0.08) < 0.012)
        ht[joint, ja:jb] = 0.0
        img[joint, ja:jb] *= 0.82
    (a, z0), (b, z1) = q(772, 785), q(1355, 520)
    _rect(img, ht, ppm, a, b, z0 - 0.05, z0, (0.10, 0.10, 0.11), 0.6)  # sill
    _rect(img, ht, ppm, a, b, z0, z1, (0.90, 0.91, 0.92), 0.2)
    for x0, x1 in ((780, 958), (978, 1146), (1166, 1342)):
        (c, _), (d, _) = q(x0, 0), q(x1, 0)
        i0, i1, j0, j1 = int((z0 + 0.06) * ppm), int(z1 * ppm), int(c * ppm), int(d * ppm)
        ramp = np.linspace(0.75, 1.15, i1 - i0)[:, None, None]  # the sky in the glass, brighter towards the top
        img[i0:i1, j0:j1] = np.asarray((0.34, 0.39, 0.43)) * ramp
        ht[i0:i1, j0:j1] = -0.8
    (a, _), (b, top) = q(938, 1375), q(1200, 1028)
    _rect(img, ht, ppm, a, b, 0, top, ACCENT_RED, 0.2)
    _rect(img, ht, ppm, (a + b) / 2 - 0.01, (a + b) / 2 + 0.01, 0, top, (0.3, 0.04, 0.03), -0.6)
    _rect(img, ht, ppm, 0, BOOTH_W, BOOTH_FLOOR - 0.03, BOOTH_FLOOR, (0.55, 0.42, 0.12), -0.5)
    return np.clip(img, 0, 1), ht


def pantile(ppm=160):
    """Black pressed-metal roof tiles, one 1.44 m x 1.2 m tile (8 pans, 3 courses): the booth's mansard."""
    w, h = int(1.44 * ppm), int(1.2 * ppm)
    x, z = np.meshgrid((np.arange(w) + 0.5) / w * 8, (np.arange(h) + 0.5) / h * 3)
    wave = 0.5 + 0.5 * np.cos(2 * np.pi * x)
    course = (z + 0.06 * np.cos(2 * np.pi * x)) % 1.0  # 0 at a course's lower lip
    img = np.asarray((0.085, 0.09, 0.10)) * (0.75 + 0.6 * wave)[..., None]
    img[course < 0.07] *= 0.45
    return np.clip(img, 0, 1), 1.5 * wave + (1.0 - course)


GARAGE_H = 3.0


def garage_facade(seed=231, ppm=64):
    """Kart garage by the paddock gate, a 3 m x 3 m tile of its plain sides: slate grey sheet (author's photos)."""
    img, ht = _facade_base(int(3 * ppm), int(3 * ppm), (0.27, 0.31, 0.35), seed, grain=0.02)
    _rect(img, ht, ppm, 0, 3, GARAGE_H - 0.1, GARAGE_H, (0.17, 0.19, 0.21), 0.5)
    return img, ht


def garage_sign(length=7.6, seed=232, ppm=80):
    """Its front (`length` x 3 m, once): two wide up-and-over doors, light grey trims between them."""
    img, ht = _facade_base(int(length * ppm), int(3 * ppm), (0.27, 0.31, 0.35), seed, grain=0.02)
    trim = (0.44, 0.47, 0.50)
    for x in (0, length / 2 - 0.09, length - 0.16):
        _rect(img, ht, ppm, x, x + 0.18, 0, 2.9, trim, 0.6)
    for x in (0.2, length / 2 + 0.11):
        _rect(img, ht, ppm, x, x + length / 2 - 0.32, 0.03, 2.72, (0.31, 0.36, 0.41), -0.5)
        _rect(img, ht, ppm, x, x + length / 2 - 0.32, 2.72, 2.8, trim, 0.2)
    _rect(img, ht, ppm, 0, length, GARAGE_H - 0.1, GARAGE_H, (0.17, 0.19, 0.21), 0.5)
    return img, ht


def cone(ppm=128):
    """Traffic cone: v up its side, orange-red with two white bands (u goes round)."""
    img = np.ones((ppm, 32, 3)) * np.asarray((0.80, 0.13, 0.06))
    for a, b in ((0.30, 0.48), (0.66, 0.82)):
        img[int(a * ppm):int(b * ppm)] = (0.92, 0.92, 0.90)
    return img, np.zeros((ppm, 32))


ROAD_TEXT, ROAD_TEXT_M = "KARTODROM GOSTYŃ", (7.2, 0.65)  # trackgen.ROAD_TEXT_M: length x height, 0.5 m letters + the accent


def road_text(seed=280, ppm=128):
    """The track's name painted along the start straight, RGBA: worn white block letters, alpha outside them."""
    w, h = int(ROAD_TEXT_M[0] * ppm), int(ROAD_TEXT_M[1] * ppm)
    mask = np.zeros((h, w, 3))
    _letters(mask, ROAD_TEXT, 0.0, 0.0, ROAD_TEXT_M[0] / 95, 0.5 / 7, 1.0, ppm)
    worn = np.clip(0.9 + 0.12 * noise((h, w), 1.5, seed), 0, 1)
    white = np.ones((h, w, 3)) * np.asarray(WHITE)
    return np.dstack((white, mask[..., 0] * worn))


BRAKE_TEXT, BRAKE_TEXT_M = "HAMUJ", (1.46, 0.31)  # trackgen.BRAKE_TEXT_M


def brake_text(seed=281, ppm=256):
    """HAMUJ (brake) in front of the corners, RGBA like road_text (orthophoto 2026-04: 1.46 x 0.31 m)."""
    w, h = int(BRAKE_TEXT_M[0] * ppm), int(BRAKE_TEXT_M[1] * ppm)
    mask = np.zeros((h, w, 3))
    _letters(mask, BRAKE_TEXT, 0.0, 0.0, BRAKE_TEXT_M[0] / 29, BRAKE_TEXT_M[1] / 7, 1.0, ppm)
    worn = np.clip(0.88 + 0.12 * noise((h, w), 2, seed), 0, 1)
    return np.dstack((np.ones((h, w, 3)) * np.asarray(WHITE), mask[..., 0] * worn))


def crack(w=256, h=2048, seed=282):
    """Cracks in the asphalt, RGBA, a 4 m tile along v; across: left half "sealed" (a smear of light grey sealant with
    the crack open again in its middle, as on the ground photo of 2025), right half "open" (a thin dark crack with
    crumbled, slightly darker edges). Both wander across their half."""
    half = w // 2
    y = np.arange(h) / h * 2 * np.pi
    rng = np.random.default_rng(seed)

    def wander(amp, lo, hi):  # periodic along v, so the tile repeats without a jump
        k = np.arange(lo, hi)
        a, p = rng.normal(size=len(k)) / k ** 0.8, rng.uniform(0, 2 * np.pi, len(k))
        s = (a[:, None] * np.sin(k[:, None] * y + p[:, None])).sum(0)
        return amp * s / np.abs(s).max()
    x = (np.arange(half) + 0.5) / half - 0.5  # across one half, -0.5 .. 0.5 of the ribbon
    rough = noise((h, half), 3, seed + 1)
    out = np.zeros((h, w, 4))
    # sealed: the band's two edges wander on their own
    mid = wander(0.06, 2, 20)
    core = np.abs(x[None] - (mid + wander(0.05, 12, 90))[:, None])
    left, right = 0.23 + wander(0.09, 4, 50), 0.23 + wander(0.09, 4, 50)
    d = x[None] - mid[:, None]
    band = np.minimum(d + left[:, None], right[:, None] - d) + 0.012 * rough
    gap = np.clip(0.017 + wander(0.016, 3, 40), 0.004, 1)[:, None]
    dark = smoothstep(gap + 0.014, gap, core)
    rgb = mix(np.ones((h, half, 3)) * (0.50, 0.49, 0.47) * (1 + 0.05 * rough[..., None]), (0.10, 0.10, 0.10), dark)
    out[:, :half] = np.dstack((np.clip(rgb, 0, 1), np.maximum(0.75 * smoothstep(0.0, 0.04, band), 0.95 * dark)))
    # open
    core = np.abs(x[None] - (wander(0.10, 2, 20) + wander(0.06, 12, 90))[:, None])
    gap = np.clip(0.035 + wander(0.025, 3, 60), 0.008, 1)[:, None]
    dark = smoothstep(gap + 0.03, gap, core + 0.008 * rough)
    crumb = 0.35 * smoothstep(0.20, 0.03, core + 0.02 * rough)
    out[:, half:] = np.dstack((np.ones((h, half, 3)) * (0.15, 0.15, 0.15), np.maximum(0.9 * dark, crumb)))
    out[:, [0, half - 1, half, w - 1], 3] = 0  # nothing bleeds from one half into the other
    return out


# landmarks on the skyline (trackgen._landmarks)
BRICK = (0.50, 0.24, 0.17)


def _bricks(w, h, ppm, seed):
    img, ht = _facade_base(w, h, BRICK, seed, grain=0.045)
    img[(np.arange(h) % max(4, int(0.6 * ppm))) < 1] *= 0.86  # courses, as they read from 200 m and more
    return img, ht * 0.3


def _lancet(img, ht, ppm, cx, z0, w, h, colour):
    """A pointed Gothic opening, its sill at z0."""
    n = 8
    arch = [(cx + w / 2 * math.cos(math.pi / 2 * k / n) ** 0.7, z0 + h - w + w * math.sin(math.pi / 2 * k / n)) for k in range(n + 1)]
    left = [(2 * cx - x, z) for x, z in arch[::-1]]
    _fill(img, ht, ppm, [(cx - w / 2, z0), (cx + w / 2, z0)] + arch + left, colour, -1.0)


def church_tower(seed=290, ppm=24):
    """The parish church tower (St Margaret's), one side 9.5 m x 41 m: brick, corner buttresses, louvred lancets."""
    w, h = int(9.5 * ppm), int(41 * ppm)
    img, ht = _bricks(w, h, ppm, seed)
    for x0 in (0, 8.1):
        _rect(img, ht, ppm, x0, x0 + 1.4, 0, 37.0, tuple(0.88 * c for c in BRICK), 0.5)
    for z in (14.0, 25.0, 37.2, 40.0):
        _rect(img, ht, ppm, 0, 9.5, z, z + 0.45, tuple(1.2 * c for c in BRICK), 0.8)
    dark = (0.10, 0.08, 0.08)
    _lancet(img, ht, ppm, 4.75, 29.0, 1.9, 6.2, dark)
    _lancet(img, ht, ppm, 4.75, 16.5, 2.6, 7.6, dark)
    for x in (2.4, 7.1):
        _lancet(img, ht, ppm, x, 16.5, 1.2, 7.0, (0.58, 0.45, 0.36))  # blind, plastered niches
    return np.clip(img, 0, 1), ht


def church_wall(seed=291, ppm=32):
    """Its nave, an 8 m x 8 m tile: brick, a tall lancet window between buttresses."""
    img, ht = _bricks(8 * ppm, 8 * ppm, ppm, seed)
    _lancet(img, ht, ppm, 4.0, 1.8, 1.7, 5.6, (0.11, 0.12, 0.14))
    _rect(img, ht, ppm, 0.3, 1.2, 0, 7.2, tuple(1.12 * c for c in BRICK), 0.5)
    return np.clip(img, 0, 1), ht


def silo_wall(seed=293, ppm=16):
    """The great silo north of the hill, a 16 m x 16 m tile: weathered light concrete, faint vertical joints."""
    img, ht = _facade_base(16 * ppm, 16 * ppm, (0.64, 0.66, 0.67), seed, grain=0.03)
    img[:, (np.arange(16 * ppm) % (2 * ppm)) < 1] *= 0.93
    return img, ht


def monument(seed=294, size=256):
    """The monument's head on the castle hill, one side: rusty steel plates with the red cross pattée."""
    img = np.ones((size, size, 3)) * np.asarray((0.34, 0.24, 0.17))
    img *= 1 + 0.35 * noise((size, size), 18, seed)[..., None]
    img[:, (np.arange(size) % (size // 3)) < 2] *= 0.6
    x, z = np.meshgrid(np.linspace(-1, 1, size), np.linspace(-1, 1, size))
    arm = lambda a, b: (np.abs(a) < 0.62) & (np.abs(b) < 0.09 + 0.33 * np.abs(a))
    img[arm(x, z) | arm(z, x)] = (0.60, 0.13, 0.08)
    return np.clip(img, 0, 1), np.zeros((size, size))


def shed_facade(seed=230, ppm=80):
    """Kart garages by the paddock, one 3 m x 3 m tile: dark grey trapezoidal sheet with a roller door."""
    w, h = int(3.0 * ppm), int(3.0 * ppm)
    img, ht = _facade_base(w, h, (0.30, 0.32, 0.34), seed)
    x = np.arange(w)
    ribs = (((x + int(0.1 * ppm)) % int(0.2 * ppm)) < int(0.05 * ppm))  # not on the tile edge
    img[:, ribs] *= 1.25
    ht[:, ribs] = 1.0
    _rect(img, ht, ppm, 0.3, 2.7, 0.0, 2.4, (0.55, 0.56, 0.56), -0.4)
    rows = (np.arange(h) % int(0.1 * ppm)) < 2  # roller door slats (rows from the bottom)
    sub = img[:int(2.4 * ppm), int(0.3 * ppm):int(2.7 * ppm)]
    sub[rows[:int(2.4 * ppm)]] *= 0.8
    return np.clip(img, 0, 1), ht


# houses round the track (the surroundings): plaster colours, one per material far_wall_<k> (trackgen.FAR_WALL_COLOURS):
# white, cream, light grey, ochre, pale salmon, pale green
FAR_WALL_PLASTERS = [(0.84, 0.83, 0.80), (0.84, 0.78, 0.66), (0.70, 0.70, 0.69), (0.80, 0.68, 0.47),
                     (0.80, 0.66, 0.57), (0.71, 0.75, 0.65)]


def house_facade(colour, seed, ppm=36):
    """A plastered house wall seen from afar: trackgen.FAR_WALL_TILES window bays x storeys (FAR_BAY_M x FAR_STOREY_M
    each), white-framed windows with a sill, differing in what shows behind the glass - dark room, curtains, a roller
    blind partly down. Plain plaster under the sills (trackgen.FAR_BLANK_V)."""
    from trackgen import FAR_BAY_M, FAR_STOREY_M, FAR_WALL_TILES
    nu, nv = FAR_WALL_TILES
    w, h = round(nu * FAR_BAY_M * ppm), round(nv * FAR_STOREY_M * ppm)
    img, ht = _facade_base(w, h, colour, seed, grain=0.012)
    ht *= 0.5  # fine render: at this distance its relief would only glitter
    rng = np.random.default_rng(seed)
    ww, wh = 1.5, 1.4
    for i in range(nu):
        for j in range(nv):
            x, z = (i + 0.5) * FAR_BAY_M - ww / 2, j * FAR_STOREY_M + 0.85
            _rect(img, ht, ppm, x - 0.1, x + ww + 0.1, z - 0.14, z - 0.06, (0.52, 0.51, 0.49), 0.5)  # sill
            _rect(img, ht, ppm, x - 0.07, x + ww + 0.07, z - 0.07, z + wh + 0.07, (0.86, 0.86, 0.84), 0.3)
            for x0 in (x, x + ww / 2 + 0.03):  # two sashes, the glass lighter towards the top (the sky in it)
                j0, j1, i0, i1 = (int(c * ppm) for c in (x0, x0 + ww / 2 - 0.03, z, z + wh))
                t = np.linspace(0, 1, i1 - i0)[:, None, None]
                glass = np.array((0.13, 0.16, 0.19)) * (1 - t) + np.array((0.30, 0.36, 0.42)) * t
                if rng.random() < 0.45:
                    glass = 0.5 * glass + 0.5 * np.array((0.62, 0.61, 0.57))  # curtains
                img[i0:i1, j0:j1], ht[i0:i1, j0:j1] = glass, -0.6
            if rng.random() < 0.3:
                _rect(img, ht, ppm, x, x + ww, z + wh * rng.uniform(0.35, 0.8), z + wh, (0.68, 0.66, 0.61), 0.1)  # blind
    return np.clip(img, 0, 1), ht


def hall_facade(seed=310, ppm=64):
    """Warehouses and shops round the track (trackgen.FAR_HALL_TILE_M wide): light grey trapezoidal sheet with a
    concrete plinth and a dark flashing at the eave. Two rows (v), each the whole height of a wall (~7 m): plain with a
    strip of windows high up, and with a roller door and a side door (trackgen puts it on the side away from the track)."""
    from trackgen import FAR_HALL_TILE_M
    w, wall = int(FAR_HALL_TILE_M * ppm), 7.0
    rows = []
    for doors in (False, True):
        h = int(wall * ppm)
        img, ht = _facade_base(w, h, (0.63, 0.65, 0.66), seed + doors, grain=0.012)
        rib = (np.arange(w) % 16) / 16  # 0.25 m ribs, whole ones per tile
        prof = smoothstep(0.0, 0.2, rib) * smoothstep(0.65, 0.45, rib)
        img *= (0.90 + 0.12 * prof)[None, :, None]
        ht = 0.1 * ht + prof[None, :]
        img[:, ::int(w / 6)] *= 0.93  # joints of the sheets
        if doors:
            _rect(img, ht, ppm, 1.0, 4.6, 0.0, 4.0, (0.48, 0.50, 0.53), -0.5)
            for z in np.arange(0.1, 4.0, 0.4):
                _rect(img, ht, ppm, 1.0, 4.6, z, z + 0.05, (0.40, 0.42, 0.45), -0.7)
            _rect(img, ht, ppm, 5.0, 5.7, 0.0, 2.1, (0.36, 0.38, 0.41), -0.3)
        else:
            _rect(img, ht, ppm, 0.0, FAR_HALL_TILE_M, 5.0, 5.9, (0.80, 0.81, 0.81), 0.2)
            for k in range(4):
                x0 = FAR_HALL_TILE_M * k / 4 + 0.05
                _rect(img, ht, ppm, x0, x0 + FAR_HALL_TILE_M / 4 - 0.1, 5.07, 5.83, (0.24, 0.29, 0.34), -0.5)
            _rect(img, ht, ppm, 0.0, FAR_HALL_TILE_M, 0.0, 0.45, (0.50, 0.50, 0.49), 0.6)
        _rect(img, ht, ppm, 0.0, FAR_HALL_TILE_M, 6.8, 7.0, (0.30, 0.32, 0.34), 0.8)
        rows.append((img, ht))
    return np.clip(np.concatenate([r[0] for r in rows]), 0, 1), np.concatenate([r[1] for r in rows])


def roof(size=512, seed=240):
    """Flat roof membrane / gravel, 8 m tile (the plates' uv): mid grey, mottled."""
    g = noise((size, size), 1.0, seed) * 0.04 + noise((size, size), 30, seed + 1) * 0.05
    return np.clip(np.asarray((0.46, 0.46, 0.45)) * (1 + g[..., None]), 0, 1), 0.4 * noise((size, size), 1.0, seed + 2)


def timing_board(w=512, h=256, seed=250):
    """The timing screen: black, a blue header and rows of white / yellow / green characters (the Facebook photo)."""
    img = np.full((h, w, 3), 0.03)
    img[h - 34:h - 6, 8:w - 8] = (0.10, 0.25, 0.65)
    rng = np.random.default_rng(seed)
    for r in range(7):
        y = h - 50 - r * 28
        for c, (x0, x1, col) in enumerate(((14, 40, (0.95, 0.85, 0.2)), (52, 300, (0.92, 0.92, 0.92)),
                                            (320, 420, (0.3, 0.9, 0.35)), (430, 498, (0.95, 0.85, 0.2)))):
            x = x0
            while x < x1:
                cw = int(rng.integers(8, 13))
                if rng.random() > 0.12:
                    img[y - 16:y, x:x + cw - 3] = col
                x += cw
    return img, np.zeros((h, w))


def lamp_atlas(w=64, h=64):
    """Lamp posts and the board frame: u 0..0.5 dark grey metal, u 0.5..1 the white luminaire."""
    img = np.empty((h, w, 3))
    img[:, :w // 2] = (0.20, 0.21, 0.22)
    img[:, w // 2:] = (0.72, 0.74, 0.75)  # galvanised steel: fence posts, gates; luminaires
    return img, np.zeros((h, w))


def railing(w=256, h=16):
    """Steel railing tube, red and yellow stripes (one of each per trackgen RAIL_STRIPE_M along u; author's photo)."""
    img = np.empty((h, w, 3))
    img[:, :w // 2] = (0.72, 0.08, 0.07)
    img[:, w // 2:] = (0.90, 0.62, 0.12)
    shade = 0.75 + 0.25 * np.sin(np.linspace(0, np.pi, h))[:, None, None]  # round tube
    return np.clip(img * shade, 0, 1), np.zeros((h, w))


PHOTO_SATURATION, PHOTO_GAIN = 1.8, 0.92


def grade_photo(rgb, sat=PHOTO_SATURATION, gain=PHOTO_GAIN):
    """Aerial photo -> texture colours: the haze leaves the grass pale and bluish (0.31 0.36 0.28 on the 5 cm photo,
    vs 0.30 0.33 0.18 for diffuse x detail on the Kunos tracks and 0.33 0.45 0.22 on a ground photo of the track).
    Saturation up around the luminance, a little darker; greys (asphalt) keep their tone."""
    lum = (rgb * np.array([0.2126, 0.7152, 0.0722])).sum(-1, keepdims=True)
    return np.clip((lum + (rgb - lum) * sat) * gain, 0, 1)


def heal_verge(rgb, hard, px_per_m, near_m=0.4, far_m=0.8, seed=95):
    """The photo's own white edge lines, asphalt and kerb paint out of the grass beside the track: within near_m of
    the modelled surfaces (hard: their mask on the photo) the ground is filled in from beyond far_m, fading into the
    untouched photo between the two. The photo's line doesn't lie exactly under the modelled one and its pixels blur,
    so it showed as a pale ragged strip along the asphalt."""
    grow = lambda m, d: _box_blur(m.astype(float), max(1, round(d * px_per_m))) > 1e-6
    near, far = grow(hard, near_m), grow(hard, far_m)
    w = (~far).astype(float)
    fill = rgb * w[..., None]
    for r in (0.3, 0.6, 1.2, 2.5, 5.0):  # outward ring by ring, as in tree_bake._finish
        gap = far & (w == 0)
        if not gap.any():
            break
        px = max(1, round(r * px_per_m))
        den = _box_blur(w, px)
        ok = gap & (den > 1e-3)
        for k in range(3):
            fill[..., k][ok] = _box_blur(fill[..., k], px)[ok] / den[ok]
        w = np.where(ok, 1.0, w)
    fade = np.clip(_box_blur(near.astype(float), max(1, round((far_m - near_m) / 2 * px_per_m))) * 2, 0, 1) * (w > 0)
    grain = 1 + 0.05 * noise((1024, 1024), 1.5, seed) + 0.05 * noise((1024, 1024), 8, seed + 1)
    reps = [-(-n // 1024) for n in rgb.shape[:2]]
    fill *= np.tile(grain, reps)[:rgb.shape[0], :rgb.shape[1], None]
    return np.clip(mix(rgb, fill, fade), 0, 1)


def lift_shadows(rgb, px_per_m, level=0.75, most=2.2):
    """The aerial photo's shadows out of the ground (the game casts its own): where the photo, averaged over ~1 m, is
    darker than `level` x its usual brightness, it is brightened towards that and its blue cast (skylight) turned to
    the grass's colour. Brighter ground stays as it is."""
    weights = np.array([0.2126, 0.7152, 0.0722])
    lum = (rgb * weights).sum(-1)
    k = max(1, round(0.5 * px_per_m))
    local = np.maximum(_box_blur(_box_blur(lum, k), k), 0.02)
    grass = (rgb[..., 1] > rgb[..., 0]) & (rgb[..., 1] > rgb[..., 2] * 1.1) & (lum > 0.08)
    if not grass.any():
        return rgb
    usual = np.median(lum[grass])
    tone = np.median(rgb[grass], axis=0) / max((np.median(rgb[grass], axis=0) * weights).sum(), 1e-6)
    gain = np.clip(level * usual / local, 1, most)
    w = np.clip((gain - 1) / 0.5, 0, 1)[..., None] * 0.8
    lit = lum * gain
    return np.clip(rgb * gain[..., None] * (1 - w) + lit[..., None] * tone * w, 0, 1)


def tree_clumps(cell=256, looks=4, seed=310):
    """The leaf clumps (tree_bake.clumps' layout) without the tree models: round pieces of the procedural crowns."""
    src = tree_atlas(w=2 * cell, h=2 * cell)
    y, x = (np.mgrid[0:cell, 0:cell] + 0.5) / cell - 0.5
    out = np.zeros((4 * cell, looks * cell, 4))
    for k, kind in enumerate((4, 5, 1, 2)):
        crop = src[cell - cell // 4:2 * cell - cell // 4, kind * 2 * cell + cell // 2:kind * 2 * cell + cell // 2 + cell]
        for row in range(4):
            ragged = noise((cell, cell), 4, seed + 4 * k + row)
            piece = crop[:, ::-1] if row % 2 else crop
            a = (np.hypot(x, y) < 0.40 + 0.035 * ragged) * piece[..., 3]
            out[row * cell:(row + 1) * cell, k * cell:(k + 1) * cell] = np.dstack((piece[..., :3] * (1.0 if row < 2 else 0.62), a))
    return out


def bark(birch=False, size=512, seed=312):
    """Bark, u once round the trunk, v 2 m: brown with upright furrows, or a birch's white with dark bands."""
    y, x = np.mgrid[0:size, 0:size] / size
    fine, slow = noise((size, size), 2, seed), noise((size, size), 25, seed + 1)
    if birch:
        rng, marks = np.random.default_rng(seed), np.zeros((size, size))
        for _ in range(60):
            cx, cy, w, h = rng.random(), rng.random(), rng.uniform(0.03, 0.14), rng.uniform(0.003, 0.010)
            dx, dy = (x - cx + 0.5) % 1 - 0.5, (y - cy + 0.5) % 1 - 0.5
            marks = np.maximum(marks, np.clip(1.5 - (dx / w) ** 2 - (dy / h) ** 2, 0, 1))
        col = mix(np.full((size, size, 3), (0.70, 0.68, 0.63)) * (1 + 0.05 * slow + 0.04 * fine)[..., None], (0.13, 0.12, 0.11), marks)
        return np.clip(col, 0, 1), -0.4 * marks
    furrow = np.abs(np.sin(2 * np.pi * (7 * x) + 1.1 * slow)) ** 0.6
    col = np.array((0.33, 0.27, 0.21)) * (0.45 + 0.6 * furrow + 0.08 * fine)[..., None]
    return np.clip(col, 0, 1), furrow


def tarp(colour, size=512, seed=314):
    """Weathered plastic sheet, 2 m: creases, dust, a few pale sheen streaks."""
    slow, mid, fine = noise((size, size), 45, seed), noise((size, size), 10, seed + 1), noise((size, size), 1.5, seed + 2)
    crease = np.exp(-(noise((size, size), 22, seed + 3) / 0.10) ** 2)
    col = np.array(colour) * (1 + 0.14 * slow + 0.08 * mid + 0.03 * fine)[..., None]
    col = mix(col, (0.62, 0.68, 0.64), 0.08 * crease)
    return np.clip(mix(col, (0.40, 0.36, 0.28), 0.35 * smoothstep(0.6, 1.8, slow)), 0, 1), 0.3 * crease + 0.5 * mid


def clone_patch(rgb, poly, shift, feather):
    """Clone stamp on a photo (h, w, 3), in place: inside the polygon (px: x, y) the pixels `shift` = (dx, dy) px away,
    the edge softened over `feather` px. For what the photo shows where the model has its own object (features
    "photo_clean")."""
    h, w, _ = rgb.shape
    (xs, ys), m = zip(*poly), int(2 * feather) + 2
    x0, x1, y0, y1 = max(int(min(xs)) - m, 0), min(int(max(xs)) + m, w), max(int(min(ys)) - m, 0), min(int(max(ys)) + m, h)
    Y, X = np.mgrid[y0:y1, x0:x1] + 0.5
    inside = np.zeros(X.shape, bool)
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if ay != by:
            inside ^= ((ay > Y) != (by > Y)) & (X < (bx - ax) * (Y - ay) / (by - ay) + ax)
    k = max(1, int(feather))
    mask = np.clip(_box_blur(_box_blur(inside.astype(float), k), k) * 1.6, 0, 1)[..., None]
    src = rgb[np.clip(np.arange(y0, y1) + round(shift[1]), 0, h - 1)][:, np.clip(np.arange(x0, x1) + round(shift[0]), 0, w - 1)]
    rgb[y0:y1, x0:x1] = rgb[y0:y1, x0:x1] * (1 - mask) + src * mask


def far_fields(size=2048, seed=296):
    """The farmland beyond the surroundings, one HORIZON_FIELDS_M tile: long strips of fields in the colours of the
    graded orthophoto (young wheat, stubble, ploughed soil, meadow) with faint tractor lines."""
    rng = np.random.default_rng(seed)
    colours = [(0.17, 0.25, 0.10), (0.21, 0.29, 0.12), (0.14, 0.21, 0.09), (0.33, 0.31, 0.19), (0.28, 0.24, 0.16), (0.23, 0.27, 0.13)]
    out, y, x = np.zeros((size, size, 3)), *np.mgrid[0:size, 0:size]
    stack = [(0, 0, size, size)]
    while stack:
        x0, y0, x1, y1 = stack.pop()
        w, h = x1 - x0, y1 - y0
        if max(w, h) > size * 0.30 or (w * h > (size * 0.13) ** 2 and rng.random() < 0.75):
            t = rng.uniform(0.3, 0.7)
            stack += ([(x0, y0, x0 + int(w * t), y1), (x0 + int(w * t), y0, x1, y1)] if w > h * rng.uniform(0.5, 1.6) else
                      [(x0, y0, x1, y0 + int(h * t)), (x0, y0 + int(h * t), x1, y1)])
            continue
        rows = 1 + 0.05 * np.sin((x if w < h else y)[y0:y1, x0:x1] * 2 * np.pi / 14)
        out[y0:y1, x0:x1] = np.array(colours[rng.integers(len(colours))]) * rng.uniform(0.9, 1.1) * rows[..., None]
        out[y0:y0 + 2, x0:x1] *= 0.75
        out[y0:y1, x0:x0 + 2] *= 0.75
    grain = 1 + 0.06 * noise((size, size), 2, seed) + 0.08 * noise((size, size), 60, seed + 1)
    return np.clip(out * grain[..., None], 0, 1), np.zeros((size, size))


def treeline(atlas, kinds, order, w=4096, h=512, seed=297):
    """A strip of distant wood (RGBA, repeats along u) put together from the tree atlas's sprites: three rows of trees,
    the back ones taller and darker, solid at the foot. order = the kinds to use, (kind, its width / height)."""
    cell = atlas.shape[0] // 2
    rng, out = np.random.default_rng(seed), np.zeros((h, w, 4))
    out[..., :3] = (0.12, 0.16, 0.07)
    for row, (tall, dark, step) in enumerate(((0.92, 1.0, 0.36), (0.80, 1.15, 0.36), (0.62, 1.3, 0.40))):
        x = 0.0
        while x < w:
            kind, slim = order[rng.integers(len(order))]
            th = int(h * tall * rng.uniform(0.78, 1.08))
            th = min(th, h - 2)
            tw = max(8, int(th * slim / 0.83))
            view = rng.integers(2) * cell
            sprite = atlas[view:view + cell, kind * cell:(kind + 1) * cell]
            iy = (np.arange(th) + 0.5) * cell / th
            ix = (np.arange(tw) + 0.5) * cell / tw
            if rng.random() < 0.5:
                ix = ix[::-1]
            f = max(1, cell // th)  # averaged down, not point sampled
            s = sum(sprite[np.clip(iy + d * cell / th / f - cell / th / 2, 0, cell - 1).astype(int)][:, np.clip(ix, 0, cell - 1).astype(int)]
                    for d in range(f)) / f
            cols = (int(x) + np.arange(tw)) % w
            a = np.clip(s[..., 3:] * 1.5, 0, 1)
            out[:th, cols, :3] = out[:th, cols, :3] * (1 - a) + s[..., :3] * dark * a
            out[:th, cols, 3:] = np.maximum(out[:th, cols, 3:], a)
            x += tw * step * rng.uniform(0.7, 1.3)
    foot = int(0.26 * h)
    out[:foot, :, 3] = 1.0
    out[..., :3] = out[..., :3] * 0.88 + np.array((0.50, 0.56, 0.62)) * 0.12  # a kilometre of air in front of it
    return np.clip(out, 0, 1)


def write_png(path, rgba):
    """(h, w, 4) 0..1, row 0 = bottom -> 8-bit RGBA PNG (straight alpha, written as is - no premultiplying)."""
    import struct
    import zlib
    h, w, _ = rgba.shape
    px = np.round(np.clip(rgba[::-1], 0, 1) * 255).astype(np.uint8)
    raw = np.concatenate((np.zeros((h, 1), np.uint8), px.reshape(h, w * 4)), axis=1).tobytes()
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# name -> (maker, normal-map strength); trackgen's material names
SURFACES = {"road": (asphalt, 6.0), "concrete": (concrete, 4.0), "kerb": (kerb_stripes, 3.0),
            "kerb_apron": (kerb_apron, 4.0), "kerb_concrete": (kerb_concrete, 4.0), "paint_white": (paint_white, 2.0),
            # the pour along the edge before the finish line: red with the white border, no blue (5 cm photo)
            "kerb_apron_red": (lambda: kerb_apron(red_end=0.86, blue_end=0.86, seed=45), 4.0),
            "paint_mint": (lambda: paint_white(seed=65, colour=(0.28, 0.55, 0.45)), 2.0),  # grid boxes: green on the
            # photos from the ground (kartodrom-gostyn.pl, September 2026), the April orthophoto washes them out to mint
            "chequer": (chequer, 2.0),
            "tyre_red": (lambda: tyre((0.62, 0.08, 0.06), seed=70), 2.0),
            "tyre_yellow": (lambda: tyre((0.88, 0.70, 0.12), seed=80), 2.0),
            "tyre_black": (lambda: tyre(RUBBER, painted=False, seed=90), 2.0),  # unpainted rows (embankment)
            "bench": (bench_atlas, 2.0),
            "paint_blue": (lambda: paint_white(seed=66, colour=(0.45, 0.62, 0.82)), 2.0),  # paddock pit strip
            "paint_yellow": (lambda: paint_white(seed=67, colour=(0.86, 0.74, 0.24)), 2.0),  # pit entry / exit lines
            "paint_red": (lambda: paint_white(seed=69, colour=(0.52, 0.27, 0.25)), 2.0),  # faded thin lines by the brake bars
            "club": (club_facade, 2.0), "annex": (annex_facade, 2.0), "annex_sign": (annex_sign, 2.0),
            "roof_red": (red_roof, 2.0), "awning": (pantile, 3.0),
            "booth": (booth_facade, 2.0), "booth_sign": (booth_sign, 2.0), "booth_side": (booth_side, 2.0),
            "garage": (garage_facade, 1.0), "garage_sign": (garage_sign, 2.0), "cone": (cone, 0.5),
            "far_fields": (far_fields, 0.5), "bark": (bark, 2.0), "bark_birch": (lambda: bark(birch=True), 1.0),
            "tarp_green": (lambda: tarp((0.33, 0.41, 0.34)), 1.5),  # 5 cm photo: washed-out green sheets, one grey
            "tarp_foil": (lambda: tarp((0.40, 0.41, 0.44), seed=318), 1.5), "church_tower": (church_tower, 1.0), "church_wall": (church_wall, 1.0), "silo": (silo_wall, 1.0),
            "church_roof": (lambda: red_roof(seed=292, colour=(0.52, 0.20, 0.12)), 1.0), "monument": (monument, 0.5),
            "shed": (shed_facade, 2.0), "far_hall": (hall_facade, 1.5), "roof": (roof, 2.0), "timing_board": (timing_board, 0.5),
            "lamp": (lamp_atlas, 0.5), "railing": (railing, 0.5), "banner": (banner, 0.5),
            "hose": (lambda: paint_white(seed=73, colour=(0.86, 0.36, 0.27)), 0.5),  # orange hoses of the children's track
            "tent": (lambda: paint_white(seed=68, colour=(0.95, 0.95, 0.94)), 0.5),  # canopy canvas
            **{f"far_wall_{k}": ((lambda k=k, c=c: house_facade(c, 300 + k)), 1.0) for k, c in enumerate(FAR_WALL_PLASTERS)}}
# tile seams that must be invisible (0 = along v, 1 = along u): facades repeat along the walls only, the sign and
# the screen are mapped once, the kerb stripes' hard edges repeat every stripe
SEAM_AXES = {"kerb": (1,), "club": (1,), "annex": (1,), "shed": (1,), "far_hall": (1,), "annex_sign": (),
             **{f"tyre_{c}": (1,) for c in ("red", "yellow", "black")},  # round the tyre; v is rows (trackgen.TYRE_V)
             "booth": (), "booth_sign": (), "booth_side": (), "garage": (1,), "garage_sign": (), "cone": (),
             "church_tower": (), "church_wall": (1,), "monument": (), "awning": (1,),
             "timing_board": (),
             "lamp": (), "railing": (), "banner": (), "far_fields": ()}  # flat colours, no relief
