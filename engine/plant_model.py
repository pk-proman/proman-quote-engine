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
import re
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


# ------------------------------------------------- stage-output knowledge base
# Every crushing stage produces its own material.  Sizes are CSS-derived rules of
# thumb (a crusher product contains material around the CSS, some larger, most
# smaller) — indicative only, confirm with a sieve analysis of the actual rock.
#   Stage 1  VGF grizzly undersize  : bypasses the jaw (PROMAN PFDs: GSB / quarry-fines belt)
#   Stage 1  jaw run                : top size ~1.5 x CSS  (crusher-run, haul-road, GSB/WMM stock)
#   Stage 2  cone run               : top size ~1.4 x CSS  (cone-run for WMM / base courses)
#   Stage 3  VSI run                : shaped, top size = first screen cut (shaped aggregate / M-sand)
_USE = [("gsb", "Granular sub-base (MoRTH Sec. 400)"), ("wmm", "Wet-mix macadam (MoRTH Sec. 406)"),
        ("ballast", "Railway ballast"), ("sand", "Fine aggregate / M-sand"), ("dust", "Crusher dust / filler"),
        ("fines", "Quarry fines / fill"), ("chip", "Chips - bituminous / surfacing")]
_USE_DEFAULT = {"vgf": "Quarry fines / GSB feed / fill (may carry clay & dirt)",
                "jaw": "Crusher-run - haul road, sub-base & fill; GSB/WMM stock",
                "cone": "Cone-run - base courses, WMM blending stock",
                "vsi": "Shaped aggregate / M-sand feed stock", "final": "Screened product"}


def _use_for(name: str, key: str) -> str:
    n = name.lower()
    for k, v in _USE:
        if k in n:
            return v
    return _USE_DEFAULT[key]


def _r5(x: float) -> int:
    return int(round(x / 5.0) * 5)


def _share_parse(lst, default):
    """['GSB 0-63mm @20', 'Cone run'] -> [{name, share%}]   (total capped at 60%)."""
    out = []
    for raw in (lst or []):
        t = str(raw).strip()
        if not t:
            continue
        m_ = re.search(r"@\s*(\d+(?:\.\d+)?)\s*%?\s*$", t)
        out.append(dict(name=(t[:m_.start()].strip() if m_ else t), share=float(m_.group(1)) if m_ else float(default)))
    tot = sum(o["share"] for o in out)
    if tot > 60:
        for o in out:
            o["share"] *= 60.0 / tot
    return out


def _pile_dims(flow: float):
    h = max(4.5, min(10.0, 4.0 + 0.45 * math.sqrt(max(flow, 1.0))))
    return round(h, 1), round(h * 1.15, 1)


def _final_fractions(n: int, stages: int):
    base = {2: [.31, .28, .18, .16], 3: [.24, .17, .16, .30]}.get(min(max(stages, 2), 3))
    if base and n == 4:
        t = sum(base)
        return [b / t for b in base]
    return [1.0 / n] * n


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
    def add_belt(self, purpose, a, b, frm, to, width=None, kind="process", flow=None):
        flow = float(flow if flow is not None else self.p["tph"])
        if not width:
            width = max(500, _belt_width_mm(flow * 1.2) - 100) if kind in ("product", "draw-off") else _belt_width_mm(flow * 1.15)
        dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        horiz = math.hypot(dx, dz)
        length = math.hypot(horiz, dy)
        incline = math.degrees(math.atan2(dy, horiz)) if horiz > 0 else 0
        lift = max(dy, 0)
        speed = _belt_speed(width)
        kw = (flow * (lift + 0.035 * length) * 0.00272 / 0.85) * 1.25 + 1.5
        kw = _std_motor(kw)
        if abs(incline) > MAX_INCLINE_DEG + 0.5:
            self.warnings.append(f"Belt {purpose}: incline {incline:.1f}° exceeds {MAX_INCLINE_DEG}° — increase run length")
        n_idlers_c = max(2, int(length / 1.2))
        n_idlers_r = max(2, int(length / 3.0))
        b_ = dict(id=f"BC-{len(self.belts) + 1:02d}", purpose=purpose, frm=frm, to=to,
                  start=[round(v, 2) for v in a], end=[round(v, 2) for v in b],
                  length_m=round(length, 1), horiz_m=round(horiz, 1), lift_m=round(dy, 1),
                  incline_deg=round(incline, 1), width_mm=width, speed_mps=speed,
                  capacity_tph=round(flow * 1.15), flow_tph=round(flow, 1), drive_kw=kw,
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
    stage_outputs: dict | None = None,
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

    # ---- stage outputs + indicative mass balance (t/h)
    so = {str(k).replace("stage", ""): v for k, v in (stage_outputs or {}).items()}
    so1 = _share_parse(so.get("1"), 15) if stages >= 2 else []
    so2 = _share_parse(so.get("2"), 12) if stages >= 2 else []
    so3 = _share_parse(so.get("3"), 12) if stages >= 3 else []
    F = float(tph)
    vgf_fines = round(F * 0.18, 1)                       # PFDs: jaw product ~82% of VGF feed
    jaw_out = F - vgf_fines
    f_s1 = [jaw_out * o["share"] / 100 for o in so1]
    cone_new = jaw_out - sum(f_s1)
    f_s2 = [cone_new * o["share"] / 100 for o in so2]
    after2 = cone_new - sum(f_s2)
    f_s3 = [after2 * o["share"] / 100 for o in so3]
    final_out = after2 - sum(f_s3)
    rr = 0.25 if stages <= 2 else 0.30                   # closed-circuit recycle ratio
    flows = dict(feed=F, vgf_fines=vgf_fines, jaw_out=round(jaw_out, 1), stage1_draw=round(sum(f_s1), 1),
                 cone_new=round(cone_new, 1), stage2_draw=round(sum(f_s2), 1), stage3_draw=round(sum(f_s3), 1),
                 final_out=round(final_out, 1), recycle_ratio=rr)
    if final_out < 0.25 * F:
        P.warnings.append(f"Stage draw-offs take {100 - final_out / F * 100:.0f}% of the feed — only {final_out:.0f} t/h reaches the final screen.")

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

    # VGF fines bypass → side pile (sized by flow; clear of the hopper; belt rise within incline limit)
    fh, fr_ = _pile_dims(vgf_fines)
    _start_y = vgf_el - 0.5
    _need_h = max(0.0, (fh + 1.2 - _start_y)) / math.tan(math.radians(14))
    fines_px = vgf["cx"] + 0.5
    fines_pz = -max(max(hop_W, jaw_fp["width_m"]) / 2 + 3 + fr_, _need_h)
    fines_z = fines_pz + 3          # kept for backwards-compatible belt end below

    # ===================================================== STAGE 2 — CONE
    def gap_for(dz, minimum):
        return max(minimum, abs(dz) / math.tan(math.radians(MAX_INCLINE_DEG - 1.5)))

    def mk_dv(id_, host, stage, n_out, host_label):
        return P.add_eq(id_, "DIVERTER", "DV", f"Stage-{stage} draw-off diverter", "Flop-gate diverter",
                        host["cx"] - 1.3, host["elev"] + host["H"], host["z"], 2.6, 2.0, 1.5, stage,
                        feed_h=1.5, disc_h=0.0, weight_t=1.2, platform=False,
                        specs=f"{max(n_out, 1)}-way flop-gate splitter above {host_label}; electric actuator; draws off stage-{stage} product",
                        motor_kw=0.55, motor_qty=1, motor_hp=0.75, motor_type="Gear-motor actuator", starter="DOL")

    stage_meta = {1: ("Stage 1 — Jaw run", "jaw"), 2: ("Stage 2 — Cone run", "cone"), 3: ("Stage 3 — VSI run", "vsi")}
    stage_out_rows: list = []

    def draw_offs(dv, outs, fl, stage, side, direction, src_key, kb_key):
        css = (sch["jaw"] if kb_key == "jaw" else (sch["cone"] or {})).get("css_mm", 0) if kb_key in ("jaw", "cone") else 0
        if kb_key == "jaw":
            size = f"0–{_r5(1.5 * css)} mm (jaw CSS {css} mm)"
        elif kb_key == "cone":
            size = f"0–{_r5(1.4 * css)} mm (cone CSS {css} mm)"
        else:
            size = f"0–{(sch['gradation']['cuts_mm'] or [20])[0]} mm shaped"
        off = 0.0
        for k, (o, f_) in enumerate(zip(outs, fl)):
            h, r = _pile_dims(f_)
            start = (dv["cx"], dv["elev"] + 0.2, dv["z"])
            drop = max(0.0, start[1] - (h + 1.2))
            need = max(26.0, drop / math.tan(math.radians(13)))
            px = dv["cx"] + direction * (off + r)
            zfloor = 24.0 if stage != 1 else max(24.0, abs(fines_pz) + fr_ + r + 3)
            pz = dv["z"] + side * max(math.sqrt(max(need ** 2 - (px - dv["cx"]) ** 2, 0.0)), zfloor)
            pid = f"SP-S{stage}{k + 1}"
            b = P.add_belt(f"Stage {stage} draw-off → {o['name']}", start, (px, h + 1.2, pz), dv["tag"], pid, kind="draw-off", flow=f_)
            P.stock.append(dict(id=pid, label=o["name"], x=round(px, 1), z=round(pz, 1), h=h, r=r,
                                vol_m3=round(math.pi * r ** 2 * h / 3), cap_t=round(math.pi * r ** 2 * h / 3 * 1.6), fines=False,
                                stage=stage, belt=b["id"], flow_tph=round(f_, 1)))
            stage_out_rows.append(dict(stage=stage, stage_label=stage_meta[stage][0], source=dv["tag"], name=o["name"], size=size,
                                       use=_use_for(o["name"], kb_key), flow_tph=round(f_, 1), share_pct=round(o["share"], 1),
                                       belt=b["id"], pile=pid))
            off += 2 * r + 3

    sp = spacings
    bin1_H = 3.0 + tph / 300
    bin1_L = 3.0 + tph / 200
    cone_top_feed = el_cone + cone_fp["height_m"] + bin1_H + (1.5 if so1 else 0)   # top of surge bin 1 (+ diverter)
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
        dv1 = mk_dv("diverter1", bin1, 1, len(so1), "cone surge bin") if so1 else None
        P.add_belt("Jaw product → " + ("Stage-1 diverter / cone surge bin" if dv1 else "Cone surge bin"), jaw_dis,
                   P.feed_pt(dv1 or bin1), jaw["tag"], (dv1 or bin1)["tag"], flow=jaw_out)
        # VGF bypass belt → fines stockpile (side)
        a = (vgf["cx"] + 0.5, vgf_el - 0.5, 0)
        vgf_belt = P.add_belt("VGF undersize bypass → fines stockpile", a, (fines_px, fh + 1.2, fines_pz),
                              vgf["tag"], "SP-F", kind="product", flow=vgf_fines)
        if dv1:
            draw_offs(dv1, so1, f_s1, 1, -1, -1, "jaw", "jaw")

    # ===================================================== STAGE 2/3 — SCREEN CHAIN
    x_cur = (cone["x0"] + cone["L"] if cone else jaw["x0"] + jaw["L"]) + 3
    prev_src = cone or jaw
    prev_pt = P.disc_pt(prev_src)

    int_scr = vsi = bin2 = mvf = None
    if stages >= 3 and sch.get("vsi") and cone:
        isc = (sch["screens"] or {}).get("intermediate")
        isc_fp = _fp("SCREEN", isc["footprint_key"], dict(length_m=4.8, width_m=1.8, height_m=1.8, weight_t=4, discharge_h=0.5))
        run = sp.get("cone_to_screen") or gap_for(el_pre + isc_fp["height_m"] + (1.5 if so2 else 0) - prev_pt[1], 12)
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
        dv2 = mk_dv("diverter2", int_scr, 2, len(so2), "intermediate screen") if so2 else None
        P.add_belt("Cone product → " + ("Stage-2 diverter / intermediate screen" if dv2 else "Intermediate screen"), prev_pt,
                   P.feed_pt(dv2 or int_scr), prev_src["tag"], (dv2 or int_scr)["tag"], flow=cone_new * (1 + rr))
        if dv2:
            draw_offs(dv2, so2, f_s2, 2, +1, -1, "cone", "cone")
        # oversize recycle → cone bin (lateral offset)
        zoff = int_scr["W"] / 2 + 2.2
        P.add_belt("Int. screen oversize recycle → Cone surge bin",
                   (int_scr["cx"] + 1, el_pre + 0.4, zoff), (bin1["cx"], bin1["elev"] + bin1["H"] + 0.3, zoff * 0.6),
                   int_scr["tag"], bin1["tag"], kind="recycle", flow=cone_new * rr)

        vsi_fp = _fp("VSI", sch["vsi"]["footprint_key"], dict(length_m=2.4, width_m=2.4, height_m=2.0, weight_t=7, discharge_h=0.3))
        bin2_H = 3.0 + tph / 350
        bin2 = P.add_eq("surge2", "BIN", "BN", "VSI Surge Bin", f"Surge Bin {int(tph/10)}T",
                        int_scr["x0"] + int_scr["L"] + 4, el_s2, 0, 2.6 + tph / 300, 2.6 + tph / 300, bin2_H, 3,
                        feed_h=bin2_H, disc_h=0.0, weight_t=round(bin2_H * 6, 1), specs=f"{int(tph/10)} T | VSI feed regulation")
        P.add_platform(bin2, pad=0.8, label="Surge bin 2 support frame")
        P.add_belt("Int. screen undersize → VSI surge bin", P.disc_pt(int_scr), P.feed_pt(bin2), int_scr["tag"], bin2["tag"], flow=after2)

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
        P.add_belt("MVF feeder → VSI", P.disc_pt(mvf), P.feed_pt(vsi), mvf["tag"], vsi["tag"], flow=after2 * 1.3)
        prev_src, prev_pt = vsi, P.disc_pt(vsi)
        x_cur = vsi["x0"] + vsi["L"] + 3

    # final screen(s)
    dv_final = bool(so2 if stages <= 2 else so3)
    run = sp.get("vsi_to_screen") or sp.get("cone_to_screen") or gap_for(el_scr + scr_fp["height_m"] + (1.5 if dv_final else 0) - prev_pt[1], 12)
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
        dvf = None
        if i == 0 and dv_final:
            st_ = 2 if stages <= 2 else 3
            dvf = mk_dv(f"diverter{st_}", s_, st_, len(so2 if st_ == 2 else so3), "final screen")
            if st_ == 2:
                draw_offs(dvf, so2, f_s2, 2, +1, -1, "cone", "cone")
            else:
                draw_offs(dvf, so3, f_s3, 3, -1, -1, "vsi", "vsi")
        feed_flow = (cone_new * (1 + rr) if stages <= 2 else after2 * 1.3) / len(scr_zs)
        P.add_belt(("Product feed → " if stages >= 3 else "Cone product → ") + ("Stage-%d diverter / final screen" % (2 if stages <= 2 else 3) if dvf else "Final screen") + (f" #{i+1}" if twin_scr else ""),
                   (prev_pt[0], prev_pt[1], prev_pt[2] + zz * 0.5), P.feed_pt(dvf or s_), prev_src["tag"], (dvf or s_)["tag"], flow=feed_flow)
    sc0 = screens[0]
    # closed-circuit oversize return
    tgt = bin2 if (bin2 and stages >= 3) else bin1
    if tgt:
        zo = sc0["W"] / 2 + 3.0 + (sc0["z"] if twin_scr else 0)
        P.add_belt("Final screen oversize recycle → " + ("VSI surge bin" if tgt is bin2 else "Cone surge bin"),
                   (sc0["cx"] + 1.2, el_scr + 0.4, zo), (tgt["cx"], tgt["elev"] + tgt["H"] + 0.3, zo * 0.5),
                   sc0["tag"], tgt["tag"], kind="recycle", flow=(cone_new * rr if stages <= 2 else after2 * 0.3))

    # ===================================================== PRODUCT BELTS + STOCKPILES
    n = len(prod)
    fr = _final_fractions(n, stages)
    pf = [final_out * x for x in fr]
    dims = [_pile_dims(f_) for f_ in pf]
    pile_h = max(d[0] for d in dims)
    pile_r = max(d[1] for d in dims)
    pitch = pile_r * 2 + 1.5                    # piles never overlap; belts to inner piles run between the outer ones
    zs = [(i - (n - 1) / 2) * pitch for i in range(n)]
    x_scr_end = sc0["x0"] + sc0["L"]
    pile_x = x_scr_end + max(16.0, pile_h * 2.0 + 6)
    if sp.get("screen_to_stock"):
        pile_x = sc0["cx"] + sp["screen_to_stock"]
    rank = sorted(range(n), key=lambda j: (-abs(zs[j]), zs[j]))
    row_of = {j: r_ // 2 for r_, j in enumerate(rank)}
    row_dx = pile_r * 0.6 + 2                                                    # outer piles nearest, inner piles furthest
    cuts_f = sch["gradation"]["cuts_mm"]
    for i, name in enumerate(prod):
        zz = zs[i]
        hi, ri = dims[i]
        px = pile_x + row_of[i] * row_dx
        src_z = sc0["z"] + (i - (n - 1) / 2) * (sc0["W"] / max(n, 1)) * 0.8
        start = (sc0["x0"] + sc0["L"] * (0.55 + 0.4 * i / max(n - 1, 1)), el_scr + 0.3, src_z)
        end = (px, hi + 1.2, zz)
        horiz = math.hypot(end[0] - start[0], end[2] - start[2])
        if (end[1] - start[1]) / max(horiz, 1) > math.tan(math.radians(MAX_INCLINE_DEG)):
            end = (end[0] + 6, end[1], end[2])
        b = P.add_belt(f"Product conveyor → {name}", start, (end[0], end[1], end[2]), sc0["tag"], f"SP-{i+1}",
                       kind="product", flow=pf[i])
        P.stock.append(dict(id=f"SP-{i+1}", label=name, x=round(px, 1), z=round(zz, 1),
                            h=hi, r=ri, vol_m3=round(math.pi * ri ** 2 * hi / 3),
                            cap_t=round(math.pi * ri ** 2 * hi / 3 * 1.6), fines=False,
                            stage="final", belt=b["id"], flow_tph=round(pf[i], 1)))
        stage_out_rows.append(dict(stage=9, stage_label="Final screen products", source=sc0["tag"], name=name,
                                   size=(f"deck {i + 1}: cut {cuts_f[i]} mm" if i < len(cuts_f) else f"deck {i + 1}"),
                                   use=_use_for(name, "final"), flow_tph=round(pf[i], 1), share_pct=round(fr[i] * 100, 1),
                                   belt=b["id"], pile=f"SP-{i+1}"))
    # fines stockpile from VGF bypass
    P.stock.append(dict(id="SP-F", label="VGF scalpings (GSB / quarry fines)", x=round(fines_px, 1), z=round(fines_pz, 1),
                        h=fh, r=fr_, vol_m3=round(math.pi * fr_ ** 2 * fh / 3),
                        cap_t=round(math.pi * fr_ ** 2 * fh / 3 * 1.6), fines=True,
                        stage=1, belt=(vgf_belt["id"] if cone else ""), flow_tph=vgf_fines))
    vgf_cut = 40 if stages <= 2 else 25
    stage_out_rows.insert(0, dict(stage=1, stage_label="Stage 1 — VGF grizzly", source=vgf["tag"], name="VGF scalpings (GSB / quarry fines)",
                                  size=f"0–{vgf_cut} mm (grizzly bar gap)", use=_use_for("fines", "vgf"), flow_tph=vgf_fines,
                                  share_pct=18.0, belt=(vgf_belt["id"] if cone else ""), pile="SP-F"))
    stage_out_rows.sort(key=lambda r_: (r_["stage"], r_["pile"]))

    # ===================================================== SERVICES / AUXILIARIES
    xs = [e["x0"] for e in P.eq] + [e["x0"] + e["L"] for e in P.eq]
    mid_x = (min(xs) + max(xs)) / 2
    side_z = (max(e["W"] for e in P.eq) / 2 + 9)       # services sit on the +z side, clear of draw-off piles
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
            [s["z"] - s["r"] for s in P.stock] + [s["z"] + s["r"] for s in P.stock] + [side_z + 2]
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
        stage_output_count=len(stage_out_rows), final_out_tph=round(final_out, 1),
    )
    return dict(params=dict(tph=tph, stages=stages, material=material, products=prod,
                            site_length_m=site_length_m, site_width_m=site_width_m),
                schedule=sch, equipment=P.eq, belts=P.belts, structures=P.structs,
                stockpiles=P.stock, services=P.services, extents=ext, summary=summary,
                stage_outputs=stage_out_rows, flows=flows, warnings=P.warnings)


def _std_kva(kva: float) -> int:
    for s in (100, 160, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600):
        if kva <= s:
            return s
    return 2000
