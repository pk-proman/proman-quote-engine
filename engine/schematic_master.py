"""Single-sheet master drawing (A0): shaded isometric render + plan + elevation + schedules.

Isometric renderer: convex solids -> back-face culling -> Lambert shading -> painter's algorithm.
Projection: sx = (x - z)*cos30, sy = (x + z)*0.5 - y   (viewer at +x, +y, +z)
"""
from __future__ import annotations

import math
from datetime import date

try:
    from . import schematic as S
except ImportError:                      # engine/ on sys.path
    import schematic as S

W, H = 1189.0, 841.0                      # A0 landscape (mm)
THETA, PHI = math.radians(28), math.radians(27)          # yaw (flow axis tilt) and camera elevation
RX, RZ = math.cos(THETA), -math.sin(THETA)                  # screen-right axis (x,z)
DX, DZ = math.sin(THETA), math.cos(THETA)                   # horizontal axis towards the viewer
SP, CP = math.sin(PHI), math.cos(PHI)
LIGHT = (-0.55, 0.80, 0.45)
_n = math.sqrt(sum(c * c for c in LIGHT)); LIGHT = tuple(c / _n for c in LIGHT)
V = (DX * CP, SP, DZ * CP)

BODY = dict(HOPPER="#e0a82e", VGF="#e0782a", JAW="#2f67b8", CONE="#2f67b8", VSI="#7a56b5", SCREEN="#2f9a62",
            BIN="#8d98a6", FEEDER="#2f67b8", DIVERTER="#f0c419")


def _hex(c): c = c.lstrip("#"); return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
def _rgb(t): return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in t)


def _shade(base, n, boost=0.0):
    lam = max(0.0, n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2])
    f = 0.50 + 0.55 * lam + boost
    r, g, b = _hex(base)
    return _rgb((r * f, g * f, b * f))


def _norm(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]; vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx); l = math.sqrt(sum(t * t for t in n)) or 1
    return (n[0] / l, n[1] / l, n[2] / l)


class Scene:
    def __init__(self):
        self.solids = []      # (depth, [(pts3d, colour)], edge)

    def add(self, faces, base, edge=True, depth_bias=0.0):
        """faces: list of point-lists (outward winding CCW seen from outside)."""
        allp = [p for f in faces for p in f]
        cx = sum(p[0] for p in allp) / len(allp); cy = sum(p[1] for p in allp) / len(allp); cz = sum(p[2] for p in allp) / len(allp)
        vis = []
        for f in faces:
            n = _norm(f[0], f[1], f[2])
            if n[0] * V[0] + n[1] * V[1] + n[2] * V[2] <= 1e-6: continue
            vis.append((f, _shade(base, n)))
        if vis: self.solids.append((cx * V[0] + cy * V[1] + cz * V[2] + depth_bias, vis, edge))

    # ---- primitives
    def hexa(self, v, base, **kw):
        """v: 8 verts: bottom 0-3 (CCW seen from above), top 4-7."""
        F = [[v[0], v[3], v[2], v[1]], [v[4], v[5], v[6], v[7]], [v[0], v[1], v[5], v[4]], [v[1], v[2], v[6], v[5]], [v[2], v[3], v[7], v[6]], [v[3], v[0], v[4], v[7]]]
        # orient: ensure outward (bottom faces down)
        self.add(F, base, **kw)

    def box(self, x0, y0, z0, dx, dy, dz, base, **kw):
        v = [(x0, y0, z0), (x0 + dx, y0, z0), (x0 + dx, y0, z0 + dz), (x0, y0, z0 + dz),
             (x0, y0 + dy, z0), (x0 + dx, y0 + dy, z0), (x0 + dx, y0 + dy, z0 + dz), (x0, y0 + dy, z0 + dz)]
        self.hexa([v[0], v[3], v[2], v[1], v[4], v[7], v[6], v[5]] if False else v, base, **kw)

    def frustum(self, cx, cz, y0, y1, l0, w0, l1, w1, base, **kw):
        b = [(cx - l0 / 2, y0, cz - w0 / 2), (cx + l0 / 2, y0, cz - w0 / 2), (cx + l0 / 2, y0, cz + w0 / 2), (cx - l0 / 2, y0, cz + w0 / 2)]
        t = [(cx - l1 / 2, y1, cz - w1 / 2), (cx + l1 / 2, y1, cz - w1 / 2), (cx + l1 / 2, y1, cz + w1 / 2), (cx - l1 / 2, y1, cz + w1 / 2)]
        self.hexa(b + t, base, **kw)

    def cyl(self, cx, cz, y0, y1, r0, r1, base, n=18, **kw):
        ang = [2 * math.pi * i / n for i in range(n)]
        b = [(cx + r0 * math.cos(a), y0, cz + r0 * math.sin(a)) for a in ang]
        t = [(cx + r1 * math.cos(a), y1, cz + r1 * math.sin(a)) for a in ang]
        F = [t[::-1][::-1]]  # top
        F = [t]
        for i in range(n):
            j = (i + 1) % n
            F.append([b[j], b[i], t[i], t[j]])
        # winding: top face CCW seen from above needs reversal for normal up
        F[0] = t[::-1]
        self.add(F, base, edge=kw.pop("edge", False), **kw)

    def cone(self, cx, cz, y0, r, h, base, n=26):
        ang = [2 * math.pi * i / n for i in range(n)]
        b = [(cx + r * math.cos(a), y0, cz + r * math.sin(a)) for a in ang]; ap = (cx, y0 + h, cz)
        F = [[b[(i + 1) % n], b[i], ap] for i in range(n)]
        self.add(F, base, edge=False)

    def beam(self, a, b, width, thick, base, **kw):
        """Slab along a->b with horizontal width across the path."""
        dx, dz = b[0] - a[0], b[2] - a[2]; hl = math.hypot(dx, dz) or 1
        px, pz = -dz / hl * width / 2, dx / hl * width / 2
        if hl < 1e-6: px, pz = 0, width / 2
        A = [(a[0] - px, a[1], a[2] - pz), (a[0] + px, a[1], a[2] + pz), (b[0] + px, b[1], b[2] + pz), (b[0] - px, b[1], b[2] - pz)]
        v = A + [(p[0], p[1] + thick, p[2]) for p in A]
        # decide orientation so bottom normal points down
        F = [[v[0], v[1], v[2], v[3]], [v[7], v[6], v[5], v[4]], [v[0], v[4], v[5], v[1]], [v[1], v[5], v[6], v[2]], [v[2], v[6], v[7], v[3]], [v[3], v[7], v[4], v[0]]]
        # ensure outward: check top normal up
        if _norm(F[1][0], F[1][1], F[1][2])[1] < 0: F = [f[::-1] for f in F]
        self.add(F, base, **kw)


def proj(p, k, ox, oy):
    return (ox + (p[0] * RX + p[2] * RZ) * k, oy + ((p[0] * DX + p[2] * DZ) * SP - p[1] * CP) * k)


def _build_scene(m):
    sc = Scene(); P = []
    # ---- stockpiles
    for p in m["stockpiles"]:
        col = "#a99a82" if p.get("fines") else "#8f7d5f"
        sc.cone(p["x"], p["z"], 0, p["r"], p["h"], col)
    # ---- ramp
    for s in m["structures"]:
        if s["type"] == "ramp":
            x0, z0, L, Wd, el = s["x0"], s["z0"], s["L"], s["W"], s["elev"]
            v = [(x0, 0, z0), (x0 + L, 0, z0), (x0 + L, 0, z0 + Wd), (x0, 0, z0 + Wd), (x0, 0.02, z0), (x0 + L, el, z0), (x0 + L, el, z0 + Wd), (x0, 0.02, z0 + Wd)]
            sc.hexa(v, "#b9a77f")
    # ---- platforms with legs & rails
    for s in m["structures"]:
        if s["type"] != "platform": continue
        x0, z0, L, Wd, el = s["x0"], s["z0"], s["L"], s["W"], s["elev"]
        sc.box(x0, el - 0.35, z0, L, 0.35, Wd, "#7f8a97")
        for i in range(s["cols_x"]):
            for j in range(s["cols_z"]):
                if i in (0, s["cols_x"] - 1) or j in (0, s["cols_z"] - 1):
                    cx_ = x0 + L * i / max(s["cols_x"] - 1, 1) - 0.15; cz_ = z0 + Wd * j / max(s["cols_z"] - 1, 1) - 0.15
                    sc.box(cx_, 0, cz_, 0.3, el - 0.35, 0.3, "#6b7684", edge=False)
        # handrail posts (front edges)
        for t in range(0, int(L / 1.5) + 1):
            xx = x0 + min(t * 1.5, L); sc.box(xx - .03, el, z0 + Wd - .05, .06, 1.0, .06, "#d9a400", edge=False)
        sc.box(x0, el + 1.0, z0 + Wd - .04, L, .05, .05, "#d9a400", edge=False)
    # ---- equipment
    for e in m["equipment"]:
        cx, cz, L, Wd, Hh, el, cat = e["cx"], e["z"], e["L"], e["W"], e["H"], e["elev"], e["category"]
        base = BODY.get(cat, "#8d98a6")
        if cat == "HOPPER":
            sc.frustum(cx, cz, el + 0.2, el + Hh * 0.55, L * 0.35, Wd * 0.45, L, Wd, base)
            sc.box(cx - L / 2, el + Hh * 0.55, cz - Wd / 2, L, Hh * 0.45, Wd, "#c99120")
        elif cat == "VGF":
            sc.box(cx - L / 2, el, cz - Wd / 2, L, Hh * 0.45, Wd, "#8a929c")
            sc.box(cx - L / 2, el + Hh * 0.45, cz - Wd / 2, L, Hh * 0.35, Wd, base)
            sc.box(cx - L / 2, el + Hh * 0.8, cz - Wd / 2 - .1, L, .08, Wd + .2, "#444c56", edge=False)
        elif cat == "JAW":
            sc.box(cx - L / 2, el, cz - Wd / 2, L, Hh * 0.5, Wd, "#8a929c")
            sc.frustum(cx, cz, el + Hh * 0.5, el + Hh, L * 0.7, Wd * 0.8, L * 0.95, Wd, base)
            sc.cyl(cx - L * 0.05, cz + Wd / 2 + .05, el + Hh * 0.35, el + Hh * 0.35 + .01, 0.01, 0.01, base) if False else None
        elif cat == "CONE":
            r = min(L, Wd) / 2
            sc.cyl(cx, cz, el, el + Hh * 0.55, r * 0.9, r * 0.9, "#8a929c")
            sc.cyl(cx, cz, el + Hh * 0.55, el + Hh * 0.85, r * 0.9, r * 0.6, base)
            sc.cyl(cx, cz, el + Hh * 0.85, el + Hh, r * 0.45, r * 0.4, "#3b4552")
        elif cat == "VSI":
            r = min(L, Wd) / 2
            sc.cyl(cx, cz, el, el + Hh * 0.7, r * 0.85, r * 0.85, base)
            sc.cyl(cx, cz, el + Hh * 0.7, el + Hh, r * 0.85, r * 0.5, "#5b4194")
        elif cat == "SCREEN":
            tilt = 0.16
            def pt(xx, yy, zz): return (xx, yy - tilt * (xx - cx), zz)
            v = [pt(cx - L / 2, el, cz - Wd / 2), pt(cx + L / 2, el, cz - Wd / 2), pt(cx + L / 2, el, cz + Wd / 2), pt(cx - L / 2, el, cz + Wd / 2)]
            top = [(p[0], p[1] + Hh * 0.55, p[2]) for p in v]
            sc.hexa(v + top, base)
            for dz_ in (-Wd / 2, Wd / 2): sc.box(cx - L / 2, el + 0.0, cz + dz_ - 0.1, 0.2, el * 0 + 0.001, 0.2, base, edge=False) if False else None
        elif cat == "BIN":
            sc.box(cx - L / 2, el + Hh * 0.45, cz - Wd / 2, L, Hh * 0.55, Wd, "#a2acb8")
            sc.frustum(cx, cz, el, el + Hh * 0.45, L * 0.25, Wd * 0.25, L, Wd, "#8d98a6")
        elif cat == "DIVERTER":
            sc.box(cx - L / 2, el + Hh * 0.4, cz - Wd / 2, L, Hh * 0.6, Wd, base)
            sc.frustum(cx, cz, el, el + Hh * 0.4, L * 0.3, Wd * 0.3, L, Wd, "#c9a213")
        else:  # FEEDER and others
            sc.box(cx - L / 2, el, cz - Wd / 2, L, Hh * 0.7, Wd, base)
        # supports for equipment standing on grade
        if not e.get("platform") and el > 0.6:
            for a in (-1, 1):
                for b in (-1, 1): sc.box(cx + a * L * .42 - .15, 0, cz + b * Wd * .42 - .15, .3, el, .3, "#6b7684", edge=False)
    # ---- belts (segmented so painter's sort is correct)
    for b in m["belts"]:
        a, c = b["start"], b["end"]; kind = b.get("kind", "process")
        width = max(0.6, b["width_mm"] / 1000 * 1.25)
        n = max(1, int(b["length_m"] / 3.0))
        col = "#e8730c" if kind == "draw-off" else "#3a4048"
        for i in range(n):
            t0, t1 = i / n, (i + 1) / n
            p0 = [a[j] + (c[j] - a[j]) * t0 for j in range(3)]; p1 = [a[j] + (c[j] - a[j]) * t1 for j in range(3)]
            sc.beam(p0, p1, width, 0.22, col, edge=False)
            sc.beam([p0[0], p0[1] + .22, p0[2] - width / 2 * .0], [p1[0], p1[1] + .22, p1[2]], width * .55, .04, "#161a1f", edge=False) if False else None
        # stringer rails
        sc.beam([a[0], a[1] - .12, a[2]], [c[0], c[1] - .12, c[2]], width * 1.1, .12, "#cfd6de", edge=False, depth_bias=-0.05)
        # trestles
        nt = max(2, b.get("trestles", 4))
        for i in range(nt + 1):
            t = i / nt; px = a[0] + (c[0] - a[0]) * t; py = a[1] + (c[1] - a[1]) * t; pz = a[2] + (c[2] - a[2]) * t
            if py > 0.9:
                for dz_ in (-width * .45, width * .45): sc.box(px - .06, 0, pz + dz_ - .06, .12, py - .12, .12, "#7f8a97", edge=False)
                sc.box(px - .05, py - .45, pz - width * .45, .1, .1, width * .9, "#7f8a97", edge=False)
    # ---- services
    for s in m["services"]:
        if "x0" not in s: continue
        col = dict(mcc="#d8dde3", transformer="#c0392b", tank="#2f7fb8").get(s["type"], "#8d98a6")
        if s["type"] == "tank": sc.cyl(s["x0"] + s["L"] / 2, s["z"], 0, s["H"], s["L"] / 2, s["L"] / 2, col)
        else: sc.box(s["x0"], 0, s["z"] - s["W"] / 2, s["L"], s["H"], s["W"], col)
    return sc


def _ground(cv, m, k, ox, oy, pad=4):
    e = m["extents"]; x0, x1, z0, z1 = e["x_min"] - pad, e["x_max"] + pad, e["z_min"] - pad, e["z_max"] + pad
    pts = [proj((x, 0, z), k, ox, oy) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
    cv.poly(pts, "GRID", "#e9e4d8", 0.3)
    g = math.ceil(x0 / 10) * 10
    while g <= x1:
        a, b = proj((g, 0, z0), k, ox, oy), proj((g, 0, z1), k, ox, oy); cv.line(a[0], a[1], b[0], b[1], "GRID", 0.08); g += 10
    g = math.ceil(z0 / 10) * 10
    while g <= z1:
        a, b = proj((x0, 0, g), k, ox, oy), proj((x1, 0, g), k, ox, oy); cv.line(a[0], a[1], b[0], b[1], "GRID", 0.08); g += 10


def _iso_bounds(m, pad=4):
    e = m["extents"]; pts = []
    for x in (e["x_min"] - pad, e["x_max"] + pad):
        for z in (e["z_min"] - pad, e["z_max"] + pad):
            for y in (0, e["max_height_m"] + 2): pts.append((x * RX + z * RZ, (x * DX + z * DZ) * SP - y * CP))
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return min(xs), max(xs), min(ys), max(ys)


def _draw_iso(cv, m, rx, ry, rw, rh):
    bx0, bx1, by0, by1 = _iso_bounds(m)
    k = min(rw / (bx1 - bx0), rh / (by1 - by0))
    ox = rx + (rw - (bx1 - bx0) * k) / 2 - bx0 * k; oy = ry + (rh - (by1 - by0) * k) / 2 - by0 * k
    cv.clip_begin(rx, ry, rw, rh)
    _ground(cv, m, k, ox, oy)
    sc = _build_scene(m)
    # soft contact shadows (flat, drawn first)
    for e in m["equipment"]:
        h = e["elev"] + e["H"]; dx, dz = h * 0.45, -h * 0.3
        x0, x1, z0, z1 = e["cx"] - e["L"] / 2, e["cx"] + e["L"] / 2, e["z"] - e["W"] / 2, e["z"] + e["W"] / 2
        pts = [(x0, z0), (x1, z0), (x1 + dx, z0 + dz), (x1 + dx, z1 + dz), (x0 + dx, z1 + dz), (x0, z1)]
        pp = [proj((x, 0, z), k, ox, oy) for x, z in pts]; cv.poly(pp, "GRID", "#d6d0c0", 0.0)
    for _, faces, edge in sorted(sc.solids, key=lambda t: t[0]):
        for f, colr in faces:
            cv.poly([proj(p, k, ox, oy) for p in f], "EDGE" if edge else "GRID", colr, 0.12 if edge else 0.03)
    # tag callouts
    placed = []
    for e in sorted(m["equipment"], key=lambda t: t["cx"]):
        if e["category"] == "DIVERTER": continue
        top = (e["cx"], e["elev"] + e["H"], e["z"]); px, py = proj(top, k, ox, oy)
        ty = py - 10 - (len(placed) % 3) * 6
        placed.append(1)
        cv.line(px, py, px, ty + 1.2, "EDGE", 0.15)
        w = len(e["tag"]) * 1.9 + 3
        cv.rect(px - w / 2, ty - 3.4, w, 4.6, "EDGE", "#ffffff", 0.2)
        cv.text(px, ty, e["tag"], 2.5, "TEXT", "middle", bold=True)
    for p in m["stockpiles"]:
        px, py = proj((p["x"], p["h"] * 0.4, p["z"]), k, ox, oy)
        cv.text(px, py + 1, p["id"], 2.4, "TEXT", "middle", bold=True)
    cv.clip_end()
    cv.rect(rx, ry, rw, rh, "FRAME", None, 0.5)
    return k


# ----------------------------------------------------------------- page
def build_master(m):
    cv = S.Canvas("Master general arrangement", w=W, h=H)
    p, sm = m["params"], m["summary"]; e = m["extents"]
    cv.rect(8, 8, W - 16, H - 16, "FRAME", lw=1.0)
    # --- header strip
    cv.image_logo(14, 13, 70)
    cv.text(96, 22, f"{p['tph']} TPH {p['stages']}-STAGE CRUSHING & SCREENING PLANT — MASTER GENERAL ARRANGEMENT", 8.5, "TEXT", bold=True)
    cv.text(96, 30, f"Material: {p['material']}   |   Client: {p.get('client_name') or '—'}   |   Ref: {p.get('ref_no') or '—'}   |   {date.today():%d-%b-%Y}   |   PRELIMINARY — FOR APPROVAL", 3.6, "STRUCT")
    cv.line(8, 36, W - 8, 36, "FRAME", 0.6)
    left_w = 790.0; top = 40.0
    bottom = H - 8 - 34
    # tables sized first (right column) so that rows never truncate
    rx = left_w + 24; rw = W - 8 - rx - 6
    so = m.get("stage_outputs", [])
    nrows = len(m["equipment"]) + len(m["belts"]) + len(so) + 11
    col_h = 740.0
    rh = max(4.2, min(8.0, (col_h - 3 * 16 - 11 * 6.5 - 20) / max(nrows, 1)))
    # --- isometric
    iso_h = 330.0
    cv.text(14, top + 5, "3D ISOMETRIC VIEW", 4.0, "TEXT", bold=True)
    _draw_iso(cv, m, 12, top + 8, left_w, iso_h)
    # --- plan + elevation side by side, same scale
    py0 = top + 8 + iso_h + 12
    avail = bottom - py0 - 16
    kp = min((left_w - 10) / (e["length_m"] + 6), avail / (e["width_m"] + e["max_height_m"] + 22))
    cv.text(14, py0 + 4, "PLAN VIEW", 4.0, "TEXT", bold=True)
    vp = S.View(kp, e["x_min"] - 2, 18, 0, "plan"); vp.oy = py0 + 10 - e["z_min"] * kp
    S._draw_plan(cv, m, vp, e["x_min"] - 2, e["x_max"] + 2, py0 + 10)
    el_top = py0 + 10 + e["width_m"] * kp + 16
    cv.text(14, el_top, f"ELEVATION (side, +Z towards viewer)     Plan / elevation scale 1 : {round(1000 / kp)}", 4.0, "TEXT", bold=True)
    ve = S.View(kp, e["x_min"] - 2, 18, el_top + 4 + (e["max_height_m"] + 1) * kp, "elev")
    S._draw_elev(cv, m, ve, e["x_min"] - 2, e["x_max"] + 2, ve.oy)
    # --- right column
    y = top
    cv.text(rx, y + 5, "KEY FIGURES", 4.0, "TEXT", bold=True); y += 8
    kv = [("Capacity", f"{p['tph']} TPH"), ("Stages", p["stages"]), ("Plant footprint", f"{e['length_m']:.0f} × {e['width_m']:.0f} m"),
          ("Max. height", f"{e['max_height_m']:.1f} m"), ("Machines / belts", f"{sm['equipment_count']} / {sm['belt_count']}"),
          ("Total belt length", f"{sm['total_belt_length_m']} m"), ("Connected load", f"{sm['connected_kw']:.0f} kW"), ("MCC / transformer", f"{sm['mcc_kva']} kVA"),
          ("Machine weight", f"{sm['equipment_weight_t']} t"), ("Structural steel", f"{sm['structural_steel_mt']} MT"), ("Stockpile capacity", f"{sm['pile_total_cap_t']} t")]
    for i, (a_, b_) in enumerate(kv):
        yy = y + i * 6.5; cv.text(rx + 1, yy + 4.3, a_, 3.4, "STRUCT"); cv.text(rx + rw - 1, yy + 4.3, str(b_), 3.6, "TEXT", "end", bold=True); cv.line(rx, yy + 5.8, rx + rw, yy + 5.8, "GRID", 0.1)
    y += len(kv) * 6.5 + 6
    def table(title, cols, hdr, rows, size=3.3):
        nonlocal y
        cv.text(rx, y + 4, title, 3.8, "TEXT", bold=True); y += 6
        n, yend = S._table(cv, rx, y, cols, hdr, rows, row_h=rh, size=size, max_y=bottom - 2)
        y = yend + 5
    f = rw / 100.0
    erows = [[e_["tag"], S._fit(e_["label"], 40 * f - 2, 3.0), f"{e_['motor_qty']}×{e_['motor_kw']}", f"{e_['L']:.1f}×{e_['W']:.1f}×{e_['H']:.1f}", f"{e_['elev']:.1f}"] for e_ in m["equipment"]]
    table("EQUIPMENT", [(14 * f, "start"), (40 * f, "start"), (14 * f, "end"), (24 * f, "end"), (8 * f, "end")], ["Tag", "Description", "kW", "L×W×H m", "Elev"], erows)
    brow = [[b["id"], S._fit(b["purpose"], 46 * f - 2, 3.0), b["length_m"], b["incline_deg"], b["width_mm"], b["drive_kw"]] for b in m["belts"]]
    table("BELT CONVEYORS", [(12 * f, "start"), (46 * f, "start"), (10 * f, "end"), (10 * f, "end"), (11 * f, "end"), (11 * f, "end")], ["No.", "Duty", "L m", "°", "Width", "kW"], brow)
    if so:
        srow = [[("S%d" % r["stage"]) if 0 < (r["stage"] or 0) < 9 else "F", S._fit(r["name"], 36 * f - 2, 3.0), S._fit(r["size"], 28 * f - 2, 3.0), r["flow_tph"], r["pile"]] for r in so]
        table("STAGE-WISE OUTPUTS", [(8 * f, "start"), (36 * f, "start"), (30 * f, "start"), (12 * f, "end"), (14 * f, "start")], ["St", "Product", "Size", "t/h", "Pile"], srow)
    # --- legend (below elevation, left)
    lx = 14; ly = H - 8 - 34 - 6
    items = [("Machine", "#2f67b8"), ("Hopper", "#e0a82e"), ("VGF", "#e0782a"), ("VSI", "#7a56b5"), ("Screen", "#2f9a62"), ("Belt", "#3a4048"), ("Draw-off belt", "#e8730c"), ("Stockpile", "#8f7d5f"), ("Steel", "#7f8a97")]
    for i, (lab, c_) in enumerate(items):
        xx = lx + i * 56; cv.rect(xx, ly - 3, 7, 4, "EDGE", c_, 0.2); cv.text(xx + 9, ly, lab, 3.0, "TEXT")
    # --- title block (bottom)
    y0 = H - 8 - 30
    cv.rect(8, y0, W - 16, 30, "FRAME", lw=0.8)
    for xx in (330, 760, 920, 1060): cv.line(xx, y0, xx, H - 8, "FRAME", 0.4)
    cv.image_logo(14, y0 + 4, 84); 
    cv.text(336, y0 + 8, "PROJECT", 2.6, "STRUCT"); cv.text(336, y0 + 17, f"{p['tph']} TPH {p['stages']}-Stage Plant — {p['material']}", 5.0, "TEXT", bold=True)
    cv.text(336, y0 + 25, f"Client: {p.get('client_name') or '—'}", 3.4, "TEXT")
    cv.text(766, y0 + 8, "DRAWING", 2.6, "STRUCT"); cv.text(766, y0 + 17, "Master General Arrangement", 4.0, "TEXT", bold=True); cv.text(766, y0 + 25, "All dimensions in metres", 3.0, "STRUCT")
    cv.text(926, y0 + 8, "STATUS", 2.6, "STRUCT"); cv.text(926, y0 + 17, "PRELIMINARY", 4.0, "DIM", bold=True); cv.text(926, y0 + 25, "Indicative — confirm with PROMAN", 2.6, "STRUCT")
    cv.text(1066, y0 + 8, "SHEET", 2.6, "STRUCT"); cv.text(1066, y0 + 20, "1 / 1", 6.0, "TEXT", bold=True)
    return cv
