"""Design basis & method — step-wise explanation of how every number in a PROMAN quote package was derived.

build_method(model, quotation=None) -> dict(title, intro, sections=[{id, title, what, how[], why, kv{}, table{headers, rows}}], disclaimer)
All figures are taken from the actual plant model / quotation, so the text always matches the drawings.
"""
from __future__ import annotations


def _s(id_, title, what, how, why, kv=None, table=None):
    return dict(id=id_, title=title, what=what, how=how, why=why, kv=kv or {}, table=table)


def build_method(m: dict, q=None) -> dict:
    p, sm, fl = m["params"], m["summary"], m.get("flows", {})
    eq = {e["tag"]: e for e in m["equipment"]}
    stages = p["stages"]; tph = p["tph"]; mat = p["material"]
    S = []

    S.append(_s("inputs", "1. Inputs received",
        "The enquiry data that drives everything that follows.",
        ["Capacity, number of crushing stages, rock type and the list of required end products are taken from the quotation form.",
         "Optional inputs — site/plot size, platform elevations, machine spacings and stage-wise draw-off products — override the defaults when supplied.",
         "Anything left blank is filled from PROMAN standard practice, and is flagged as a default wherever it matters."],
        "Capacity and rock type fix the machine sizes; the product list fixes the screen decks and stockpiles; stage count fixes the flow-sheet.",
        kv={"Capacity": f"{tph} TPH", "Crushing stages": stages, "Material": mat,
            "Required products": ", ".join(p.get("products") or []) or "Standard set for this plant type",
            "Plot (L × W)": f"{p.get('site_length_m') or 'auto'} × {p.get('site_width_m') or 'auto'} m",
            "Client / Ref": f"{p.get('client_name') or '—'} / {p.get('ref_no') or '—'}"}))

    S.append(_s("flowsheet", "2. Flow-sheet and stage logic",
        f"How material travels through a {stages}-stage plant.",
        ["Primary: ROM hopper → VGF (grizzly scalps fines and dirt before the jaw) → jaw crusher.",
         "Secondary: jaw product is lifted to a surge bin feeding the cone crusher; cone product is screened.",
         ("Tertiary: oversize from the intermediate screen goes to the VSI (shaping, sand making); VSI product returns to the final screen."
          if stages >= 3 else "Two-stage plants close the circuit at the final screen: oversize returns to the cone as recycle."),
         "Each stage that makes a saleable size can be given a diverter, a draw-off belt and its own stockpile (see step 5)."],
        "Hard rock needs staged reduction: each crusher type is efficient only within a reduction ratio, and early scalping of fines protects the crushers and increases capacity.",
        kv={"Equipment count": sm["equipment_count"], "Belt conveyors": sm["belt_count"]}))

    rows = []
    for t, e in eq.items():
        rows.append([t, e["label"], e["model"], e["specs"][:110]])
    S.append(_s("equipment", "3. Machine selection",
        "How each machine size was chosen.",
        [f"Each machine is chosen from PROMAN's standard range by the throughput it must handle, with a rule per machine type:",
         "VGF — by feed rate and maximum feed size (e.g. ≤165 TPH: 1.0×4.0 m; ≤360 TPH: 1.2×5.0 m; above: 1.3×5.6 m).",
         "Jaw — by TPH band; closed-side setting (CSS) depends on rock hardness (hard rock runs a tighter 110 mm, medium 127 mm, soft 152 mm on the 42×30 jaw).",
         "Cone — by TPH band; CSS tightens by 2 mm in a 3-stage plant because the VSI needs a finer feed; above 420 TPH a twin-cone arrangement is used.",
         "VSI — by the tonnage entering the tertiary stage; screens — by deck count (number of products) and area (throughput).",
         "Rock is classed hard / medium / soft from its name (granite, basalt, quartzite = hard; limestone, dolomite = medium; gypsum, chalk = soft)."],
        "Oversizing wastes capital; undersizing loses guaranteed output. Banding by proven capacity with hardness-based CSS keeps the quote consistent with past supplies.",
        kv={"Rock hardness group": "hard" if any(k in mat.lower() for k in ("granite", "basalt", "quartz", "gabb", "dolerite")) else "medium / soft"},
        table=dict(headers=["Tag", "Machine", "Model", "Key specification"], rows=rows)))

    f = fl or {}
    mb = [["Plant feed", f.get("feed"), "Rated capacity"],
          ["VGF scalpings (fines + dirt)", f.get("vgf_fines"), "≈18% of feed — fraction below the grizzly gap"],
          ["Jaw output", f.get("jaw_out"), "Feed minus scalpings"],
          ["Stage-1 draw-off", f.get("stage1_draw"), "User-requested share of jaw output"],
          ["New feed to cone", f.get("cone_new"), "Jaw output minus draw-off"],
          ["Stage-2 draw-off", f.get("stage2_draw"), "User-requested share of cone output"],
          ["Stage-3 draw-off", f.get("stage3_draw"), "User-requested share of VSI output"],
          ["Final products", f.get("final_out"), "Balance split across end-product piles"],
          ["Recycle ratio", f.get("recycle_ratio"), "Oversize returned to crusher (25–30%)"]]
    S.append(_s("balance", "4. Indicative mass balance",
        "Tonnes per hour in every branch of the circuit.",
        ["Start at the rated feed. Remove VGF scalpings (about 18% of feed for typical quarry run-of-mine).",
         "The remainder is the jaw output. Any stage-1 draw-off is subtracted before the cone.",
         "Closed-circuit recycle (25–30% of cone throughput) is added to the cone duty but not to net output.",
         "What remains after all draw-offs is split across the final products in proportions typical for the stage count."],
        "Belts, diverters and piles are sized from the flow actually passing through them — not from the plant rating — so the drawings do not overstate small branches.",
        table=dict(headers=["Stream", "t/h", "Basis"], rows=mb)))

    so = m.get("stage_outputs", [])
    S.append(_s("outputs", "5. Stage-wise outputs: sizes, use and stockpiles",
        "Why different crushers produce different saleable products, and how they are shown.",
        ["Each crusher produces a product whose top size is set by its CSS: VGF scalpings (grizzly gap), jaw-run (about 1.3–1.6 × CSS), cone-run (about 1.3 × CSS), VSI-run (cubical, finer).",
         "A flop-gate diverter is placed on the belt after the stage; the draw-off belt carries the diverted tonnage to its own stockpile.",
         "Each product is assigned a typical end use (e.g. GSB, WMM — MoRTH Sections 400/406) so the customer sees what it can be sold as.",
         "Pile height and base radius follow the tonnage (taller for larger flow, capped at 10 m); piles are spaced so they do not overlap and belts never cross foreign piles."],
        "Quarries sell material at several stages; showing each draw-off with size, tonnage and use makes the plant a sales tool, not only a crushing line. Sizes are rule-of-thumb and must be confirmed with a sieve analysis.",
        table=dict(headers=["Stage", "Product", "Size", "Use", "t/h", "% feed", "Belt", "Pile"],
                   rows=[[r["stage"] or "Final", r["name"], r["size"], r["use"], r["flow_tph"], r["share_pct"], r["belt"], r["pile"]] for r in so])))

    S.append(_s("layout", "6. Layout and geometry",
        "How machines, belts and piles are positioned in 3D.",
        ["Axes: x = direction of flow, y = elevation, z = lateral. Machines sit on platforms at the elevation their gravity feed needs (e.g. cone above its discharge belt).",
         "Footprints come from PROMAN's equipment drawings library; clearances and walkways are added around each machine.",
         "Each belt is a straight run between a discharge point and the next feed point. Length is chosen so the incline stays within 18° (design) — steeper lifts get a longer run.",
         "Stockpiles go at the plant end and at draw-off points, with a pitch of two pile radii plus 1.5 m. Services (MCC, water tank, dust system) go to the opposite side.",
         "An automatic check confirms there is no pile/pile overlap, no pile on equipment, no belt crossing a foreign pile and no belt above its limit."],
        "Gravity flow minimises transfer equipment and power; the incline limit stops material rolling back; clearance rules keep loaders and maintenance access open.",
        kv={"Plant footprint (L × W)": f"{m['extents']['length_m']} × {m['extents']['width_m']} m",
            "Total belt length": f"{sm['total_belt_length_m']} m", "Belt width (main)": f"{sm['belt_width_mm']} mm",
            "Stockpile capacity": f"{sm['pile_total_cap_t']} t"}))

    S.append(_s("belts", "7. Belt conveyor design",
        "How width, speed, drive and idlers are derived for each belt.",
        ["Width: from the belt's flow × 1.15 (design margin) — wider for larger flows, down to a 500 mm minimum on product/draw-off belts.",
         "Speed: 1.6 m/s up to 650 mm, 2.0 m/s up to 900 mm, 2.5 m/s above.",
         "Drive power: kW = [flow × (lift + 0.035 × length) × 0.00272 ÷ 0.85] × 1.25 + 1.5, rounded up to the next standard motor (5.5 … 132 kW).",
         "Idlers: carry idlers every 1.2 m, return idlers every 3.0 m; trestles at intervals along the run; total belt length = two strands plus drive and tail allowance."],
        "These are the standard textbook power and capacity relationships with PROMAN's margins; they ensure every drive is a stock motor size and every belt carries its duty at the stated speed.",
        table=dict(headers=["Belt", "Duty", "Len m", "Incl °", "Width", "t/h flow", "kW"],
                   rows=[[b["id"], b["purpose"][:48], b["length_m"], b["incline_deg"], b["width_mm"], b.get("flow_tph"), b["drive_kw"]] for b in m["belts"]])))

    S.append(_s("power", "8. Power, structure and services",
        "Connected load, MCC size and structural steel.",
        ["Machine motors come from PROMAN's standard drive list; belt motors from step 7; actuators and services are added.",
         "MCC / transformer is sized from the connected load with diversity and starting allowance.",
         "Structural steel: columns, beams, bracing, grating, stairs and chutes are computed from platform area and height, and priced per tonne."],
        "Electrical and structural quantities are designed bottom-up from the geometry, so changing the layout changes the quote realistically.",
        kv={"Connected load": f"{sm['connected_kw']:.0f} kW", "MCC / transformer": f"{sm['mcc_kva']} kVA",
            "Machine weight": f"{sm['equipment_weight_t']} t", "Structural steel (quotation)": f"{sm['structural_steel_mt']} MT"}))

    if q is not None:
        try:
            kv = {"A. Primary machines": f"₹ {q.sub_a_list():,.2f} L",
                  "B. Conveyors + chutes": f"₹ {q.sub_b_total_list():,.2f} L",
                  "C. Structural": f"₹ {q.sub_c_structural_list:,.2f} L",
                  "D. Electrical": f"₹ {q.sub_d_list:,.2f} L",
                  "Erection": f"₹ {q.erection:,.2f} L",
                  "Total (excl. taxes)": f"₹ {q.grand_total_list():,.2f} L"}
        except Exception:
            kv = {}
        S.append(_s("cost", "9. Pricing build-up",
            "How the quoted price is assembled.",
            ["Machines are priced from PROMAN's rate card (list basis; commercial discounts are applied in the offer, not shown here).",
             "Conveyors are priced per metre by belt width and length, plus chutes and supports.",
             "Structural steel and sheet metal are priced per tonne from the calculated tonnage; electrical is a package by plant type; erection is a fixed lump sum by plant type.",
             "Stage-wise draw-off belts are included; diverters are not priced separately."],
            "Each block can be traced to a rate-card line, so the price is explainable line by line and updates automatically when rates change.",
            kv=kv))

    S.append(_s("assump", "10. Assumptions and limits",
        "What this package does and does not claim.",
        ["Mass balance and product sizes are indicative rules of thumb, not guarantees; final gradation depends on rock, feed gradation and CSS.",
         "3D layout, GA drawings and datasheets are preliminary until PROMAN's engineering confirms them for the site.",
         "Quantities exclude civil works, power-supply infrastructure and statutory approvals unless stated in the offer.",
         "Items flagged as defaults should be confirmed with the customer."],
        "Stating limits upfront avoids misunderstanding and sets the right expectations for the detailed-engineering stage."))
    return dict(title="Design basis & method", sections=S, warnings=m.get("warnings", []),
                intro=f"{tph} TPH, {stages}-stage {mat.lower()} crushing & screening plant — how this design and quotation were prepared.",
                disclaimer="PRELIMINARY — indicative figures for proposal purposes.")
