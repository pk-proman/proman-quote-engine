"""
PROMAN Quote Engine - plant variants beyond the standard 2/3-stage plant.

Added after reviewing the Sales Orders of 20 delivered projects:
  msand       M-sand / tertiary unit  (hopper -> feeder(s) -> VSI -> screen [-> WSG])
  cone_addon  Cone crusher package (retro-fit / add-on to an existing plant)
  vsi_only    VSI package (feeder + VSI, optionally belts/structure)
  sizer       Sizer package
  wash        Sand washing (WSG) package

All PRICES come from rate_card.py only.  Where no price exists the line is added
with an empty price and a visible flag, so nothing is silently invented.
Quantities of belts, steel, electrical and erection use the same rate-card
factors as the standard plant (flagged where there is no rate-card basis).
"""
from __future__ import annotations
from typing import Optional
import rate_card as rc

try:
    from engine import (Quotation, LineItem, ConveyorSpec, _conveyor_width,
                        _conveyor_hp, _chutes_and_supports_cost)
except ImportError:  # package-style import
    from .engine import (Quotation, LineItem, ConveyorSpec, _conveyor_width,
                         _conveyor_hp, _chutes_and_supports_cost)

PLANT_TYPES = {
    "full":       "Full plant (2 / 3-stage)",
    "msand":      "M-sand / tertiary unit",
    "cone_addon": "Cone crusher package / retro-fit",
    "vsi_only":   "VSI package",
    "sizer":      "Sizer package",
    "wash":       "Sand washing (WSG) package",
}

_SCREEN_SIZES = ["1200x4000", "1800x5000", "2000x5000", "2000x6000",
                 "2000x7000", "2100x7300", "2400x8100"]
_FEEDER_ORDER = ["50-90", "70-120", "100-160", "120-180", "100-300"]


# ------------------------------------------------------------------ selection
def select_vsi_key(spec) -> str:
    if spec.vsi_model:
        return spec.vsi_model
    t = spec.tph / max(1, spec.n_vsi * spec.lines)
    if t <= 80:   return "100"
    if t <= 150:  return "200"
    if t <= 250:  return "1530" if spec.vsi_lube == "oil" else ("300_5P" if spec.vsi_ports == 5 else "300_4P")
    if t <= 380:  return "4060_2x200"
    if t <= 500:  return "4060_2x250"
    if t <= 600:  return "5080_2x300"
    return "5080_2x400"


def vsi_label(key: str) -> str:
    if key == "300_4P": return "VSI-300 (4-Port)"
    if key == "300_5P": return "VSI-300 (5-Port)"
    return f"VSI-{key}"


def select_feeder_key(spec, per_line_tph: float, n: int) -> str:
    if spec.feeder_key:
        return spec.feeder_key
    need = per_line_tph / max(1, n)
    for k in _FEEDER_ORDER:
        if need <= rc.MVF[k]["tph_range"][1]:
            return k
    return "100-300"


def auto_feeder_count(per_line_tph: float) -> int:
    """One feeder up to 300 TPH per line (as on delivered M-sand units), two above."""
    return 1 if per_line_tph <= 300 else 2


def select_screen_key(spec, per_line_tph: float) -> str:
    if spec.screen_key:
        return spec.screen_key
    n_prod = len(spec.products) if spec.products else 4
    decks = spec.screen_decks or (3 if n_prod <= 3 else 4)
    need = per_line_tph / max(1, spec.n_screens)
    for sz in _SCREEN_SIZES:
        k = f"{sz}_{decks}d"
        if k in rc.SCREEN and rc.SCREEN[k]["tph_cap"] >= need:
            return k
    return f"2400x8100_{3 if decks > 3 else decks}d"


def select_cone_key(spec, per_line_tph: float) -> Optional[str]:
    if spec.cone_model:
        return spec.cone_model
    for k, v in rc.CONE.items():
        if per_line_tph <= v["tph_range"][1] and per_line_tph >= v["tph_range"][0] * 0.8:
            return k
    return "5010" if per_line_tph > 260 else "3506"


# ------------------------------------------------------------------ helpers
def _scaled(v, n):
    return None if v is None else round(v * n, 2)


def _add(q, sl, desc, qty, hp_each, lp, bp, flags=()):
    li = LineItem(str(sl), desc, qty, round(hp_each * qty, 1), _scaled(lp, qty), _scaled(bp, qty))
    if lp is None:
        q.warnings.append(f"{desc}: no price in rate card - Sales to confirm")
        li.flags.append("No rate-card price")
    else:
        for f in flags:
            if f:
                li.flags.append(f); q.warnings.append(f)
    q.sub_a_items.append(li)
    return sl + 1


def _starter_delta(spec, vsi: dict, q):
    """Electrical delta (list, best) for the chosen VSI starter versus soft starter."""
    kind = spec.starter
    if kind == "soft" or not vsi:
        return 0.0, 0.0
    base = vsi.get("starter_soft"); alt = vsi.get("starter_" + kind)
    if not base or not alt:
        q.warnings.append(f"Starter '{kind}' not in rate card for this VSI - soft starter assumed.")
        return 0.0, 0.0
    return alt["list"] - base["list"], alt["best"] - base["best"]


def _belt(tag, width, length, purpose):
    return ConveyorSpec(tag, width, length, _conveyor_hp(width, length), purpose)


def _len(spec, key, default):
    return float((spec.belt_lengths or {}).get(key, default))


def _steel_lakhs(items):
    t = 0.0
    for key, factor in items:
        s, m = rc.STRUCTURAL_TONNAGE[key]
        t += (s * rc.STRUCTURAL_STEEL_RATE + m * rc.SHEET_METAL_RATE) * factor
    return round(t / 1_00_000, 2)


def _scope_notes(q, spec):
    names = [("scope_belts", "Belt conveyors"), ("scope_structure", "Structural steel"),
             ("scope_electrical", "Electrical (MCC, cables)"), ("scope_erection", "Erection & commissioning")]
    out = [n for k, n in names if not getattr(spec, k)]
    if out:
        q.warnings.append("Not in PROMAN scope for this quote: " + ", ".join(out) + ".")


# ------------------------------------------------------------------ builders
def _build_msand(q, spec):
    n = spec.lines
    tph1 = spec.tph / n                       # TPH per line
    sl = 1
    vsi_key = select_vsi_key(spec)
    vsi = rc.get_vsi(vsi_key)
    nv = spec.n_vsi
    if not vsi:
        q.warnings.append(f"VSI model {vsi_key} not in rate card.")
    else:
        sl = _add(q, sl, f"REMCO {vsi_label(vsi_key)} with IP Protection", nv * n,
                  vsi["hp"], vsi.get("list"), vsi.get("best"), [vsi.get("flag")])
    # feeders
    nf = spec.n_feeders or auto_feeder_count(tph1)
    fk = select_feeder_key(spec, tph1, nf)
    f = rc.get_mvf(fk) or rc.MVF["100-300"]
    sl = _add(q, sl, f"Mechanical Vibratory Feeder MVF {fk}", nf * n, 3.4,
              f.get("list"), f.get("best"), [f.get("flag")])
    # pre-screen
    if spec.pre_screen:
        ps = rc.get_screen("1200x4000_3d")
        sl = _add(q, sl, "Vibratory Screen 1200 x 4000 3-Deck (Pre-screen)", n, ps["hp"], ps["list"], ps["best"])
    # final screen
    sk = select_screen_key(spec, tph1 * (1.0 if not spec.closed_circuit else 1.0))
    sc = rc.get_screen(sk)
    if sc:
        sl = _add(q, sl, f"Vibratory Screen {sk.replace('_', ' ').upper()}", spec.n_screens * n,
                  sc["hp"], sc["list"], sc["best"])
    else:
        q.warnings.append(f"Screen {sk} not in rate card.")
    # metal detector
    md = rc.METAL_DETECTOR
    sl = _add(q, sl, "Metal Detector", spec.n_metal_det * n, 0, md["list"], md["best"])
    # washing
    wsg_hp_item = None
    if spec.wsg_size:
        sl = _wsg_item(q, sl, spec)
    return sl, vsi, vsi_key, sk


def _wsg_item(q, sl, spec):
    w = rc.WSG.get(str(spec.wsg_size))
    cfg = (w or {}).get(spec.wsg_config)
    if not w:
        q.warnings.append(f"WSG size {spec.wsg_size} not in rate card.")
        return sl
    flag = getattr(rc, "WSG_FLAGS", {}).get(str(spec.wsg_size))
    return _add(q, sl, f"WSG-{spec.wsg_size} ({spec.wsg_config.replace('_', ' ')})",
                spec.wsg_count * spec.lines, 0, cfg["list"], cfg["best"], [flag])


def _belts_msand(spec, sk):
    tph1 = spec.tph / spec.lines
    mw, pw = _conveyor_width(tph1, "main"), _conveyor_width(tph1, "product")
    n_prod = max(2, min(len(spec.products) if spec.products else 3, 5))
    belts = [
        _belt("BC-01", mw, _len(spec, "feed", 14), "feeder_to_vsi"),
        _belt("BC-02", mw, _len(spec, "discharge", 18), "vsi_discharge_to_screen"),
    ]
    if spec.closed_circuit:
        belts.append(_belt("BC-03", mw, _len(spec, "return", 22), "screen_oversize_return_to_vsi"))
    if spec.pre_screen:
        belts.append(_belt(f"BC-{len(belts)+1:02d}", pw, _len(spec, "return", 12), "prescreen_reject"))
    for i in range(n_prod):
        belts.append(_belt(f"BC-{len(belts)+1:02d}", pw, _len(spec, "product", 14), f"product_{i+1}_to_stockpile"))
    if spec.wsg_size:
        belts.append(_belt(f"BC-{len(belts)+1:02d}", pw, _len(spec, "wsg", 10), "sand_to_wsg"))
        belts.append(_belt(f"BC-{len(belts)+1:02d}", pw, _len(spec, "wsg", 10), "wsg_sand_to_stockpile"))
    return belts


def _finish(q, spec, belts, steel_items, elec_key, elec_factor, erec_key, erec_factor, vsi=None):
    n = spec.lines
    sl = len(q.sub_a_items) + 1
    tot_hp = sum(i.hp for i in q.sub_a_items)
    if spec.scope_machines:
        q.sub_a_items.append(LineItem(str(sl), "Electrical Drive Motors for Main Equipment",
                                      1, 0, round(tot_hp * 0.033, 2), round(tot_hp * 0.033, 2)))
    if spec.scope_belts and belts:
        belts = belts * 1
        if n > 1:
            belts = [ConveyorSpec(c.tag + f"/L{l+1}", c.width_mm, c.length_m, c.hp, c.purpose)
                     for l in range(n) for c in belts]
        q.sub_b_conveyors = belts
        q.sub_b_chutes_list, q.sub_b_chutes_best = _chutes_and_supports_cost(belts)
    if spec.scope_structure and steel_items:
        v = round(_steel_lakhs(steel_items) * n, 2)
        q.sub_c_structural_list = q.sub_c_structural_best = v
        q.warnings.append("Structural steel is estimated from standard component tonnages "
                          "(no drawing-based BOM yet) - verify with Design before sending.")
    if spec.scope_electrical and elec_key:
        el, eb = rc.ELECTRICAL[elec_key]
        dl, db = _starter_delta(spec, vsi, q)
        q.sub_d_list = round(el * elec_factor * n + dl, 2)
        q.sub_d_best = round(eb * elec_factor * n + db, 2)
        q.warnings.append(f"Electrical estimated as {int(elec_factor*100)}% of the standard panel "
                          f"'{elec_key}' - no direct rate-card basis for this plant type; verify.")
    if spec.scope_erection and erec_key:
        q.erection = round(rc.ERECTION[erec_key] * erec_factor * n, 2)
        q.warnings.append(f"Erection estimated as {int(erec_factor*100)}% of '{erec_key}' flat rate; verify.")
    if n > 1:
        q.warnings.append(f"{n} identical lines: machines, belts, steel, electrical and erection scaled x{n}.")
    if spec.scope_survey:
        q.warnings.append("Contour survey / total-station marking requested: no rate-card price - Sales to confirm.")
    if spec.scope_spares:
        q.warnings.append("Spares & wear-parts package requested: no rate-card price - Sales to confirm.")
    _scope_notes(q, spec)


def _norm(x):
    return "".join(ch for ch in str(x).lower() if ch.isalnum() or ch in "_-x")


def _match(raw, table, strip=()):
    """Return the table key matching raw text (case / prefix / spacing tolerant), else None."""
    if raw is None or str(raw).strip() == "":
        return None
    r = str(raw).strip()
    if r in table:
        return r
    n = _norm(r)
    for pre in strip:
        n = n.replace(pre, "")
    n = n.strip("-_")
    for k in table:
        if _norm(k) == n or _norm(k).replace("-", "") == n.replace("-", ""):
            return k
    return None


def _sanitise(spec, q):
    """Validate user-typed model overrides; fall back to auto-selection with a warning."""
    checks = [
        ("vsi_model",  rc.VSI,    ("vsi", "remco", "remco")),
        ("screen_key", rc.SCREEN, ("screen",)),
        ("cone_model", rc.CONE,   ("procone", "cone")),
        ("feeder_key", rc.MVF,    ("mvf", "feeder")),
    ]
    for attr, table, strip in checks:
        raw = getattr(spec, attr, None)
        if raw in (None, ""):
            setattr(spec, attr, None); continue
        k = _match(raw, table, strip)
        if k is None:
            q.warnings.append(f"'{raw}' is not a known {attr.replace('_', ' ')} - auto-selected instead. "
                              f"Valid: {', '.join(table.keys())}")
            setattr(spec, attr, None)
        else:
            setattr(spec, attr, k)
    if spec.wsg_size and str(spec.wsg_size) not in rc.WSG:
        q.warnings.append(f"WSG size '{spec.wsg_size}' not in rate card (valid: {', '.join(rc.WSG)}) - WSG omitted.")
        spec.wsg_size = None
    if spec.wsg_config not in ("bare", "with_hopper_conv", "with_thickener"):
        spec.wsg_config = "bare"


def build_variant_quotation(spec) -> Quotation:
    q = Quotation(spec=spec)
    _sanitise(spec, q)
    pt = spec.plant_type
    if pt == "msand":
        sl, vsi, vsi_key, sk = _build_msand(q, spec)
        belts = _belts_msand(spec, sk)
        steel = [("surge_hopper_30t_for_vsi", 1.5 if spec.surge_bin_t > 30 else 1.0),
                 ("screen_frame_zframe_walkway_stairs", spec.n_screens),
                 ("vsi_chutes_guards_misc", spec.n_vsi)]
        if spec.pre_screen:
            steel.append(("screen_frame_zframe_walkway_stairs", 0.5))
        if spec.wsg_size:
            steel.append(("transfer_tower_product_chutes", 1))
        ekey = {"100": "3stage_vsi300_soft", "200": "3stage_vsi300_soft", "300_4P": "3stage_vsi300_soft",
                "300_5P": "3stage_vsi300_soft", "1530": "3stage_vsi300_soft",
                "4060_2x200": "3stage_vsi4060_soft", "4060_2x250": "3stage_vsi4060_soft"}.get(vsi_key, "3stage_vsi5080_soft")
        _finish(q, spec, belts, steel, ekey, 0.55, "3stage", 0.4, vsi)
    elif pt == "cone_addon":
        sl = 1
        tph1 = spec.tph / spec.lines
        ck = select_cone_key(spec, tph1); c = rc.get_cone(ck) or rc.get_cone("5010")
        sl = _add(q, sl, f"PROcone-{ck} with Sub-Base Frame", spec.lines, c["hp"] + c.get("aux_hp", 0), c["list"], c["best"])
        nf = spec.n_feeders or 1; fk = select_feeder_key(spec, tph1, nf); f = rc.get_mvf(fk) or rc.MVF["100-300"]
        sl = _add(q, sl, f"Mechanical Vibratory Feeder MVF {fk}", nf * spec.lines, 3.4, f.get("list"), f.get("best"), [f.get("flag")])
        if spec.screen_key:
            s = rc.get_screen(spec.screen_key)
            if s:
                sl = _add(q, sl, f"Vibratory Screen {spec.screen_key.replace('_', ' ').upper()}", spec.lines, s["hp"], s["list"], s["best"])
        md = rc.METAL_DETECTOR
        sl = _add(q, sl, "Metal Detector", spec.n_metal_det * spec.lines, 0, md["list"], md["best"])
        mw = _conveyor_width(tph1, "main")
        belts = [_belt("BC-01", mw, _len(spec, "feed", 14), "feeder_to_cone"),
                 _belt("BC-02", mw, _len(spec, "discharge", 16), "cone_discharge")]
        steel = [("cone_frame_walkway_stairs", 1), ("surge_hopper_30t_for_cone", 1)]
        _finish(q, spec, belts, steel, "2stage_cone_soft", 0.5, "2stage_stationary", 0.3)
    elif pt == "vsi_only":
        sl = 1
        tph1 = spec.tph / spec.lines
        vsi_key = select_vsi_key(spec); vsi = rc.get_vsi(vsi_key)
        if vsi:
            sl = _add(q, sl, f"REMCO {vsi_label(vsi_key)} with IP Protection", spec.n_vsi * spec.lines,
                      vsi["hp"], vsi.get("list"), vsi.get("best"), [vsi.get("flag")])
        else:
            q.warnings.append(f"VSI {vsi_key} not in rate card.")
        nf = spec.n_feeders or 1; fk = select_feeder_key(spec, tph1, nf); f = rc.get_mvf(fk) or rc.MVF["100-300"]
        sl = _add(q, sl, f"Mechanical Vibratory Feeder MVF {fk}", nf * spec.lines, 3.4, f.get("list"), f.get("best"), [f.get("flag")])
        mw = _conveyor_width(tph1, "main")
        belts = [_belt("BC-01", mw, _len(spec, "feed", 14), "feeder_to_vsi"),
                 _belt("BC-02", mw, _len(spec, "discharge", 18), "vsi_discharge")]
        steel = [("surge_hopper_30t_for_vsi", 1), ("vsi_chutes_guards_misc", spec.n_vsi)]
        _finish(q, spec, belts, steel, "3stage_vsi300_soft", 0.3, "3stage", 0.25, vsi)
    elif pt == "sizer":
        sl = 1
        z = rc.get_sizer(spec.sizer_model) or {"hp": None, "list": None, "best": None,
                                             "flag": f"Sizer {spec.sizer_model}: not in rate card"}
        sl = _add(q, sl, f"PRO Sizer {spec.sizer_model}", spec.lines, z.get("hp") or 0, z["list"], z["best"], [z.get("flag")])
        nf = spec.n_feeders or 1; fk = select_feeder_key(spec, spec.tph / spec.lines, nf); f = rc.get_mvf(fk) or rc.MVF["100-300"]
        sl = _add(q, sl, f"Mechanical Vibratory Feeder MVF {fk}", nf * spec.lines, 3.4, f.get("list"), f.get("best"), [f.get("flag")])
        mw = _conveyor_width(spec.tph / spec.lines, "main")
        belts = [_belt("BC-01", mw, _len(spec, "feed", 12), "feeder_to_sizer"),
                 _belt("BC-02", mw, _len(spec, "discharge", 15), "sizer_discharge")]
        _finish(q, spec, belts, [("surge_hopper_30t_for_cone", 1)], "2stage_cone_soft", 0.3, "2stage_stationary", 0.25)
        q.warnings.append("Sizer plant: electrical and structure are placeholders - no rate-card basis.")
    elif pt == "wash":
        sl = 1
        if not spec.wsg_size:
            q.warnings.append("Washing package needs a WSG size (40 / 70 / 120 / 170).")
        else:
            sl = _wsg_item(q, sl, spec)
        nf = spec.n_feeders or 1; fk = select_feeder_key(spec, spec.tph / spec.lines, nf); f = rc.get_mvf(fk) or rc.MVF["100-300"]
        sl = _add(q, sl, f"Mechanical Vibratory Feeder MVF {fk}", nf * spec.lines, 3.4, f.get("list"), f.get("best"), [f.get("flag")])
        pw = _conveyor_width(spec.tph / spec.lines, "product")
        belts = [_belt("BC-01", pw, _len(spec, "feed", 12), "feeder_to_wsg"),
                 _belt("BC-02", pw, _len(spec, "wsg", 12), "wsg_sand_to_stockpile")]
        _finish(q, spec, belts, [("transfer_tower_product_chutes", 1)], "2stage_cone_soft", 0.2, "2stage_stationary", 0.25)
        q.warnings.append("Washing package: electrical and structure are placeholders - no rate-card basis.")
    else:
        q.warnings.append(f"Unknown plant type '{pt}'.")
    return q
