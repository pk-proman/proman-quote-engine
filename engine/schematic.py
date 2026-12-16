"""
PROMAN Schematic Design Package
===============================
Turns a plant model (engine/plant_model.py) into a drawing set:

  * sheets(model)          -> list of sheet dicts (drawn through a backend-agnostic Canvas)
  * to_svg(sheet)          -> SVG string          (on-screen /schematic page)
  * build_pdf(model, path) -> multi-sheet A3 PDF  (reportlab)
  * build_dxf(model, path) -> AutoCAD DXF         (ezdxf, plan + elevation, mm)
  * build_xlsx(model, path)-> equipment / belt / structure / motor datasheets (openpyxl)

Paper units are millimetres, origin top-left, y down.  A3 landscape = 420 x 297.
"""
from __future__ import annotations

import math
from datetime import date
from html import escape
from pathlib import Path

PAGE_W, PAGE_H = 420.0, 297.0
LOGO = Path(__file__).parent.parent / "static" / "proman-logo.png"

COL = dict(EQUIP="#1f4e9c", BELT="#22262b", STRUCT="#6b7684", PILE="#8a6f45", SERV="#2c7a56",
           DIM="#c0281e", TEXT="#10151c", FRAME="#10151c", GRID="#c9d2dc", FILL_EQ="#dbe7f7",
           FILL_PILE="#e8dcc6", FILL_SV="#d8eadf", HATCH="#9aa4b0", EDGE="#2b3440", WHITE="#ffffff", ORANGE="#e8730c")
CAT_FILL = dict(HOPPER="#fbe7a6", VGF="#f6c9a0", JAW="#bcd3f2", CONE="#bcd3f2", VSI="#d9c9f0",
                SCREEN="#bfe5cf", BIN="#d5dae0", FEEDER="#bcd3f2")


# =============================================================== canvas
class Canvas:
    """Records primitives; backends replay them."""
    def __init__(self, title, kind="drawing", w=None, h=None):
        self.title, self.kind, self.ops = title, kind, []
        self.w, self.h = (w or PAGE_W), (h or PAGE_H)

    def line(self, x1, y1, x2, y2, layer="BELT", w=0.25, dash=None): self.ops.append(("line", x1, y1, x2, y2, layer, w, dash))
    def rect(self, x, y, w, h, layer="EQUIP", fill=None, lw=0.25, dash=None): self.ops.append(("rect", x, y, w, h, layer, fill, lw, dash))
    def poly(self, pts, layer="EQUIP", fill=None, lw=0.25, closed=True): self.ops.append(("poly", list(pts), layer, fill, lw, closed))
    def circle(self, cx, cy, r, layer="EQUIP", fill=None, lw=0.25): self.ops.append(("circle", cx, cy, r, layer, fill, lw))
    def text(self, x, y, s, size=2.5, layer="TEXT", anchor="start", rot=0, bold=False): self.ops.append(("text", x, y, str(s), size, layer, anchor, rot, bold))
    def clip_begin(self, x, y, w, h): self.ops.append(("clip", x, y, w, h))
    def clip_end(self): self.ops.append(("endclip",))
    def image_logo(self, x, y, w): self.ops.append(("logo", x, y, w))


# =============================================================== view transform
class View:
    """Maps model metres -> paper mm.  mode 'plan' uses (x,z); 'elev' uses (x,y)."""
    def __init__(self, scale, x_left_m, ox, oy, mode):
        self.k, self.xl, self.ox, self.oy, self.mode = scale, x_left_m, ox, oy, mode

    def X(self, x): return self.ox + (x - self.xl) * self.k
    def Y(self, v):                                  # plan: v=z (down = +z) ; elev: v=y (up = +y)
        return self.oy + v * self.k if self.mode == "plan" else self.oy - v * self.k


def _title_block(cv, m, sheet_no, total, title, scale_txt):
    p = m["params"]
    cv.rect(8, 8, cv.w - 16, cv.h - 16, "FRAME", lw=0.7)
    y0 = cv.h - 8 - 30
    cv.rect(8, y0, cv.w - 16, 30, "FRAME", lw=0.5)
    cv.line(100, y0, 100, cv.h - 8, "FRAME", 0.35); cv.line(250, y0, 250, cv.h - 8, "FRAME", 0.35)
    cv.line(320, y0, 320, cv.h - 8, "FRAME", 0.35); cv.line(370, y0, 370, cv.h - 8, "FRAME", 0.35)
    cv.image_logo(12, y0 + 3, 62)
    cv.text(12, y0 + 24, "Crushing Solutions by Professionals", 2.2, "TEXT")
    cv.text(104, y0 + 7, "PROJECT", 1.8, "STRUCT"); cv.text(104, y0 + 14, f"{p['tph']} TPH {p['stages']}-Stage Crushing & Screening Plant", 3.4, "TEXT", bold=True)
    cv.text(104, y0 + 21, f"Material: {p['material']}   |   Client: {p.get('client_name') or '—'}", 2.5, "TEXT")
    cv.text(104, y0 + 26.5, f"Ref: {p.get('ref_no') or '—'}", 2.2, "STRUCT")
    cv.text(254, y0 + 7, "DRAWING", 1.8, "STRUCT"); cv.text(254, y0 + 15, _fit(title, 62, 2.7), 2.7, "TEXT", bold=True)
    cv.text(254, y0 + 23, "PRELIMINARY — FOR APPROVAL", 2.2, "DIM", bold=True)
    cv.text(324, y0 + 7, "SCALE", 1.8, "STRUCT"); cv.text(324, y0 + 15, scale_txt, 3.0, "TEXT", bold=True)
    cv.text(324, y0 + 23, date.today().strftime("%d-%b-%Y"), 2.2, "TEXT")
    cv.text(374, y0 + 7, "SHEET", 1.8, "STRUCT"); cv.text(374, y0 + 17, f"{sheet_no} / {total}", 4.0, "TEXT", bold=True)
    cv.text(374, y0 + 25, "All dimensions in metres", 1.8, "STRUCT")


def _fit(txt, width_mm, size):
    n = max(1, int(width_mm / (size * 0.52)))
    return txt if len(txt) <= n else txt[:max(1, n - 1)] + "…"


# =============================================================== GA drawings
def _pick_scale(m, avail_h):
    """Return (parts, denominator): fewest sheets, then the largest readable scale."""
    e = m["extents"]
    for parts in (1, 2, 3, 4):
        seg = e["length_m"] / parts + 8
        for den in (200, 250, 300, 350, 400, 450, 500, 600, 750, 1000, 1250):
            k = 1000.0 / den
            if den > 500 and parts < 3 and e["length_m"] / parts > 0:      # prefer splitting over tiny scales
                continue
            if seg * k <= PAGE_W - 40 and e["width_m"] * k + (e["max_height_m"] + 2) * k + 34 <= avail_h:
                return parts, den
    return 4, 1250


def _draw_plan(cv, m, v, x0m, x1m, top):
    e = m["extents"]
    cv.clip_begin(v.ox - 2, top - 8, (x1m - x0m) * v.k + 4, (e["z_max"] - e["z_min"]) * v.k + 18)
    # grid every 10 m
    gx = math.ceil(x0m / 10) * 10
    while gx <= x1m:
        cv.line(v.X(gx), v.Y(e["z_min"] - v.oy / v.k * 0) , v.X(gx), v.Y(e["z_max"]), "GRID", 0.08)
        cv.text(v.X(gx), v.Y(e["z_max"]) + 3, f"{gx:g}", 1.7, "STRUCT", "middle")
        gx += 10
    for s in m["structures"]:
        if s["type"] == "platform":
            cv.rect(v.X(s["x0"]), v.Y(s["z0"]), s["L"] * v.k, s["W"] * v.k, "STRUCT", None, 0.18, "2,1")
            for i in range(s["cols_x"]):
                for j in range(s["cols_z"]):
                    if (i in (0, s["cols_x"] - 1)) or (j in (0, s["cols_z"] - 1)):
                        cv.rect(v.X(s["x0"] + s["L"] * i / (s["cols_x"] - 1)) - .4, v.Y(s["z0"] + s["W"] * j / (s["cols_z"] - 1)) - .4, .8, .8, "STRUCT", "#6b7684", 0.1)
        elif s["type"] == "ramp":
            cv.rect(v.X(s["x0"]), v.Y(s["z0"]), s["L"] * v.k, s["W"] * v.k, "STRUCT", "#efe6d2", 0.2)
            cv.text(v.X(s["x0"] + s["L"] / 2), v.Y(s["z0"] + s["W"] / 2) + .8, "EARTH RAMP", 1.8, "STRUCT", "middle")
    for p in m["stockpiles"]:
        cv.circle(v.X(p["x"]), v.Y(p["z"]), p["r"] * v.k, "PILE", COL["FILL_PILE"], 0.25)
        cv.circle(v.X(p["x"]), v.Y(p["z"]), p["r"] * v.k * .5, "PILE", None, 0.1)
        cv.text(v.X(p["x"]), v.Y(p["z"]) - 0.6, p["id"], 2.1, "TEXT", "middle", bold=True)
        cv.text(v.X(p["x"]), v.Y(p["z"]) + 2.2, _fit(p["label"], p["r"] * v.k * 2, 1.7), 1.7, "TEXT", "middle")
    for s in m["services"]:
        if "x0" in s:
            cv.rect(v.X(s["x0"]), v.Y(s["z"] - s["W"] / 2), s["L"] * v.k, s["W"] * v.k, "SERV", COL["FILL_SV"], 0.2)
            cv.text(v.X(s["x0"] + s["L"] / 2), v.Y(s["z"] - s["W"] / 2) - 1.2, s["id"], 2.0, "SERV", "middle", bold=True)
    for b in m["belts"]:
        x1, z1, x2, z2 = v.X(b["start"][0]), v.Y(b["start"][2]), v.X(b["end"][0]), v.Y(b["end"][2])
        hw = max(.35, b["width_mm"] / 1000 * v.k / 2)
        ang = math.atan2(z2 - z1, x2 - x1); nx, nz = -math.sin(ang) * hw, math.cos(ang) * hw
        dash = "3,1.2" if b["kind"] == "recycle" else None
        cv.line(x1 + nx, z1 + nz, x2 + nx, z2 + nz, "BELT", 0.2, dash); cv.line(x1 - nx, z1 - nz, x2 - nx, z2 - nz, "BELT", 0.2, dash)
        cv.line(x1 - nx, z1 - nz, x1 + nx, z1 + nz, "BELT", 0.2); cv.line(x2 - nx, z2 - nz, x2 + nx, z2 + nz, "BELT", 0.2)
        ah = 2.0; ax, az = x2 - math.cos(ang) * ah * 1.3, z2 - math.sin(ang) * ah * 1.3
        cv.poly([(x2, z2), (ax - math.sin(ang) * ah * .45, az + math.cos(ang) * ah * .45), (ax + math.sin(ang) * ah * .45, az - math.cos(ang) * ah * .45)], "BELT", "#22262b", 0.1)
        mx, mz = x1 + (x2 - x1) * .42, z1 + (z2 - z1) * .42
        cv.text(mx, mz + hw + 2.6, b["id"], 1.9, "BELT", "middle", bold=True)
    line_top = v.Y(min([q["z"] - q["W"] / 2 for q in m["equipment"] if abs(q["z"]) < 1] or [0]))
    order = {id(q): n for n, q in enumerate(sorted(m["equipment"], key=lambda q: q["cx"]))}
    for i, q in enumerate(m["equipment"]):
        fill = CAT_FILL.get(q["category"], COL["FILL_EQ"])
        if q["category"] in ("CONE", "VSI"):
            cv.circle(v.X(q["cx"]), v.Y(q["z"]), q["L"] * v.k / 2, "EQUIP", fill, 0.35)
            cv.circle(v.X(q["cx"]), v.Y(q["z"]), q["L"] * v.k / 4, "EQUIP", None, 0.15)
        else:
            cv.rect(v.X(q["x0"]), v.Y(q["z"] - q["W"] / 2), q["L"] * v.k, q["W"] * v.k, "EQUIP", fill, 0.35)
            if q["category"] in ("SCREEN", "VGF"):
                for k in range(1, 4): cv.line(v.X(q["x0"]), v.Y(q["z"] - q["W"] / 2) + q["W"] * v.k * k / 4, v.X(q["x0"] + q["L"]), v.Y(q["z"] - q["W"] / 2) + q["W"] * v.k * k / 4, "EQUIP", 0.08)
        base = line_top if abs(q["z"]) < 1 else v.Y(q["z"] - q["W"] / 2)
        ty = base - (2.2 + (order[id(q)] % 4) * 3.0)
        cv.line(v.X(q["cx"]), ty + .6, v.X(q["cx"]), v.Y(q["z"] - q["W"] / 2), "DIM", 0.1)
        cv.text(v.X(q["cx"]), ty, q["tag"], 2.3, "EQUIP", "middle", bold=True)
    # chain dimensions along main line
    main = [q for q in m["equipment"] if q["category"] in ("HOPPER", "JAW", "CONE", "VSI", "SCREEN") and abs(q["z"]) < 0.01 or q["id"] == "screen_final_1"]
    main.sort(key=lambda q: q["cx"]); dy = v.Y(e["z_max"]) + 8
    for a, b2 in zip(main, main[1:]):
        xa, xb = v.X(a["cx"]), v.X(b2["cx"])
        cv.line(xa, dy - 1.5, xa, dy + 1.5, "DIM", 0.12); cv.line(xb, dy - 1.5, xb, dy + 1.5, "DIM", 0.12); cv.line(xa, dy, xb, dy, "DIM", 0.12)
        cv.text((xa + xb) / 2, dy - .8, f"{b2['cx'] - a['cx']:.1f}", 1.9, "DIM", "middle")
    cv.clip_end()


def _draw_elev(cv, m, v, x0m, x1m, base_y):
    e = m["extents"]
    cv.clip_begin(v.ox - 2, base_y - (e["max_height_m"] + 3) * v.k, (x1m - x0m) * v.k + 4, (e["max_height_m"] + 3) * v.k + 10)
    cv.line(v.X(x0m), v.Y(0), v.X(x1m), v.Y(0), "BELT", 0.5)
    for gx in range(int(x0m // 4) * 4, int(x1m) + 4, 4): cv.line(v.X(gx), v.Y(0), v.X(gx) - 1.2, v.Y(0) + 1.2, "STRUCT", 0.1)
    for s in m["structures"]:
        if s["type"] == "ramp":
            cv.poly([(v.X(s["x0"]), v.Y(0)), (v.X(s["x0"] + s["L"]), v.Y(0)), (v.X(s["x0"] + s["L"]), v.Y(s["elev"]))], "STRUCT", "#efe6d2", 0.2)
        elif s["type"] == "platform":
            cv.line(v.X(s["x0"]), v.Y(s["elev"]), v.X(s["x0"] + s["L"]), v.Y(s["elev"]), "STRUCT", 0.5)
            for i in range(s["cols_x"]):
                xx = v.X(s["x0"] + s["L"] * i / (s["cols_x"] - 1)); cv.line(xx, v.Y(0), xx, v.Y(s["elev"]), "STRUCT", 0.22)
            if s["elev"] > 2.5:
                for i in range(s["cols_x"] - 1):
                    xa = v.X(s["x0"] + s["L"] * i / (s["cols_x"] - 1)); xb = v.X(s["x0"] + s["L"] * (i + 1) / (s["cols_x"] - 1))
                    cv.line(xa, v.Y(0), xb, v.Y(s["elev"]), "STRUCT", 0.08); cv.line(xb, v.Y(0), xa, v.Y(s["elev"]), "STRUCT", 0.08)
    for p in m["stockpiles"]:
        cv.poly([(v.X(p["x"] - p["r"]), v.Y(0)), (v.X(p["x"]), v.Y(p["h"])), (v.X(p["x"] + p["r"]), v.Y(0))], "PILE", COL["FILL_PILE"], 0.25)
        cv.text(v.X(p["x"]), v.Y(p["h"]) - 1.2, p["id"], 1.9, "TEXT", "middle")
    for s in m["services"]:
        if "x0" in s: cv.rect(v.X(s["x0"]), v.Y(s["H"] + .4), s["L"] * v.k, s["H"] * v.k, "SERV", COL["FILL_SV"], 0.2)
    for b in m["belts"]:
        x1, y1, x2, y2 = v.X(b["start"][0]), v.Y(b["start"][1]), v.X(b["end"][0]), v.Y(b["end"][1])
        dash = "3,1.2" if b["kind"] == "recycle" else None
        cv.line(x1, y1, x2, y2, "BELT", 0.35, dash)
        for t in (0.0, 0.5, 1.0):
            if b["kind"] != "recycle" or True:
                pass
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        if abs(x2 - x1) > 6 and b["kind"] != "product": cv.text(mx, my - 1.3, f"{b['id']}  {b['incline_deg']}°", 1.6, "BELT", "middle")
    for n_, q in enumerate(sorted(m["equipment"], key=lambda q: q["cx"])):
        fill = CAT_FILL.get(q["category"], COL["FILL_EQ"]); x, y, w, h = v.X(q["x0"]), v.Y(q["elev"] + q["H"]), q["L"] * v.k, q["H"] * v.k
        if q["category"] == "HOPPER":
            cv.poly([(x, y), (x + w, y), (x + w * .72, y + h), (x + w * .28, y + h)], "EQUIP", fill, 0.3)
        elif q["category"] == "SCREEN":
            ang = math.radians(20); cx0, cy0 = x + w / 2, y + h / 2; dx, dy = math.cos(ang) * w / 2, math.sin(ang) * w / 2
            hh = h * .45; cv.poly([(cx0 - dx, cy0 + dy - hh), (cx0 + dx, cy0 - dy - hh), (cx0 + dx, cy0 - dy + hh), (cx0 - dx, cy0 + dy + hh)], "EQUIP", fill, 0.3)
        elif q["category"] in ("CONE", "VSI", "BIN"):
            cv.poly([(x + w * .1, y), (x + w * .9, y), (x + w * .75, y + h * .55), (x + w * .8, y + h), (x + w * .2, y + h), (x + w * .25, y + h * .55)], "EQUIP", fill, 0.3)
        else:
            cv.rect(x, y, w, h, "EQUIP", fill, 0.3)
        cv.text(x + w / 2, y - 1.2 - (n_ % 3) * 2.3, q["tag"], 2.0, "EQUIP", "middle", bold=True)
        if q["elev"] > .3:
            cv.line(x - 1.5, v.Y(q["elev"]), x + w + 1.5, v.Y(q["elev"]), "DIM", 0.08, "1,1")
            cv.text(x - 1.8, v.Y(q["elev"]) + .6, f"+{q['elev']:.2f}", 1.5, "DIM", "end")
    cv.clip_end()


def _ga_sheets(m):
    e = m["extents"]; avail_h = PAGE_H - 16 - 30 - 28
    parts, den = _pick_scale(m, avail_h); k = 1000.0 / den
    sheets = []
    for i in range(parts):
        x0m = e["x_min"] + i * (e["length_m"] / parts) - (3 if i else 0)
        x1m = e["x_min"] + (i + 1) * (e["length_m"] / parts) + (3 if i < parts - 1 else 0)
        cv = Canvas("GA plan & elevation" + (f" — part {i + 1}/{parts}" if parts > 1 else ""))
        top = 26
        vp = View(k, x0m, 20, top, "plan")
        cv.text(20, 17, "PLAN VIEW" + (f"  —  X {x0m:.0f} → {x1m:.0f} m" if parts > 1 else ""), 3.2, "TEXT", bold=True)
        # shift plan so z_min starts at 'top'
        vp.oy = top - e["z_min"] * k
        _draw_plan(cv, m, vp, x0m, x1m, top)
        plan_bottom = top + e["width_m"] * k + 14
        ve = View(k, x0m, 20, plan_bottom + (e["max_height_m"] + 1) * k + 8, "elev")
        cv.text(20, plan_bottom + 2, "ELEVATION (side view, +Z towards viewer)", 3.2, "TEXT", bold=True)
        _draw_elev(cv, m, ve, x0m, x1m, ve.oy)
        if parts > 1:
            for edge, lab in ((x0m + 3 if i else None, "MATCH LINE"), (x1m - 3 if i < parts - 1 else None, "MATCH LINE")):
                if edge is not None:
                    cv.line(vp.X(edge), top - 6, vp.X(edge), ve.oy + 6, "DIM", 0.2, "6,2,1,2"); cv.text(vp.X(edge), top - 7, lab, 1.8, "DIM", "middle")
        # north arrow + legend
        cv.text(PAGE_W - 48, 20, "Legend", 2.4, "TEXT", bold=True)
        for j, (lab, ly, fill) in enumerate([("Machine", "EQUIP", "#bcd3f2"), ("Belt (dashed = recycle)", "BELT", None), ("Platform / steel", "STRUCT", None), ("Stockpile", "PILE", COL["FILL_PILE"])]):
            yy = 24 + j * 4.2
            cv.rect(PAGE_W - 48, yy - 2, 5, 2.8, ly, fill, 0.25); cv.text(PAGE_W - 41, yy, lab, 1.9, "TEXT")
        sheets.append(dict(cv=cv, scale=f"1 : {den}"))
    return sheets


# =============================================================== table sheets
def _table(cv, x, y, cols, header, rows, row_h=7.0, size=2.8, max_y=PAGE_H - 8 - 30 - 6):
    """Draw table; returns (next_row_index, y_end).  cols = [(width_mm, align)]"""
    W = sum(c[0] for c in cols)
    cv.rect(x, y, W, row_h + 1, "FRAME", "#e6edf6", 0.3)
    cx = x
    for (w, al), h in zip(cols, header):
        cv.text(cx + (w - 1.2 if al == "end" else 1.2), y + row_h - 1.3, _fit(h, w - 2, size), size, "TEXT", al, bold=True); cx += w
    yy = y + row_h + 1; n = 0
    for r in rows:
        if yy + row_h > max_y: break
        cx = x
        for (w, al), val in zip(cols, r):
            cv.text(cx + (w - 1.2 if al == "end" else 1.2), yy + row_h - 1.3, _fit(str(val), w - 2, size), size, "TEXT", al); cx += w
        cv.line(x, yy + row_h, x + W, yy + row_h, "GRID", 0.1); yy += row_h; n += 1
    cv.rect(x, y, W, yy - y, "FRAME", None, 0.35)
    cx = x
    for w, _ in cols[:-1]:
        cx += w; cv.line(cx, y, cx, yy, "GRID", 0.1)
    return n, yy


def _paged_tables(m, title, cols, header, rows, extra=None, scale="—"):
    out, i, page = [], 0, 0
    while i < len(rows) or page == 0:
        cv = Canvas(title + (f" (cont. {page + 1})" if page else ""), kind="table")
        cv.text(15, 19, title.upper(), 4.0, "TEXT", bold=True)
        n, yend = _table(cv, 15, 25, cols, header, rows[i:])
        i += n; page += 1
        if i >= len(rows) and extra: extra(cv, yend)
        out.append(dict(cv=cv, scale=scale))
        if n == 0: break
    return out


def _equip_rows(m):
    rows = []
    for e in m["equipment"]:
        rows.append([e["tag"], e["label"], e["model"], f"{e['L']:.1f}×{e['W']:.1f}×{e['H']:.1f}", f"{e['elev']:.1f}", f"{e['weight_t']}", f"{e['motor_qty']}×{e['motor_kw']}", e["starter"], _fit(e["specs"], 150, 2.8)])
    for s in m["services"]:
        if "x0" in s: rows.append([s["id"], s["label"], s["type"].upper(), f"{s['L']:.1f}×{s['W']:.1f}×{s['H']:.1f}", "0.0", f"{s['weight_t']}", "—", "—", ""])
    return rows


def _belt_rows(m):
    return [[b["id"], _fit(b["purpose"], 90, 2.8), f"{b['frm']}→{b['to']}", b["length_m"], b["lift_m"], b["incline_deg"], b["width_mm"], b["speed_mps"], b["capacity_tph"], b["drive_kw"], b["carry_idlers"], b["return_idlers"], b["belt_len_m"]] for b in m["belts"]]


def _stage_rows(m):
    return [[f"S{r['stage']}" if 0 < (r['stage'] or 0) < 9 else "F", _fit(r["name"], 60, 2.8), _fit(r["source"], 48, 2.8), r["size"], _fit(r["use"], 70, 2.8), r["flow_tph"], r["share_pct"], r["belt"], r["pile"]] for r in m.get("stage_outputs", [])]


def _struct_rows(m):
    rows = []
    for s in m["structures"]:
        if s["type"] == "platform":
            area = s["L"] * s["W"]; steel = area * 95 + (s["cols_x"] * s["cols_z"] - (s["cols_x"] - 2) * (s["cols_z"] - 2)) * s["elev"] * 38
            rows.append([s["label"], "Platform", f"{s['L']:.1f}×{s['W']:.1f}", f"+{s['elev']:.2f}", s["cols_x"] * s["cols_z"] - (s["cols_x"] - 2) * (s["cols_z"] - 2), f"{steel:.0f}"])
        elif s["type"] == "ramp":
            rows.append([s["label"], "Earth ramp", f"{s['L']:.1f}×{s['W']:.1f}", f"+{s['elev']:.2f}", "—", "—"])
    for b in m["belts"]:
        rows.append([f"{b['id']} gantry", "Belt trestles", f"{b['horiz_m']:.1f} m run", "—", b["trestles"] * 2, f"{b['trestles'] * 2 * max(3, abs(b['lift_m']) / 2 + 2) * 20 + b['length_m'] * 38:.0f}"])
    return rows


def _motor_rows(m):
    rows = []
    for e in m["equipment"]:
        rows.append([e["tag"], e["label"], f"{e['motor_qty']}", e["motor_kw"], e["motor_hp"], e["motor_type"], e["starter"], f"{e['motor_qty'] * e['motor_kw']:.1f}"])
    for b in m["belts"]:
        rows.append([b["id"], _fit(b["purpose"], 105, 2.8), "1", b["drive_kw"], round(b["drive_kw"] * 1.341), "SCIM IP55 + gearbox", "DOL" if b["drive_kw"] <= 15 else "Soft-start", f"{b['drive_kw']:.1f}"])
    return rows


def build_sheets(m: dict, single: bool = True) -> list:
    """single=True (default): ONE master A0 sheet with iso render, plan, elevation and schedules."""
    if single:
        try:
            from . import schematic_master as _sm
        except ImportError:
            import schematic_master as _sm
        return [_sm.build_master(m)]
    sheets = _ga_sheets(m)
    sheets += _paged_tables(m, "Equipment schedule",
        [(16, "start"), (50, "start"), (50, "start"), (30, "start"), (14, "end"), (14, "end"), (18, "end"), (22, "start"), (170, "start")],
        ["Tag", "Description", "Model", "L×W×H (m)", "Elev.", "Wt (t)", "Motor kW", "Starter", "Specification"], _equip_rows(m))
    sheets += _paged_tables(m, "Belt conveyor schedule",
        [(14, "start"), (92, "start"), (36, "start"), (16, "end"), (14, "end"), (16, "end"), (16, "end"), (14, "end"), (16, "end"), (14, "end"), (16, "end"), (16, "end"), (20, "end")],
        ["No.", "Service", "From → To", "Len m", "Lift m", "Incl °", "Width", "m/s", "t/h", "kW", "Carry", "Return", "Belt m"], _belt_rows(m))
    if m.get("stage_outputs"):
        sheets += _paged_tables(m, "Stage-wise output schedule",
            [(14, "start"), (62, "start"), (50, "start"), (30, "start"), (72, "start"), (18, "end"), (16, "end"), (18, "start"), (18, "start")],
            ["Stage", "Product", "Source", "Size", "Typical use", "t/h", "% feed", "Belt", "Pile"], _stage_rows(m),
            extra=lambda cv, y: cv.text(15, y + 8, "Indicative mass balance and product sizes (rules of thumb, closed-side-setting derived) — confirm with screen analysis / PROMAN process team.", 2.3, "STRUCT"))
    sheets += _paged_tables(m, "Structural schedule",
        [(95, "start"), (50, "start"), (50, "start"), (30, "end"), (30, "end"), (40, "end")],
        ["Item", "Type", "Size", "Level m", "Columns/legs", "Est. steel kg"], _struct_rows(m),
        extra=lambda cv, y: cv.text(15, y + 8, f"Quotation structural steel (commercial basis): {m['summary']['structural_steel_mt']} MT  —  modelled steel above is indicative and excludes secondary steel, chutes and liners.", 2.4, "TEXT"))
    s = m["summary"]
    sheets += _paged_tables(m, "Motor & power list",
        [(20, "start"), (110, "start"), (14, "end"), (20, "end"), (18, "end"), (60, "start"), (30, "start"), (24, "end")],
        ["Tag", "Description", "Qty", "kW each", "HP", "Type", "Starter", "Total kW"], _motor_rows(m),
        extra=lambda cv, y: (cv.text(15, y + 8, f"Total connected load: {s['connected_kw']:.0f} kW   |   MCC / transformer: {s['mcc_kva']} kVA   |   Supply: 415 V, 3-phase, 50 Hz", 2.8, "TEXT", bold=True),
                             cv.text(15, y + 14, "Motor sizes from PROMAN standard drive list; belt drives estimated from lift and length — confirm at detailed design.", 2.2, "STRUCT")))
    if m["warnings"]:
        cv = Canvas("Engineering notes", kind="table"); cv.text(15, 19, "ENGINEERING NOTES", 4.0, "TEXT", bold=True)
        for i, w in enumerate(m["warnings"]): cv.text(15, 30 + i * 6, "• " + w, 2.6, "DIM")
        sheets.append(dict(cv=cv, scale="—"))
    total = len(sheets)
    for i, sh in enumerate(sheets): _title_block(sh["cv"], m, i + 1, total, sh["cv"].title, sh["scale"])
    return [sh["cv"] for sh in sheets]


# =============================================================== backends
def to_svg(cv: Canvas) -> str:
    c = COL; out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {cv.w} {cv.h}" font-family="Helvetica,Arial,sans-serif"><rect width="{cv.w}" height="{cv.h}" fill="#fff"/>']
    cid = 0
    for op in cv.ops:
        k = op[0]
        if k == "line":
            _, x1, y1, x2, y2, ly, w, d = op; out.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{c[ly]}" stroke-width="{w}"' + (f' stroke-dasharray="{d}"' if d else "") + "/>")
        elif k == "rect":
            _, x, y, w, h, ly, fill, lw, d = op; out.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(w, 0):.2f}" height="{max(h, 0):.2f}" fill="{fill or "none"}" stroke="{c[ly]}" stroke-width="{lw}"' + (f' stroke-dasharray="{d}"' if d else "") + "/>")
        elif k == "poly":
            _, pts, ly, fill, lw, closed = op; tag = "polygon" if closed else "polyline"; out.append(f'<{tag} points="{" ".join(f"{x:.2f},{y:.2f}" for x, y in pts)}" fill="{fill or "none"}" stroke="{c[ly]}" stroke-width="{lw}"/>')
        elif k == "circle":
            _, x, y, r, ly, fill, lw = op; out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r:.2f}" fill="{fill or "none"}" stroke="{c[ly]}" stroke-width="{lw}"/>')
        elif k == "text":
            _, x, y, s, sz, ly, an, rot, bold = op
            out.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{sz}" fill="{c[ly]}" text-anchor="{an}"' + (' font-weight="bold"' if bold else "") + (f' transform="rotate({rot} {x:.2f} {y:.2f})"' if rot else "") + f">{escape(s)}</text>")
        elif k == "clip":
            cid += 1; _, x, y, w, h = op; out.append(f'<clipPath id="cp{cid}"><rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}"/></clipPath><g clip-path="url(#cp{cid})">')
        elif k == "endclip": out.append("</g>")
        elif k == "logo":
            _, x, y, w = op; out.append(f'<image href="/static/proman-logo.png" x="{x}" y="{y}" width="{w}" height="{w / 3.944:.2f}"/>')
    out.append("</svg>"); return "".join(out)


def build_pdf(m: dict, path) -> str:
    from reportlab.pdfgen import canvas as rl
    from reportlab.lib.utils import ImageReader
    K = 72 / 25.4
    sheets_ = build_sheets(m)
    pdf = rl.Canvas(str(path), pagesize=(sheets_[0].w * K, sheets_[0].h * K)); pdf.setTitle(f"PROMAN {m['params']['tph']} TPH plant — schematic design")
    pdf.setAuthor("PROMAN Infrastructure")
    def col(h): return h
    for cv in sheets_:
        PAGE_H = cv.h; pdf.setPageSize((cv.w * K, cv.h * K))
        pdf.saveState(); pdf.scale(K, K)
        clip = 0
        for op in cv.ops:
            k = op[0]
            if k == "line":
                _, x1, y1, x2, y2, ly, w, d = op; pdf.setStrokeColor(COL[ly]); pdf.setLineWidth(w); pdf.setDash(*([[float(t) for t in d.split(",")], 0] if d else [[], 0])); pdf.line(x1, PAGE_H - y1, x2, PAGE_H - y2)
            elif k == "rect":
                _, x, y, w, h, ly, fill, lw, d = op; pdf.setStrokeColor(COL[ly]); pdf.setLineWidth(lw); pdf.setDash(*([[float(t) for t in d.split(",")], 0] if d else [[], 0]))
                if fill: pdf.setFillColor(fill)
                pdf.rect(x, PAGE_H - y - h, max(w, 0), max(h, 0), stroke=1, fill=1 if fill else 0)
            elif k == "poly":
                _, pts, ly, fill, lw, closed = op; p = pdf.beginPath(); p.moveTo(pts[0][0], PAGE_H - pts[0][1])
                for x, y in pts[1:]: p.lineTo(x, PAGE_H - y)
                if closed: p.close()
                pdf.setStrokeColor(COL[ly]); pdf.setLineWidth(lw); pdf.setDash([], 0)
                if fill: pdf.setFillColor(fill)
                pdf.drawPath(p, stroke=1, fill=1 if fill else 0)
            elif k == "circle":
                _, x, y, r, ly, fill, lw = op; pdf.setStrokeColor(COL[ly]); pdf.setLineWidth(lw); pdf.setDash([], 0)
                if fill: pdf.setFillColor(fill)
                pdf.circle(x, PAGE_H - y, r, stroke=1, fill=1 if fill else 0)
            elif k == "text":
                _, x, y, s, sz, ly, an, rot, bold = op; pdf.setFillColor(COL[ly]); pdf.setFont("Helvetica-Bold" if bold else "Helvetica", sz)
                s = s.replace("→", "->").replace("×", "x").replace("—", "-").replace("•", "-").replace("°", "°").replace("…", "...")
                {"start": pdf.drawString, "middle": pdf.drawCentredString, "end": pdf.drawRightString}[an](x, PAGE_H - y, s)
            elif k == "clip":
                pdf.saveState(); _, x, y, w, h = op; p = pdf.beginPath(); p.rect(x, PAGE_H - y - h, w, h); pdf.clipPath(p, stroke=0, fill=0); clip += 1
            elif k == "endclip": pdf.restoreState(); clip -= 1
            elif k == "logo" and LOGO.exists():
                _, x, y, w = op; pdf.drawImage(ImageReader(str(LOGO)), x, PAGE_H - y - w / 3.944, width=w, height=w / 3.944, mask="auto")
        pdf.restoreState(); pdf.showPage()
    pdf.save(); return str(path)


def build_dxf(m: dict, path) -> str:
    import ezdxf
    doc = ezdxf.new("R2010"); doc.units = ezdxf.units.MM; msp = doc.modelspace()
    for name, aci in (("EQUIPMENT", 5), ("BELTS", 7), ("STRUCTURE", 8), ("STOCKPILES", 30), ("SERVICES", 3), ("DIMS", 1), ("TEXT", 7), ("GRID", 252)):
        doc.layers.add(name, color=aci)
    LY = dict(EQUIP="EQUIPMENT", BELT="BELTS", STRUCT="STRUCTURE", PILE="STOCKPILES", SERV="SERVICES", DIM="DIMS", TEXT="TEXT", GRID="GRID", FRAME="TEXT")
    S = 1000.0
    e = m["extents"]; ydn = lambda z: -z * S                       # plan: +z down the drawing -> negative DXF y
    def T(x, y, s, h=0.9, layer="TEXT", mid=False):
        t = msp.add_text(s, dxfattribs=dict(height=h * S, layer=layer));
        t.set_placement((x * S, y * S), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER if mid else ezdxf.enums.TextEntityAlignment.LEFT)
    # ---- plan (y = -z)
    msp.add_text("PLAN VIEW", dxfattribs=dict(height=2.2 * S, layer="TEXT")).set_placement((e["x_min"] * S, (-e["z_min"] + 6) * S))
    for s in m["structures"]:
        if s["type"] == "platform":
            msp.add_lwpolyline([(s["x0"] * S, -s["z0"] * S), ((s["x0"] + s["L"]) * S, -s["z0"] * S), ((s["x0"] + s["L"]) * S, -(s["z0"] + s["W"]) * S), (s["x0"] * S, -(s["z0"] + s["W"]) * S)], close=True, dxfattribs=dict(layer="STRUCTURE", linetype="DASHED" if "DASHED" in doc.linetypes else "CONTINUOUS"))
        else:
            msp.add_lwpolyline([(s["x0"] * S, -s["z0"] * S), ((s["x0"] + s["L"]) * S, -s["z0"] * S), ((s["x0"] + s["L"]) * S, -(s["z0"] + s["W"]) * S), (s["x0"] * S, -(s["z0"] + s["W"]) * S)], close=True, dxfattribs=dict(layer="STRUCTURE"))
    for p in m["stockpiles"]:
        msp.add_circle((p["x"] * S, -p["z"] * S), p["r"] * S, dxfattribs=dict(layer="STOCKPILES")); T(p["x"], -p["z"], f"{p['id']} {p['label']}", 0.9, "TEXT", True)
    for s in m["services"]:
        if "x0" in s:
            msp.add_lwpolyline([(s["x0"] * S, -(s["z"] - s["W"] / 2) * S), ((s["x0"] + s["L"]) * S, -(s["z"] - s["W"] / 2) * S), ((s["x0"] + s["L"]) * S, -(s["z"] + s["W"] / 2) * S), (s["x0"] * S, -(s["z"] + s["W"] / 2) * S)], close=True, dxfattribs=dict(layer="SERVICES")); T(s["x0"] + s["L"] / 2, -s["z"], s["id"], .8, "TEXT", True)
    for b in m["belts"]:
        x1, z1, x2, z2 = b["start"][0], b["start"][2], b["end"][0], b["end"][2]; a = math.atan2(z2 - z1, x2 - x1); hw = b["width_mm"] / 2000
        nx, nz = -math.sin(a) * hw, math.cos(a) * hw
        for sg in (-1, 1): msp.add_line(((x1 + sg * nx) * S, -(z1 + sg * nz) * S), ((x2 + sg * nx) * S, -(z2 + sg * nz) * S), dxfattribs=dict(layer="BELTS"))
        msp.add_line((x1 * S, -z1 * S), (x2 * S, -z2 * S), dxfattribs=dict(layer="BELTS")); T((x1 + x2) / 2, -(z1 + z2) / 2 + 1.2, b["id"], .8, "TEXT", True)
    for q in m["equipment"]:
        if q["category"] in ("CONE", "VSI"): msp.add_circle((q["cx"] * S, -q["z"] * S), q["L"] / 2 * S, dxfattribs=dict(layer="EQUIPMENT"))
        else: msp.add_lwpolyline([(q["x0"] * S, -(q["z"] - q["W"] / 2) * S), ((q["x0"] + q["L"]) * S, -(q["z"] - q["W"] / 2) * S), ((q["x0"] + q["L"]) * S, -(q["z"] + q["W"] / 2) * S), (q["x0"] * S, -(q["z"] + q["W"] / 2) * S)], close=True, dxfattribs=dict(layer="EQUIPMENT"))
        T(q["cx"], -(q["z"] - q["W"] / 2) + 1.6, f"{q['tag']}", 1.0, "TEXT", True)
    # ---- elevation (placed below plan)
    off = -(e["z_max"] - e["z_min"] + 40)                          # metres below the plan
    msp.add_text("ELEVATION", dxfattribs=dict(height=2.2 * S, layer="TEXT")).set_placement((e["x_min"] * S, (off + e["max_height_m"] + 6) * S))
    msp.add_line((e["x_min"] * S, off * S), (e["x_max"] * S, off * S), dxfattribs=dict(layer="STRUCTURE"))
    for s in m["structures"]:
        if s["type"] == "platform":
            msp.add_line((s["x0"] * S, (off + s["elev"]) * S), ((s["x0"] + s["L"]) * S, (off + s["elev"]) * S), dxfattribs=dict(layer="STRUCTURE"))
            for i in range(s["cols_x"]):
                xx = (s["x0"] + s["L"] * i / (s["cols_x"] - 1)) * S; msp.add_line((xx, off * S), (xx, (off + s["elev"]) * S), dxfattribs=dict(layer="STRUCTURE"))
        else: msp.add_lwpolyline([(s["x0"] * S, off * S), ((s["x0"] + s["L"]) * S, off * S), ((s["x0"] + s["L"]) * S, (off + s["elev"]) * S)], close=True, dxfattribs=dict(layer="STRUCTURE"))
    for q in m["equipment"]:
        msp.add_lwpolyline([(q["x0"] * S, (off + q["elev"]) * S), ((q["x0"] + q["L"]) * S, (off + q["elev"]) * S), ((q["x0"] + q["L"]) * S, (off + q["elev"] + q["H"]) * S), (q["x0"] * S, (off + q["elev"] + q["H"]) * S)], close=True, dxfattribs=dict(layer="EQUIPMENT"))
        T(q["cx"], off + q["elev"] + q["H"] + 1.0, f"{q['tag']} (+{q['elev']:.2f})", .8, "TEXT", True)
    for b in m["belts"]:
        msp.add_line((b["start"][0] * S, (off + b["start"][1]) * S), (b["end"][0] * S, (off + b["end"][1]) * S), dxfattribs=dict(layer="BELTS"))
        T((b["start"][0] + b["end"][0]) / 2, off + (b["start"][1] + b["end"][1]) / 2 + 1.0, f"{b['id']} {b['incline_deg']}deg", .7, "TEXT", True)
    for p in m["stockpiles"]:
        msp.add_lwpolyline([((p["x"] - p["r"]) * S, off * S), (p["x"] * S, (off + p["h"]) * S), ((p["x"] + p["r"]) * S, off * S)], close=True, dxfattribs=dict(layer="STOCKPILES"))
    pr = m["params"]; msp.add_text(f"PROMAN  |  {pr['tph']} TPH {pr['stages']}-stage {pr['material']}  |  {pr.get('client_name') or ''}  |  {date.today():%d-%b-%Y}  |  PRELIMINARY", dxfattribs=dict(height=1.4 * S, layer="TEXT")).set_placement((e["x_min"] * S, (off - 12) * S))
    doc.saveas(str(path)); return str(path)


def build_xlsx(m: dict, path) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    wb = Workbook(); H = PatternFill("solid", fgColor="1F4E9C"); HF = Font(bold=True, color="FFFFFF"); SEC = PatternFill("solid", fgColor="DCE7F7")
    thin = Side(style="thin", color="B8C4D2"); BD = Border(left=thin, right=thin, top=thin, bottom=thin)
    p, s = m["params"], m["summary"]
    ws = wb.active; ws.title = "Cover"
    rows = [("PROMAN — Plant Equipment Datasheets", ""), ("Capacity", f"{p['tph']} TPH"), ("Stages", p["stages"]), ("Material", p["material"]), ("Client", p.get("client_name") or ""), ("Reference", p.get("ref_no") or ""),
            ("Date", f"{date.today():%d-%b-%Y}"), ("Machines", s["equipment_count"]), ("Belt conveyors", s["belt_count"]), ("Total belt length (m)", s["total_belt_length_m"]), ("Connected load (kW)", s["connected_kw"]),
            ("MCC / Transformer (kVA)", s["mcc_kva"]), ("Equipment weight (t)", s["equipment_weight_t"]), ("Plant footprint (m)", f"{m['extents']['length_m']} × {m['extents']['width_m']}"),
            ("Status", "PRELIMINARY — dimensions indicative until PROMAN GA drawings are confirmed")]
    for r in rows: ws.append(r)
    ws["A1"].font = Font(bold=True, size=14); ws.column_dimensions["A"].width = 30; ws.column_dimensions["B"].width = 60
    def hdr(wsx, row, vals):
        for j, v in enumerate(vals, 1):
            c = wsx.cell(row=row, column=j, value=v); c.fill = H; c.font = HF; c.alignment = Alignment(wrap_text=True, vertical="center"); c.border = BD
    # summary equipment
    ws = wb.create_sheet("Equipment list"); cols = ["Tag", "Description", "Model", "Stage", "L (m)", "W (m)", "H (m)", "Base elev (m)", "Feed ht (m)", "Weight (t)", "Motor qty", "kW each", "HP", "Motor type", "Starter", "Specification"]
    hdr(ws, 1, cols)
    for e in m["equipment"]:
        ws.append([e["tag"], e["label"], e["model"], e["stage"], e["L"], e["W"], e["H"], e["elev"], e["feed_h"], e["weight_t"], e["motor_qty"], e["motor_kw"], e["motor_hp"], e["motor_type"], e["starter"], e["specs"]])
    for sv in m["services"]:
        if "x0" in sv: ws.append([sv["id"], sv["label"], sv["type"], "", sv["L"], sv["W"], sv["H"], 0, "", sv["weight_t"]])
    for i, wd in enumerate([10, 30, 30, 7, 8, 8, 8, 11, 10, 10, 9, 9, 7, 24, 14, 70], 1): ws.column_dimensions[ws.cell(1, i).column_letter].width = wd
    ws.freeze_panes = "A2"
    # per-equipment datasheets
    for e in m["equipment"]:
        wsx = wb.create_sheet(e["tag"][:31]); wsx.column_dimensions["A"].width = 34; wsx.column_dimensions["B"].width = 52
        wsx.append([f"{e['tag']} — {e['label']}", ""]); wsx["A1"].font = Font(bold=True, size=13); wsx.append([])
        def sec(title):
            r = wsx.max_row + 1; wsx.cell(r, 1, title).font = Font(bold=True); wsx.cell(r, 1).fill = SEC; wsx.cell(r, 2).fill = SEC
        def kv(k, v):
            wsx.append([k, v]); [setattr(wsx.cell(wsx.max_row, c), "border", BD) for c in (1, 2)]
        sec("GENERAL"); kv("Tag", e["tag"]); kv("Description", e["label"]); kv("Model", e["model"]); kv("Process stage", e["stage"]); kv("Duty", f"{p['tph']} TPH nominal, {p['material']}")
        sec("DIMENSIONS & WEIGHT"); kv("Length × Width × Height (m)", f"{e['L']:.2f} × {e['W']:.2f} × {e['H']:.2f}"); kv("Base elevation (m)", e["elev"]); kv("Feed height above base (m)", e["feed_h"]); kv("Discharge height above base (m)", e["disc_h"]); kv("Operating weight (t)", e["weight_t"]); kv("Plan position (x, z) (m)", f"{e['cx']:.1f}, {e['z']:.1f}")
        sec("DRIVE"); kv("Motors", f"{e['motor_qty']} × {e['motor_kw']} kW ({e['motor_hp']} HP)"); kv("Motor type", e["motor_type"]); kv("Starter", e["starter"]); kv("Supply", "415 V, 3 Ph, 50 Hz"); kv("Enclosure / insulation", "IP55 / Class F")
        sel = e.get("sel") or {}
        if sel:
            sec("SELECTION DATA")
            for k, v in sel.items():
                if isinstance(v, (str, int, float, bool)) and k not in ("footprint_key",): kv(k.replace("_", " ").capitalize(), v)
        fp = e.get("fp") or {}
        if fp:
            sec("OEM FOOTPRINT RECORD")
            for k in ("jaw_opening_mm", "css_range_mm", "tph_range", "confirmed", "note"):
                if k in fp: kv(k.replace("_", " ").capitalize(), str(fp[k]))
        pf = next((x for x in m["structures"] if x.get("for_id") == e["id"]), None)
        if pf: sec("SUPPORTING STRUCTURE"); kv("Platform (L × W) (m)", f"{pf['L']:.1f} × {pf['W']:.1f}"); kv("Platform level (m)", pf["elev"]); kv("Columns", pf["cols_x"] * pf["cols_z"] - (pf["cols_x"] - 2) * (pf["cols_z"] - 2)); kv("Access", "Staircase + handrails (IS 4014)")
        sec("NOTES"); kv("Specification", e["specs"]); kv("Status", "Preliminary — confirm with PROMAN GA drawing")
    # belts
    ws = wb.create_sheet("Belt conveyors"); cols = ["No.", "Service", "From", "To", "Length (m)", "Horiz (m)", "Lift (m)", "Incline (°)", "Belt width (mm)", "Speed (m/s)", "Capacity (t/h)", "Drive (kW)", "Carry idlers", "Return idlers", "Trestles", "Belt loop length (m)", "Belt grade (indicative)", "Take-up (indicative)", "Drive arrangement (indicative)"]
    hdr(ws, 1, cols)
    for b in m["belts"]:
        plies = 3 if b["width_mm"] <= 650 else 4 if b["width_mm"] <= 1000 else 5
        ws.append([b["id"], b["purpose"], b["frm"], b["to"], b["length_m"], b["horiz_m"], b["lift_m"], b["incline_deg"], b["width_mm"], b["speed_mps"], b["capacity_tph"], b["drive_kw"], b["carry_idlers"], b["return_idlers"], b["trestles"], b["belt_len_m"],
                   f"EP{ 200 if b['width_mm'] <= 650 else 315 }/{plies}, 5+2 mm", "Gravity" if b["length_m"] > 60 else "Screw", "Gearbox + fluid coupling" if b["drive_kw"] > 30 else "Helical gearmotor"])
    for i in range(1, len(cols) + 1): ws.column_dimensions[ws.cell(1, i).column_letter].width = 14
    ws.column_dimensions["B"].width = 55; ws.freeze_panes = "A2"
    # structure
    ws = wb.create_sheet("Structures"); hdr(ws, 1, ["Item", "Type", "L (m)", "W (m)", "Level (m)", "Columns", "Est. steel (kg)"])
    for r in m["structures"]:
        if r["type"] == "platform":
            n = r["cols_x"] * r["cols_z"] - (r["cols_x"] - 2) * (r["cols_z"] - 2); ws.append([r["label"], "Platform", r["L"], r["W"], r["elev"], n, round(r["L"] * r["W"] * 95 + n * r["elev"] * 38)])
        else: ws.append([r["label"], "Earth ramp", r["L"], r["W"], r["elev"], "", ""])
    ws.append([]); ws.append(["Quotation structural steel (MT)", s["structural_steel_mt"]]); ws.column_dimensions["A"].width = 40
    # motors
    ws = wb.create_sheet("Motor & power list"); hdr(ws, 1, ["Tag", "Description", "Qty", "kW each", "HP", "Type", "Starter", "Total kW"])
    tot = 0
    for e in m["equipment"]: ws.append([e["tag"], e["label"], e["motor_qty"], e["motor_kw"], e["motor_hp"], e["motor_type"], e["starter"], e["motor_qty"] * e["motor_kw"]]); tot += e["motor_qty"] * e["motor_kw"]
    for b in m["belts"]: ws.append([b["id"], b["purpose"], 1, b["drive_kw"], round(b["drive_kw"] * 1.341), "SCIM IP55 + gearbox", "DOL" if b["drive_kw"] <= 15 else "Soft-start", b["drive_kw"]]); tot += b["drive_kw"]
    ws.append([]); ws.append(["", "TOTAL CONNECTED LOAD (kW)", "", "", "", "", "", tot]); ws.append(["", "MCC / transformer (kVA)", "", "", "", "", "", s["mcc_kva"]]); ws.column_dimensions["B"].width = 55
    ws = wb.create_sheet("Stage outputs"); hdr(ws, 1, ["Stage", "Product", "Source", "Size", "Use", "Flow (t/h)", "% of feed", "Belt", "Pile"])
    for r in m.get("stage_outputs", []): ws.append([r["stage"] or "Final", r["name"], r["source"], r["size"], r["use"], r["flow_tph"], r["share_pct"], r["belt"], r["pile"]])
    for col, w in zip("ABCDEFGHI", (8, 30, 28, 16, 40, 12, 10, 10, 10)): ws.column_dimensions[col].width = w
    # stockpiles
    ws = wb.create_sheet("Stockpiles"); hdr(ws, 1, ["ID", "Product", "Height (m)", "Base radius (m)", "Volume (m³)", "Capacity (t)"])
    for q in m["stockpiles"]: ws.append([q["id"], q["label"], q["h"], q["r"], q["vol_m3"], q["cap_t"]])
    ws.column_dimensions["B"].width = 36
    wb.save(str(path)); return str(path)
