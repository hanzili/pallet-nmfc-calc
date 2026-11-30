#!/usr/bin/env python3
"""pallet_nmfc.py — Zero-dependency freight density, NMFC class, CBM & palletization CLI.

Computes:
  - PCF (lbs/ft³) freight density and 18-tier NMFC density-based LTL Freight Class (50–500)
  - Cubic meters (CBM), cubic feet (ft³), Air chargeable weight (IATA 1:167 / courier 1:200),
    and Ocean LCL chargeable weight (W/M: 1 CBM = 1,000 kg)
  - Optimal Ti×Hi pallet stacking on 48×40 GMA and EUR-1 (1200×800mm) pallets, evaluating
    lengthwise, crosswise, and 2-zone mixed/pinwheel layer layouts
  - Full palletized shipment PCF, Freight Class, total pallets, and area/volume utilization

Supports single-SKU CLI arguments or batch shipment CSV manifests, outputting Markdown or JSON.

Need interactive 3D palletization, container load planning (20'/40'/40'HC), and PDF packing lists?
Visit FreightPack: https://pallet.hanzilla.co
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple


IN_TO_CM = 2.54
CM_TO_IN = 1.0 / IN_TO_CM
LB_TO_KG = 0.45359237
KG_TO_LB = 1.0 / LB_TO_KG
CUFT_TO_CBM = 0.028316846592

# Classic 18-tier NMFC density-based LTL Freight Class schedule: (min_pcf_inclusive, freight_class)
NMFC_18_TIERS: Tuple[Tuple[float, str], ...] = (
    (50.0, "50"),
    (35.0, "55"),
    (30.0, "60"),
    (22.5, "65"),
    (15.0, "70"),
    (13.5, "77.5"),
    (12.0, "85"),
    (10.5, "92.5"),
    (9.0, "100"),
    (8.0, "110"),
    (7.0, "125"),
    (6.0, "150"),
    (5.0, "175"),
    (4.0, "200"),
    (3.0, "250"),
    (2.0, "300"),
    (1.0, "400"),
    (0.0, "500"),
)


@dataclass(frozen=True)
class PalletSpec:
    code: str
    name: str
    length_in: float
    width_in: float
    deck_height_in: float
    tare_weight_lb: float
    default_max_height_in: float
    default_max_payload_lb: float


PALLET_SPECS: Dict[str, PalletSpec] = {
    "GMA": PalletSpec(
        code="GMA",
        name="North America GMA (48×40 in)",
        length_in=48.0,
        width_in=40.0,
        deck_height_in=5.5,
        tare_weight_lb=45.0,
        default_max_height_in=72.0,
        default_max_payload_lb=2500.0,
    ),
    "EUR-1": PalletSpec(
        code="EUR-1",
        name="European EPAL EUR-1 (1200×800 mm)",
        length_in=120.0 * CM_TO_IN,
        width_in=80.0 * CM_TO_IN,
        deck_height_in=14.4 * CM_TO_IN,
        tare_weight_lb=25.0 * KG_TO_LB,
        default_max_height_in=72.0,
        default_max_payload_lb=1500.0 * KG_TO_LB,
    ),
}


@dataclass
class CartonInput:
    sku: str
    description: str
    length_in: float
    width_in: float
    height_in: float
    weight_lb: float
    qty: int = 1


@dataclass
class PalletPlan:
    pallet_code: str
    pallet_name: str
    ti: int
    hi: int
    orientation: str
    cartons_per_pallet: int
    weight_limited: bool
    area_utilization_pct: float
    volume_utilization_pct: float
    full_pallet_height_in: float
    full_pallet_gross_weight_lb: float
    full_pallet_pcf: float
    full_pallet_freight_class: str
    pallets_required: int


@dataclass
class FreightAnalysis:
    sku: str
    description: str
    qty: int
    length_in: float
    width_in: float
    height_in: float
    weight_lb: float
    length_cm: float
    width_cm: float
    height_cm: float
    weight_kg: float
    unit_cuft: float
    unit_cbm: float
    total_cuft: float
    total_cbm: float
    total_weight_lb: float
    total_weight_kg: float
    pcf: float
    freight_class: str
    air_divisor: float
    air_volumetric_weight_kg: float
    air_chargeable_weight_kg: float
    air_chargeable_weight_lb: float
    ocean_wm_ton: float
    ocean_chargeable_weight_kg: float
    pallet_plans: List[PalletPlan]


def _r(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def nmfc_class_from_pcf(pcf: float) -> str:
    """Return the 18-tier NMFC density-based Freight Class (50–500) for a given PCF."""
    if pcf <= 0:
        raise ValueError("PCF density must be positive.")
    for threshold, freight_class in NMFC_18_TIERS:
        if pcf >= threshold:
            return freight_class
    return "500"


def compute_optimal_ti(
    pallet_l: float, pallet_w: float, carton_l: float, carton_w: float
) -> Tuple[int, str]:
    """Compute maximum cartons per layer (Ti) on a pallet footprint.

    Evaluates:
      1. Uniform lengthwise (carton L along pallet L)
      2. Uniform crosswise (carton W along pallet L)
      3. Mixed 2-zone splits along pallet length or pallet width (pinwheel / combination)
    """
    if carton_l <= 0 or carton_w <= 0:
        raise ValueError("Carton length and width must be positive.")

    eps = 1e-9
    lw = math.floor((pallet_l + eps) / carton_l) * math.floor((pallet_w + eps) / carton_w)
    cw = math.floor((pallet_l + eps) / carton_w) * math.floor((pallet_w + eps) / carton_l)

    best_ti = lw
    best_mode = "lengthwise"
    if cw > best_ti:
        best_ti = cw
        best_mode = "crosswise"

    # Split along pallet length: k strips of carton_l, remainder filled with carton_w strips
    max_k_l = math.floor((pallet_l + eps) / carton_l)
    for k in range(1, max_k_l + 1):
        rem_l = pallet_l - k * carton_l
        if rem_l + eps < carton_w:
            continue
        zone_a = k * math.floor((pallet_w + eps) / carton_w)
        zone_b = math.floor((rem_l + eps) / carton_w) * math.floor((pallet_w + eps) / carton_l)
        if zone_a + zone_b > best_ti:
            best_ti = zone_a + zone_b
            best_mode = "mixed-length-split"

    # Split along pallet width: k strips of carton_w, remainder filled with carton_l strips
    max_k_w = math.floor((pallet_w + eps) / carton_w)
    for k in range(1, max_k_w + 1):
        rem_w = pallet_w - k * carton_w
        if rem_w + eps < carton_l:
            continue
        zone_a = k * math.floor((pallet_l + eps) / carton_l)
        zone_b = math.floor((rem_w + eps) / carton_l) * math.floor((pallet_l + eps) / carton_w)
        if zone_a + zone_b > best_ti:
            best_ti = zone_a + zone_b
            best_mode = "mixed-width-split"

    return best_ti, best_mode


def compute_pallet_plan(
    carton: CartonInput,
    spec: PalletSpec,
    max_height_in: Optional[float] = None,
    max_payload_lb: Optional[float] = None,
    overhang_in: float = 0.0,
) -> PalletPlan:
    eff_l = spec.length_in + 2.0 * overhang_in
    eff_w = spec.width_in + 2.0 * overhang_in
    max_h = max_height_in if max_height_in is not None else spec.default_max_height_in
    max_w = max_payload_lb if max_payload_lb is not None else spec.default_max_payload_lb

    ti, orientation = compute_optimal_ti(eff_l, eff_w, carton.length_in, carton.width_in)
    usable_height = max(0.0, max_h - spec.deck_height_in)
    hi_by_height = math.floor((usable_height + 1e-9) / carton.height_in) if ti > 0 else 0

    max_by_weight = math.floor((max_w + 1e-9) / carton.weight_lb) if carton.weight_lb > 0 else 0
    raw_capacity = ti * hi_by_height

    if raw_capacity == 0 or max_by_weight == 0:
        return PalletPlan(
            pallet_code=spec.code,
            pallet_name=spec.name,
            ti=ti,
            hi=0,
            orientation="oversize" if ti == 0 else orientation,
            cartons_per_pallet=0,
            weight_limited=(raw_capacity > 0 and max_by_weight == 0),
            area_utilization_pct=0.0,
            volume_utilization_pct=0.0,
            full_pallet_height_in=_r(spec.deck_height_in, 2),
            full_pallet_gross_weight_lb=_r(spec.tare_weight_lb, 2),
            full_pallet_pcf=0.0,
            full_pallet_freight_class="N/A",
            pallets_required=0,
        )

    weight_limited = max_by_weight < raw_capacity
    cartons_per_pallet = min(raw_capacity, max_by_weight)
    eff_hi = math.ceil(cartons_per_pallet / ti)

    pallet_area = spec.length_in * spec.width_in
    area_util = min(100.0, (ti * carton.length_in * carton.width_in / pallet_area) * 100.0)

    full_height = spec.deck_height_in + eff_hi * carton.height_in
    cargo_vol_in3 = cartons_per_pallet * carton.length_in * carton.width_in * carton.height_in
    usable_vol_in3 = spec.length_in * spec.width_in * usable_height
    vol_util = min(100.0, (cargo_vol_in3 / usable_vol_in3) * 100.0) if usable_vol_in3 > 0 else 0.0

    gross_weight_lb = spec.tare_weight_lb + cartons_per_pallet * carton.weight_lb
    pallet_cuft = (eff_l * eff_w * full_height) / 1728.0
    pallet_pcf = gross_weight_lb / pallet_cuft
    pallet_class = nmfc_class_from_pcf(pallet_pcf)
    pallets_required = math.ceil(carton.qty / cartons_per_pallet)

    return PalletPlan(
        pallet_code=spec.code,
        pallet_name=spec.name,
        ti=ti,
        hi=eff_hi,
        orientation=orientation,
        cartons_per_pallet=cartons_per_pallet,
        weight_limited=weight_limited,
        area_utilization_pct=_r(area_util, 2),
        volume_utilization_pct=_r(vol_util, 2),
        full_pallet_height_in=_r(full_height, 2),
        full_pallet_gross_weight_lb=_r(gross_weight_lb, 2),
        full_pallet_pcf=_r(pallet_pcf, 2),
        full_pallet_freight_class=pallet_class,
        pallets_required=pallets_required,
    )


def analyze_carton(
    carton: CartonInput,
    pallet_codes: Sequence[str] = ("GMA", "EUR-1"),
    air_divisor: float = 6000.0,
    max_height_in: Optional[float] = None,
    max_payload_lb: Optional[float] = None,
    overhang_in: float = 0.0,
) -> FreightAnalysis:
    if carton.length_in <= 0 or carton.width_in <= 0 or carton.height_in <= 0:
        raise ValueError("Carton dimensions (L, W, H) must all be positive.")
    if carton.weight_lb <= 0:
        raise ValueError("Carton weight must be positive.")
    if carton.qty <= 0:
        raise ValueError("Carton quantity must be positive.")

    length_cm = carton.length_in * IN_TO_CM
    width_cm = carton.width_in * IN_TO_CM
    height_cm = carton.height_in * IN_TO_CM
    weight_kg = carton.weight_lb * LB_TO_KG

    unit_cuft = (carton.length_in * carton.width_in * carton.height_in) / 1728.0
    unit_cbm = (length_cm * width_cm * height_cm) / 1_000_000.0

    total_cuft = unit_cuft * carton.qty
    total_cbm = unit_cbm * carton.qty
    total_weight_lb = carton.weight_lb * carton.qty
    total_weight_kg = weight_kg * carton.qty

    pcf = carton.weight_lb / unit_cuft
    freight_class = nmfc_class_from_pcf(pcf)

    air_vol_kg = ((length_cm * width_cm * height_cm) / air_divisor) * carton.qty
    air_chg_kg = max(total_weight_kg, air_vol_kg)
    air_chg_lb = air_chg_kg * KG_TO_LB

    ocean_wm_ton = max(total_cbm, total_weight_kg / 1000.0)
    ocean_chg_kg = ocean_wm_ton * 1000.0

    plans: List[PalletPlan] = []
    for code in pallet_codes:
        key = code.upper()
        if key not in PALLET_SPECS:
            raise ValueError(f"Unknown pallet type '{code}'. Choose from: {', '.join(PALLET_SPECS)}")
        plans.append(
            compute_pallet_plan(
                carton,
                PALLET_SPECS[key],
                max_height_in=max_height_in,
                max_payload_lb=max_payload_lb,
                overhang_in=overhang_in,
            )
        )

    return FreightAnalysis(
        sku=carton.sku,
        description=carton.description,
        qty=carton.qty,
        length_in=_r(carton.length_in, 2),
        width_in=_r(carton.width_in, 2),
        height_in=_r(carton.height_in, 2),
        weight_lb=_r(carton.weight_lb, 2),
        length_cm=_r(length_cm, 2),
        width_cm=_r(width_cm, 2),
        height_cm=_r(height_cm, 2),
        weight_kg=_r(weight_kg, 2),
        unit_cuft=_r(unit_cuft, 4),
        unit_cbm=_r(unit_cbm, 4),
        total_cuft=_r(total_cuft, 3),
        total_cbm=_r(total_cbm, 4),
        total_weight_lb=_r(total_weight_lb, 2),
        total_weight_kg=_r(total_weight_kg, 2),
        pcf=_r(pcf, 2),
        freight_class=freight_class,
        air_divisor=air_divisor,
        air_volumetric_weight_kg=_r(air_vol_kg, 2),
        air_chargeable_weight_kg=_r(air_chg_kg, 2),
        air_chargeable_weight_lb=_r(air_chg_lb, 2),
        ocean_wm_ton=_r(ocean_wm_ton, 4),
        ocean_chargeable_weight_kg=_r(ocean_chg_kg, 2),
        pallet_plans=plans,
    )


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", h.strip().lower().lstrip("\ufeff")).strip("_")


def load_cartons_csv(path: Path, default_unit: str = "in") -> List[CartonInput]:
    cartons: List[CartonInput] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV '{path}' is empty.")
        cols = {_norm(h): h for h in reader.fieldnames}

        def pick(row: Dict[str, Any], *keys: str, default: str = "") -> str:
            for k in keys:
                if k in cols and row.get(cols[k]) not in (None, ""):
                    return str(row[cols[k]]).strip()
            return default

        for idx, row in enumerate(reader, start=1):
            sku = pick(row, "sku", "item", "code", default=f"SKU-{idx:02d}")
            desc = pick(row, "description", "name", "product", default=sku)
            unit = pick(row, "unit", "units", default=default_unit).lower()
            l_val = float(pick(row, "length", "length_in", "length_cm", "l"))
            w_val = float(pick(row, "width", "width_in", "width_cm", "w"))
            h_val = float(pick(row, "height", "height_in", "height_cm", "h"))
            wt_val = float(pick(row, "weight", "weight_lb", "weight_lbs", "weight_kg", "wt"))
            qty = int(float(pick(row, "qty", "quantity", "cartons", "cases", default="1")))

            if unit in {"cm", "metric", "mm"}:
                factor = 0.1 if unit == "mm" else 1.0
                l_in, w_in, h_in = l_val * factor * CM_TO_IN, w_val * factor * CM_TO_IN, h_val * factor * CM_TO_IN
                wt_lb = wt_val * KG_TO_LB
            else:
                l_in, w_in, h_in = l_val, w_val, h_val
                wt_lb = wt_val

            cartons.append(
                CartonInput(
                    sku=sku,
                    description=desc,
                    length_in=l_in,
                    width_in=w_in,
                    height_in=h_in,
                    weight_lb=wt_lb,
                    qty=qty,
                )
            )
    return cartons


def render_markdown(analyses: Sequence[FreightAnalysis]) -> str:
    lines: List[str] = ["# Freight Density, NMFC Class & Palletization Report", ""]
    if len(analyses) == 1:
        a = analyses[0]
        lines.extend(
            [
                f"- **SKU:** `{a.sku}` — {a.description}",
                f"- **Carton Dimensions:** {a.length_in:.2f} × {a.width_in:.2f} × {a.height_in:.2f} in "
                f"({a.length_cm:.1f} × {a.width_cm:.1f} × {a.height_cm:.1f} cm)",
                f"- **Carton Weight:** {a.weight_lb:.2f} lb ({a.weight_kg:.2f} kg) | **Quantity:** {a.qty:,} cartons",
                "",
                "## Density, NMFC Freight Class & Chargeable Weight",
                "",
                "| Metric | Value |",
                "| --- | ---: |",
                f"| Carton Density (PCF) | {a.pcf:.2f} lb/ft³ |",
                f"| **NMFC Freight Class (18-Tier Density)** | **Class {a.freight_class}** |",
                f"| Total Volume | {a.total_cuft:.3f} ft³ / {a.total_cbm:.4f} CBM |",
                f"| Total Gross Weight | {a.total_weight_lb:,.2f} lb ({a.total_weight_kg:,.2f} kg) |",
                f"| Air Volumetric Weight (÷{int(a.air_divisor)}) | {a.air_volumetric_weight_kg:,.2f} kg |",
                f"| **Air Chargeable Weight** | **{a.air_chargeable_weight_kg:,.2f} kg ({a.air_chargeable_weight_lb:,.2f} lb)** |",
                f"| **Ocean LCL Chargeable (W/M)** | **{a.ocean_wm_ton:.4f} W/M ({a.ocean_chargeable_weight_kg:,.2f} kg eq.)** |",
                "",
                "## Optimal Ti×Hi Pallet Stacking",
                "",
                "| Pallet | Layout | Ti × Hi | Cartons/Pallet | Area Util | Vol Util | Gross Wt | Height | Pallet PCF / Class | Pallets Req |",
                "| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |",
            ]
        )
        for p in a.pallet_plans:
            wt_note = " (wt-cap)" if p.weight_limited else ""
            lines.append(
                f"| {p.pallet_code} | {p.orientation} | {p.ti} × {p.hi} | {p.cartons_per_pallet}{wt_note} | "
                f"{p.area_utilization_pct:.1f}% | {p.volume_utilization_pct:.1f}% | "
                f"{p.full_pallet_gross_weight_lb:,.1f} lb | {p.full_pallet_height_in:.1f} in | "
                f"{p.full_pallet_pcf:.2f} / **Cl. {p.full_pallet_freight_class}** | {p.pallets_required} |"
            )
    else:
        tot_qty = sum(a.qty for a in analyses)
        tot_wt_lb = sum(a.total_weight_lb for a in analyses)
        tot_wt_kg = sum(a.total_weight_kg for a in analyses)
        tot_cuft = sum(a.total_cuft for a in analyses)
        tot_cbm = sum(a.total_cbm for a in analyses)
        tot_air_kg = sum(a.air_chargeable_weight_kg for a in analyses)
        tot_ocean_wm = sum(a.ocean_wm_ton for a in analyses)
        blended_pcf = tot_wt_lb / tot_cuft if tot_cuft > 0 else 0.0
        blended_class = nmfc_class_from_pcf(blended_pcf) if blended_pcf > 0 else "N/A"

        lines.extend(
            [
                f"- **SKUs:** {len(analyses)} | **Total Cartons:** {tot_qty:,}",
                f"- **Total Weight:** {tot_wt_lb:,.2f} lb ({tot_wt_kg:,.2f} kg) | **Total Volume:** {tot_cbm:.4f} CBM ({tot_cuft:.2f} ft³)",
                f"- **Blended Density:** {blended_pcf:.2f} PCF (**NMFC Class {blended_class}**)",
                f"- **Total Air Chargeable:** {tot_air_kg:,.2f} kg | **Total Ocean LCL W/M:** {tot_ocean_wm:.4f}",
                "",
                "## SKU Freight & Pallet Summary",
                "",
                "| SKU | Dims (in) | Wt (lb) | Qty | PCF | Class | CBM | Air Chg (kg) | GMA Ti×Hi (Pallets) | EUR-1 Ti×Hi (Pallets) |",
                "| --- | :---: | ---: | ---: | ---: | :---: | ---: | ---: | :---: | :---: |",
            ]
        )
        for a in analyses:
            by_code = {p.pallet_code: p for p in a.pallet_plans}
            gma = by_code.get("GMA")
            eur = by_code.get("EUR-1")
            gma_str = f"{gma.ti}×{gma.hi}={gma.cartons_per_pallet} ({gma.pallets_required}p)" if gma else "—"
            eur_str = f"{eur.ti}×{eur.hi}={eur.cartons_per_pallet} ({eur.pallets_required}p)" if eur else "—"
            lines.append(
                f"| {a.sku} | {a.length_in:.1f}×{a.width_in:.1f}×{a.height_in:.1f} | {a.weight_lb:.1f} | "
                f"{a.qty} | {a.pcf:.2f} | **{a.freight_class}** | {a.total_cbm:.3f} | "
                f"{a.air_chargeable_weight_kg:,.1f} | {gma_str} | {eur_str} |"
            )

    return "\n".join(lines) + "\n"


def render_json(analyses: Sequence[FreightAnalysis]) -> str:
    payload: Any = asdict(analyses[0]) if len(analyses) == 1 else {
        "sku_count": len(analyses),
        "total_cartons": sum(a.qty for a in analyses),
        "total_cbm": _r(sum(a.total_cbm for a in analyses), 4),
        "total_weight_kg": _r(sum(a.total_weight_kg for a in analyses), 2),
        "total_air_chargeable_kg": _r(sum(a.air_chargeable_weight_kg for a in analyses), 2),
        "total_ocean_wm_ton": _r(sum(a.ocean_wm_ton for a in analyses), 4),
        "items": [asdict(a) for a in analyses],
    }
    return json.dumps(payload, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pallet_nmfc.py",
        description="Compute PCF freight density, 18-tier NMFC Freight Class, CBM, Air/Ocean chargeable weight, and Ti×Hi palletization.",
    )
    parser.add_argument("--csv", type=Path, default=None, help="Batch CSV manifest of cartons")
    parser.add_argument("-L", "--length", type=float, default=None, help="Carton length")
    parser.add_argument("-W", "--width", type=float, default=None, help="Carton width")
    parser.add_argument("-H", "--height", type=float, default=None, help="Carton height")
    parser.add_argument("--weight", type=float, default=None, help="Carton gross weight (lb if --unit in, kg if --unit cm)")
    parser.add_argument("--qty", type=int, default=1, help="Number of cartons (default: 1)")
    parser.add_argument("--sku", type=str, default="SKU-01", help="SKU identifier for single-carton mode")
    parser.add_argument("--description", type=str, default="Standard Carton", help="Description for single-carton mode")
    parser.add_argument("--unit", choices=("in", "cm"), default="in", help="Input unit system: in+lb or cm+kg (default: in)")
    parser.add_argument(
        "--pallet",
        choices=("all", "GMA", "EUR-1"),
        default="all",
        help="Pallet type(s) to evaluate (default: all)",
    )
    parser.add_argument("--max-height", type=float, default=None, help="Max total pallet height in inches (default: 72)")
    parser.add_argument("--max-payload", type=float, default=None, help="Max cargo weight per pallet in lbs")
    parser.add_argument("--overhang", type=float, default=0.0, help="Allowed overhang per side in inches (default: 0)")
    parser.add_argument(
        "--air-divisor",
        type=float,
        default=6000.0,
        help="Air volumetric divisor in cm³/kg (6000 IATA standard, 5000 express courier)",
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Output format")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Write report to file path")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    pallet_codes = ("GMA", "EUR-1") if args.pallet == "all" else (args.pallet,)

    if args.csv:
        cartons = load_cartons_csv(args.csv, default_unit=args.unit)
    else:
        if None in (args.length, args.width, args.height, args.weight):
            parser.error("Provide --csv <file> OR all of --length, --width, --height, and --weight.")
        if args.unit == "cm":
            l_in = args.length * CM_TO_IN
            w_in = args.width * CM_TO_IN
            h_in = args.height * CM_TO_IN
            wt_lb = args.weight * KG_TO_LB
        else:
            l_in, w_in, h_in, wt_lb = args.length, args.width, args.height, args.weight
        cartons = [
            CartonInput(
                sku=args.sku,
                description=args.description,
                length_in=l_in,
                width_in=w_in,
                height_in=h_in,
                weight_lb=wt_lb,
                qty=args.qty,
            )
        ]

    analyses = [
        analyze_carton(
            c,
            pallet_codes=pallet_codes,
            air_divisor=args.air_divisor,
            max_height_in=args.max_height,
            max_payload_lb=args.max_payload,
            overhang_in=args.overhang,
        )
        for c in cartons
    ]

    rendered = render_json(analyses) if args.format == "json" else render_markdown(analyses)
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
