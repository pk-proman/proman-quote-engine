"""
PROMAN Plant Model
==================
Builds a complete, parameter-driven plant model (equipment, belts, structures,
stockpiles, services) from the equipment schedule + site inputs.

Single source of truth for:
  * the 3D viewer           (/api/plant/model)
  * the schematic drawings  (/schematic, PDF, DXF, Excel datasheets)

Coordinate system (metres):  x = flow direction, y = elevation, z = lateral.
Every dimension is derived from footprints.json, elevations, belt incline
limits and TPH — nothing is a fixed-size placeholder.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

try:                                   # imported as part of the `engine` package
    from .equipment_selector import build_equipment_schedule
    from .procurement_bom import MOTOR_SPECS, _belt_width_mm, _structural_mt
except ImportError:                    # imported top-level (main.py adds engine/ to sys.path)
    from equipment_selector import build_equipment_schedule
    from procurement_bom import MOTOR_SPECS, _belt_width_mm, _structural_mt

_FOOT = json.loads((Path(__file__).parent / "masters" / "footprints.json").read_text())

MAX_INCLINE_DEG = 18.0          # belt incline limit for crushed aggregate
STD_MOTORS = [5.5, 7.5, 11, 15, 18.5, 22, 30, 37, 45, 55, 75, 90, 110, 132]


# ---------------------------------------------------------------- helpers
def _fp(cat: str, key: str | None, fallback: dict) -> dict:
    d = (_FOOT.get(cat) or {}).get(key or "", None)
    return dict(d) if d else dict(fallback)


def _motor_for(model: str) -> dict:
    m = MOTOR_SPECS.get(model)
    if not m:
        for k, v in MOTOR_SPECS.items():
            if k.split(" ")[0] in model:
                m = v
                break
    return m or {"qty": 1, "kw": 11, "hp": 15, "type": "TEFC", "start": "DOL"}


def _std_motor(kw: float) -> float:
    for s in STD_MOTORS:
        if kw <= s:
            return s
    return STD_MOTORS[-1]


def _belt_speed(width_mm: int) -> float:
    return 1.6 if width_mm <= 650 else 2.0 if width_mm <= 900 else 2.5


class _Plant:
    def __init__(self, p: dict, schedule: dict):
        self.p = p
        self.s = schedule
        self.eq: list[dict] = []
        self.belts: list[dict] = []
        self.structs: list[dict] = []
        self.stock: list[dict] = []
        self.services: list[dict] = []
        self.warnings: list[str] = []
        self._tag = {}
        self.belt_w = _belt_width_mm(p["tph"])

    # -- tags
    def tag(self, prefix: str) -> str:
        self._tag[prefix] = self._tag.get(prefix, 0) + 1
        return f"{prefix}-{self._tag[prefix]:02d}"

    # -- equipment
    def add_eq(self, id, cat, prefix, label, model, x0, el, z, L, W, H, stage,
               feed_h=None, disc_h=0.5, weight_t=0, specs="", platform=True, **extra):
        mot = _motor_for(model)
        e = dict(id=id, tag=self.tag(prefix), category=cat, label=label, model=model,
                 x0=round(x0, 2), cx=round(x0 + L / 2, 2), z=round(z, 2), elev=round(el, 2),
                 L=L, W=W, H=H, stage=stage,
                 feed_h=feed_h if feed_h is not None else H, disc_h=disc_h,
                 weight_t=weight_t, motor_kw=mot["kw"], motor_qty=mot["qty"],
                 motor_hp=mot["hp"], motor_type=mot["type"], starter=mot["start"],
                 specs=specs, platform=platform)
        e.update(extra)
        e.setdefault('fp', {})
        self.eq.append(e)
        return e

    def feed_pt(self, e):    # top-centre of equipment (where a belt drops into it)
        return (e["cx"], e["elev"] + e["feed_h"], e["z"])

    def disc_pt(self, e, dz=0.0):   # underside discharge point
        return (e["cx"], e["elev"] + e["disc_h"], e["z"] + dz)

    # -- belts
    def add_belt(self, purpose, a, b, frm, to, width=None, kind="process"):
        width = width or self.belt_w
        dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        horiz = math.hypot(dx, dz)
        length = math.hypot(horiz, dy)
        incline = math.degrees(math.atan2(dy, horiz)) if horiz > 0 else 0
        lift = max(dy, 0)
        speed = _belt_speed(width)
        kw = (self.p["tph"] * (lift + 0.035 * length) * 0.00272 / 0.85) * 1.25 + 1.5
        kw = _std_motor(kw)
        if abs(incline) > MAX_INCLINE_DEG + 0.5:
            self.warnings.append(f"Belt {purpose}: incline {incline:.1f}° exceeds {MAX_INCLINE_DEG}° — increase run length")
        n_idlers_c = max(2, int(length / 1.2))
        n_idlers_r = max(2, int(length / 3.0))
        b_ = dict(id=f"BC-{len(self.belts) + 1:02d}", purpose=purpose, frm=frm, to=to,
                  start=[round(v, 2) for v in a], end=[round(v, 2) for v in b],
                  length_m=round(length, 1), horiz_m=round(horiz, 1), lift_m=round(dy, 1),
                  incline_deg=round(incline, 1), width_mm=width, speed_mps=speed,
                  capacity_tph=round(self.p["tph"] * 1.2), drive_kw=kw,
                  carry_idlers=n_idlers_c, return_idlers=n_idlers_r,
                  trestles=max(2, int(horiz / 6.0) + 1), kind=kind,
                  belt_len_m=round(2 * length + 6, 1))
        self.belts.append(b_)
        return b_

    # -- structure: platform + columns + stair for an elevated machine
    def add_platform(self, e, pad=1.4, label=None):
        if e["elev"] < 0.8:
            return
        L, W = e["L"] + 2 * pad, e["W"] + 2 * pad
        self.structs.append(dict(
            type="platform", for_id=e["id"], label=label or f"{e['tag']} platform",
            x0=round(e["x0"] - pad, 2), z0=round(e["z"] - W / 2, 2), L=round(L, 2), W=round(W, 2),
            elev=e["elev"], cols_x=max(2, int(L / 4.5) + 1), cols_z=max(2, int(W / 4.5) + 1),
            stair_side=1 if e["z"] <= 0 else -1))


# ---------------------------------------------------------------- builder
def build_plant_model(
    tph: float,
    stages: int,
    material: str = "Granite",
    products: list | None = None,
    site_length_m: float | None = None,
    site_width_m: float | None = None,
    elevations: dict | None = None,
    spacings: dict | None = None,
    options: dict | None = None,
) -> dict:
    options = options or {}
    elevations = {k: v for k, v in (elevations or {}).items() if v is not None}
    spacings = {k: v for k, v in (spacings or {}).items() if v is not None}
    sch = build_equipment_schedule(tph, stages, material)
    P = _Plant(dict(tph=tph, stages=stages, material=material), sch)

    # ---- products drive screen decks + stockpiles
    prod = [x for x in (products or []) if str(x).strip()] or list(sch["gradation"]["products"])
    prod = prod[:8]
    fin_scr = sch["screens"]["final"]
    if len(prod) > fin_scr.get("decks", 4) + 1:
        P.warnings.append(f"{len(prod)} products requested but selected screen has {fin_scr.get('decks')} decks — "
                          "an additional screen or a re-cut gradation is required.")

    # ---- elevations (inputs override defaults)
    el_cone = elevations.get("cone", 5.5)
    el_pre = elevations.get("prescreen", 5.0)
    el_s2 = elevations.get("surge2", 3.0)
    el_vsi = elevations.get("vsi", 7.5)
    el_scr = elevations.get("screen", 4.5)

    # ---- footprints
    vgf_fp = _fp("VGF", sch["vgf"]["footprint_key"], dict(length_m=4.8, width_m=1.4, height_m=1.0, weight_t=1.8, discharge_h=0.3))
    jaw_fp = _fp("JAW", sch["jaw"]["footprint_key"], dict(length_m=3.2, width_m=2.2, height_m=2.4, weight_t=14, discharge_h=1.83))
    cone_fp = _fp("CONE", (sch["cone"] or {}).get("footprint_key"), dict(length_m=4.0, width_m=4.0, height_m=3.5, weight_t=25, discharge_h=0.5))
    scr_fp = _fp("SCREEN", fin_scr["footprint_key"], dict(length_m=6.8, width_m=2.8, height_m=2.4, weight_t=9, discharge_h=0.5))

    jaw_h = jaw_fp["height_m"]
    twin_cone = bool((sch["cone"] or {}).get("twin"))
    twin_scr = bool(fin_scr.get("twin"))

    # ===================================================== STAGE 0/1 — ROM + VGF + JAW
    hop_L, hop_W = 5.0 + tph / 150, 4.2 + tph / 250
    vgf_el = jaw_h + 0.3
    hop_H = 2.0 + tph / 400
    hop_x0 = 0.0
    hop = P.add_eq("hopper", "HOPPER", "HP", "ROM Dump Hopper", f"{int(8 + tph/12)} T Hopper",
                   hop_x0, vgf_el, 0, hop_L, hop_W, hop_H, 0, feed_h=hop_H, disc_h=0,
                   weight_t=round(4 + tph / 40, 1), specs=f"Capacity {int(8 + tph/12)} T | Dump height {vgf_el + hop_H:.1f} m",
                   platform=False)
    ramp_len = max(12.0, (vgf_el + hop_H) * 4)
    P.structs.append(dict(type="ramp", label="Earth ramp (truck dump)", x0=round(hop_x0 - ramp_len, 1),
                          z0=round(-hop_W / 2, 2), L=round(ramp_len, 1), W=round(hop_W, 2), elev=round(vgf_el + hop_H, 2)))

    vgf = P.add_eq("vgf", "VGF", "VGF", sch["vgf"]["model"], sch["vgf"]["model"],
                   hop_x0 + 0.4, vgf_el, 0, vgf_fp["length_m"], vgf_fp["width_m"], vgf_fp["height_m"], 1,
                   feed_h=vgf_fp["height_m"], disc_h=-vgf_el + 0.4, weight_t=vgf_fp["weight_t"], fp=vgf_fp, sel=sch["vgf"],
                   specs=f"Feed {sch['vgf'].get('feed_capacity_mtph')} mt/h | max feed {sch['vgf'].get('max_feed_mm')} mm",
                   platform=True)
    # hopper sits on VGF frame – make hopper footprint cover VGF
    jaw_x0 = vgf["x0"] + vgf["L"] - 1.2
    jaw = P.add_eq("jaw", "JAW", "JC", sch["jaw"]["model"], sch["jaw"]["model"],
                   jaw_x0, 0, 0, jaw_fp["length_m"], jaw_fp["width_m"], jaw_h, 1,
                   feed_h=jaw_h, disc_h=jaw_fp["discharge_h"] if jaw_fp["discharge_h"] < 1.9 else 1.0,
                   weight_t=jaw_fp["weight_t"], fp=jaw_fp, sel=sch["jaw"], specs=f"CSS {sch['jaw'].get('css_mm')} mm | {sch['jaw'].get('note','')}",
                   platform=False)

    # VGF fines bypass → side pile
    fines_z = -(max(hop_W, jaw_fp["width_m"]) / 2 + 6)
    # (stockpile added below once x extents known)

    # ===================================================== STAGE 2 — CONE
    def gap_for(dz, minimum):
        return max(minimum, abs(dz) / math.tan(math.radians(MAX_INCLINE_DEG - 1.5)))

    sp = spacings
    bin1_H = 3.0 + tph / 300
    bin1_L = 3.0 + tph / 200
    cone_top_feed = el_cone + cone_fp["height_m"] + bin1_H     # top of surge bin 1
    jaw_dis = P.disc_pt(jaw)
    run1 = sp.get("jaw_to_cone") or gap_for(cone_top_feed + 0.8 - jaw_dis[1], 16)
    cone_x0 = jaw["cx"] + run1 - cone_fp["length_m"] / 2
    cone = P.add_eq("cone", "CONE", "CC", (sch["cone"] or {}).get("model", "Cone"),
                    (sch["cone"] or {}).get("model", "Cone"), cone_x0, el_cone, 0,
                    cone_fp["length_m"], cone_fp["width_m"], cone_fp["height_m"], 2,
                    feed_h=cone_fp["height_m"], disc_h=0.2, weight_t=cone_fp["weight_t"], fp=cone_fp, sel=sch["cone"],
                    specs=f"CSS {(sch['cone'] or {}).get('css_mm')} mm" + (" | Twin unit" if twin_cone else ""),
                    twin=twin_cone) if sch["cone"] else None

    bin1 = None
    if cone:
        bin1 = P.add_eq("surge1", "BIN", "BN", "Cone Surge Bin", f"Surge Bin {int(tph/6)}T",
                        cone["x0"] + (cone["L"] - bin1_L) / 2, el_cone + cone["H"], 0, bin1_L, cone["W"] * 0.8, bin1_H, 2,
                        feed_h=bin1_H, disc_h=0.0, weight_t=round(bin1_H * bin1_L * 0.8, 1),
                        specs=f"{int(tph/6)} T live capacity | feeds cone via MVF", platform=False)
        P.add_platform(cone, pad=1.8)
        P.add_belt("Jaw product → Cone surge bin", jaw_dis, P.feed_pt(bin1), jaw["tag"], bin1["tag"])
        # VGF bypass belt → fines stockpile (side)
        a = (vgf["cx"] + 0.5, vgf_el - 0.5, 0)
        P.add_belt("VGF undersize bypass → fines stockpile", a, (jaw["cx"] + 3, 3.0, fines_z),
                   vgf["tag"], "SP-F", width=600, kind="product")

    # ===================================================== STAGE 2/3 — SCREEN CHAIN
    x_cur = (cone["x0"] + cone["L"] if cone else jaw["x0"] + jaw["L"]) + 3
    prev_src = cone or jaw
    prev_pt = P.disc_pt(prev_src)

    int_scr = vsi = bin2 = mvf = None
    if stages >= 3 and sch.get("vsi") and cone:
        isc = (sch["screens"] or {}).get("intermediate")
        isc_fp = _fp("SCREEN", isc["footprint_key"], dict(length_m=4.8, width_m=1.8, height_m=1.8, weight_t=4, discharge_h=0.5))
        run = sp.get("cone_to_screen") or gap_for(el_pre + isc_fp["height_m"] - prev_pt[1], 12)
        # oversize recycle must climb back to the cone bin within the incline limit
        rec_run = (bin1["elev"] + bin1["H"] + 0.3 - (el_pre + 0.4)) / math.tan(math.radians(MAX_INCLINE_DEG - 2))
        if not sp.get("cone_to_screen"):
            run = max(run, rec_run - isc_fp["length_m"] / 2 + (bin1["cx"] - prev_src["cx"]))
        x0 = prev_src["cx"] + run
        int_scr = P.add_eq("screen_int", "SCREEN", "SC", "Intermediate " + isc["model"], isc["model"],
                           x0, el_pre, 0, isc_fp["length_m"], isc_fp["width_m"], isc_fp["height_m"], 2,
                           feed_h=isc_fp["height_m"], disc_h=0.5, weight_t=isc_fp["weight_t"], fp=isc_fp, sel=isc,
                           specs=f"{isc.get('decks',3)}-deck | pre-VSI sizing")
        P.add_platform(int_scr)
        P.add_belt("Cone product → Intermediate screen", prev_pt, P.feed_pt(int_scr), prev_src["tag"], int_scr["tag"])
        # oversize recycle → cone bin (lateral offset)
        zoff = int_scr["W"] / 2 + 2.2
        P.add_belt("Int. screen oversize recycle → Cone surge bin",
                   (int_scr["cx"] + 1, el_pre + 0.4, zoff), (bin1["cx"], bin1["elev"] + bin1["H"] + 0.3, zoff * 0.6),
                   int_scr["tag"], bin1["tag"], kind="recycle")

        vsi_fp = _fp("VSI", sch["vsi"]["footprint_key"], dict(length_m=2.4, width_m=2.4, height_m=2.0, weight_t=7, discharge_h=0.3))
        bin2_H = 3.0 + tph / 350
        bin2 = P.add_eq("surge2", "BIN", "BN", "VSI Surge Bin", f"Surge Bin {int(tph/10)}T",
                        int_scr["x0"] + int_scr["L"] + 4, el_s2, 0, 2.6 + tph / 300, 2.6 + tph / 300, bin2_H, 3,
                        feed_h=bin2_H, disc_h=0.0, weight_t=round(bin2_H * 6, 1), specs=f"{int(tph/10)} T | VSI feed regulation")
        P.add_platform(bin2, pad=0.8, label="Surge bin 2 support frame")
        P.add_belt("Int. screen undersize → VSI surge bin", P.disc_pt(int_scr), P.feed_pt(bin2), int_scr["tag"], bin2["tag"])

        mvf_fp = _fp("MVF", "MVF_100160", dict(length_m=2.2, width_m=1.4, height_m=1.0, weight_t=1.8))
        mvf = P.add_eq("mvf", "FEEDER", "MVF", "MVF Vibrating Feeder", "MVF 1000x1600",
                       bin2["x0"] + bin2["L"] + 0.2, el_s2 - 0.3, 0, mvf_fp["length_m"], mvf_fp["width_m"], mvf_fp["height_m"], 3,
                       feed_h=mvf_fp["height_m"], disc_h=0.2, weight_t=mvf_fp["weight_t"], specs="Regulated VSI feed", platform=False)

        run = sp.get("cone_to_vsi") or gap_for(el_vsi + vsi_fp["height_m"] - (el_s2 - 0.1), 9)
        vsi = P.add_eq("vsi", "VSI", "VSI", sch["vsi"]["model"], sch["vsi"]["model"],
                       mvf["cx"] + run, el_vsi, 0, vsi_fp["length_m"], vsi_fp["width_m"], vsi_fp["height_m"], 3,
                       feed_h=vsi_fp["height_m"], disc_h=0.3, weight_t=vsi_fp["weight_t"], fp=vsi_fp, sel=sch["vsi"],
                       specs=f"Max feed {sch['vsi'].get('max_feed_mm')} mm" + (f" | {sch['vsi']['motor_hp']}" if sch['vsi'].get('motor_hp') else ""))
        P.add_platform(vsi, pad=1.6)
        P.add_belt("MVF feeder → VSI", P.disc_pt(mvf), P.feed_pt(vsi), mvf["tag"], vsi["tag"])
        prev_src, prev_pt = vsi, P.disc_pt(vsi)
        x_cur = vsi["x0"] + vsi["L"] + 3

    # final screen(s)
    run = sp.get("vsi_to_screen") or sp.get("cone_to_screen") or gap_for(el_scr + scr_fp["height_m"] - prev_pt[1], 12)
    tgt0 = bin2 if (bin2 and stages >= 3) else bin1
    if tgt0 and not (sp.get("vsi_to_screen") or sp.get("cone_to_screen")):
        rec_run = (tgt0["elev"] + tgt0["H"] + 0.3 - (el_scr + 0.4)) / math.tan(math.radians(MAX_INCLINE_DEG - 2))
        run = max(run, rec_run + (tgt0["cx"] - prev_src["cx"]) - scr_fp["length_m"] / 2 - 1.2)
    scr_x0 = prev_src["cx"] + run
    scr_zs = [0.0] if not twin_scr else [-(scr_fp["width_m"] / 2 + 1.5), scr_fp["width_m"] / 2 + 1.5]
    screens = []
    for i, zz in enumerate(scr_zs):
        s_ = P.add_eq("screen_final" + (f"_{i+1}" if twin_scr else ""), "SCREEN", "SC",
                      ("Final " if True else "") + fin_scr["model"], fin_scr["model"],
                      scr_x0, el_scr, zz, scr_fp["length_m"], scr_fp["width_m"], scr_fp["height_m"], stages,
                      feed_h=scr_fp["height_m"], disc_h=0.5, weight_t=scr_fp["weight_t"], fp=scr_fp, sel=fin_scr,
                      specs=f"{fin_scr.get('decks',4)}-deck | {len(prod)} products")
        P.add_platform(s_, pad=1.6)
        screens.append(s_)
        P.add_belt(("Product feed → Final screen" if stages >= 3 else "Cone product → Final screen") + (f" #{i+1}" if twin_scr else ""),
                   (prev_pt[0], prev_pt[1], prev_pt[2] + zz * 0.5), P.feed_pt(s_), prev_src["tag"], s_["tag"])
    sc0 = screens[0]
    # closed-circuit oversize return
    tgt = bin2 if (bin2 and stages >= 3) else bin1
    if tgt:
        zo = sc0["W"] / 2 + 3.0 + (sc0["z"] if twin_scr else 0)
        P.add_belt("Final screen oversize recycle → " + ("VSI surge bin" if tgt is bin2 else "Cone surge bin"),
                   (sc0["cx"] + 1.2, el_scr + 0.4, zo), (tgt["cx"], tgt["elev"] + tgt["H"] + 0.3, zo * 0.5),
                   sc0["tag"], tgt["tag"], kind="recycle")

    # ===================================================== PRODUCT BELTS + STOCKPILES
    n = len(prod)
    pile_h = max(6.0, min(10.0, 5.0 + tph / 120))
    pile_r = pile_h * 1.15
    pitch = pile_r * (1.45 if n <= 5 else 2.1)  # fanned rows → every belt keeps a clear lane
    zs = [(i - (n - 1) / 2) * pitch for i in range(n)]
    x_scr_end = sc0["x0"] + sc0["L"]
    pile_x = x_scr_end + max(16.0, pile_h * 2.0 + 6)
    if sp.get("screen_to_stock"):
        pile_x = sc0["cx"] + sp["screen_to_stock"]
    rank = sorted(range(n), key=lambda j: (-abs(zs[j]), zs[j]))
    row_of = {j: r_ // 2 for r_, j in enumerate(rank)}
    row_dx = (pile_r * 1.5 + 2) if pitch < pile_r * 2 else (pile_r * 0.6 + 2)      # outer piles nearest, inner piles furthest
    for i, name in enumerate(prod):
        zz = zs[i]
        px = pile_x + row_of[i] * row_dx
        src_z = sc0["z"] + (i - (n - 1) / 2) * (sc0["W"] / max(n, 1)) * 0.8
        start = (sc0["x0"] + sc0["L"] * (0.55 + 0.4 * i / max(n - 1, 1)), el_scr + 0.3, src_z)
        end = (px, pile_h + 1.2, zz)
        horiz = math.hypot(end[0] - start[0], end[2] - start[2])
        if (end[1] - start[1]) / max(horiz, 1) > math.tan(math.radians(MAX_INCLINE_DEG)):
            end = (end[0] + 6, end[1], end[2])
        b = P.add_belt(f"Product conveyor → {name}", start, (end[0], end[1], end[2]), sc0["tag"], f"SP-{i+1}",
                       width=max(500, P.belt_w - 100 if tph > 200 else 500), kind="product")
        P.stock.append(dict(id=f"SP-{i+1}", label=name, x=round(px, 1), z=round(zz, 1),
                            h=round(pile_h, 1), r=round(pile_r, 1), vol_m3=round(math.pi * pile_r ** 2 * pile_h / 3),
                            cap_t=round(math.pi * pile_r ** 2 * pile_h / 3 * 1.6), fines=False))
    # fines stockpile from VGF bypass
    P.stock.append(dict(id="SP-F", label="VGF Fines / Quarry Dust", x=round(jaw["cx"] + 3, 1), z=round(fines_z - 3, 1),
                        h=round(pile_h * 0.55, 1), r=round(pile_r * 0.55, 1),
                        vol_m3=round(math.pi * (pile_r * .55) ** 2 * pile_h * .55 / 3),
                        cap_t=round(math.pi * (pile_r * .55) ** 2 * pile_h * .55 / 3 * 1.6), fines=True))

    # ===================================================== SERVICES / AUXILIARIES
    xs = [e["x0"] for e in P.eq] + [e["x0"] + e["L"] for e in P.eq]
    mid_x = (min(xs) + max(xs)) / 2
    side_z = -(max(e["W"] for e in P.eq) / 2 + 9)
    kw_total = sum(e["motor_kw"] * e["motor_qty"] for e in P.eq) + sum(b["drive_kw"] for b in P.belts)
    kva = math.ceil(kw_total * 1.25 / 0.85)
    P.services.append(dict(type="mcc", id="MCC-01", label=f"MCC / Control Room ({kva} kVA)", x0=round(mid_x - 5, 1), z=round(side_z, 1),
                           L=9.0, W=3.2, H=3.2, weight_t=12))
    P.services.append(dict(type="transformer", id="TR-01", label=f"Transformer {_std_kva(kva)} kVA", x0=round(mid_x + 6, 1), z=round(side_z, 1),
                           L=2.4, W=2.0, H=2.6, weight_t=4))
    if options.get("dust_suppression", True):
        tank_kl = max(10, int(tph / 15))
        P.services.append(dict(type="tank", id="WT-01", label=f"Water tank {tank_kl} kL + pump", x0=round(mid_x - 18, 1), z=round(side_z, 1),
                               L=3.6, W=3.6, H=4.0, weight_t=2))
        pts = []
        for e in P.eq:
            if e["category"] in ("JAW", "CONE", "VSI", "SCREEN"):
                pts.append(dict(at=e["tag"], x=e["cx"], y=e["elev"] + e["feed_h"] + 0.4, z=e["z"]))
        P.services.append(dict(type="dust", id="DS-01", label="Dust suppression ring-main + nozzles", points=pts,
                               pump_kw=11 if tph < 300 else 18.5))
        kw_total += 11 if tph < 300 else 18.5
    if options.get("wsg_size") or options.get("wsg"):
        P.services.append(dict(type="wsg", id="WSG-01", label="Wet sand classifier (WSG)", x0=round(pile_x - 10, 1), z=round(zs[-1] + pitch, 1),
                               L=8.0, W=4.5, H=5.5, weight_t=18))

    # ===================================================== EXTENTS + SUMMARY
    all_x = [e["x0"] for e in P.eq] + [e["x0"] + e["L"] for e in P.eq] + [s["x"] + s["r"] for s in P.stock] + \
            [s["x0"] for s in P.structs if s["type"] == "ramp"]
    all_z = [e["z"] - e["W"] / 2 for e in P.eq] + [e["z"] + e["W"] / 2 for e in P.eq] + \
            [s["z"] - s["r"] for s in P.stock] + [s["z"] + s["r"] for s in P.stock] + [side_z - 2]
    ext = dict(x_min=round(min(all_x) - 6, 1), x_max=round(max(all_x) + 6, 1),
               z_min=round(min(all_z) - 6, 1), z_max=round(max(all_z) + 6, 1))
    ext["length_m"] = round(ext["x_max"] - ext["x_min"], 1)
    ext["width_m"] = round(ext["z_max"] - ext["z_min"], 1)
    ext["max_height_m"] = round(max(e["elev"] + e["H"] for e in P.eq) + 2, 1)
    if site_length_m and ext["length_m"] > site_length_m:
        P.warnings.append(f"Computed plant length {ext['length_m']} m exceeds site length {site_length_m} m.")
    if site_width_m and ext["width_m"] > site_width_m:
        P.warnings.append(f"Computed plant width {ext['width_m']} m exceeds site width {site_width_m} m.")

    steel_mt = _structural_mt(stages, tph)
    summary = dict(
        equipment_count=len(P.eq), belt_count=len(P.belts),
        total_belt_length_m=round(sum(b["length_m"] for b in P.belts), 1),
        connected_kw=round(kw_total, 0), mcc_kva=kva,
        equipment_weight_t=round(sum(e["weight_t"] for e in P.eq), 1),
        structural_steel_mt=steel_mt, belt_width_mm=P.belt_w,
        pile_total_cap_t=sum(s["cap_t"] for s in P.stock),
    )
    return dict(params=dict(tph=tph, stages=stages, material=material, products=prod,
                            site_length_m=site_length_m, site_width_m=site_width_m),
                schedule=sch, equipment=P.eq, belts=P.belts, structures=P.structs,
                stockpiles=P.stock, services=P.services, extents=ext, summary=summary,
                warnings=P.warnings)


def _std_kva(kva: float) -> int:
    for s in (100, 160, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600):
        if kva <= s:
            return s
    return 2000
