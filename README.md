# pallet-nmfc-calc

A zero-dependency Python 3 CLI (`pallet_nmfc.py`) for logistics engineers, 3PL operators, freight brokers, and supply chain planners to compute **PCF freight density**, **18-tier NMFC density-based LTL Freight Class (50–500)**, **CBM**, **Air & Ocean LCL chargeable weight**, and **optimal Ti×Hi pallet stacking** on **48×40 GMA** and **EUR-1 (1200×800 mm)** pallets — supporting single-SKU CLI input and batch CSV shipment manifests.

> **Need interactive 3D palletization, container load optimization (20'/40'/40'HC), and printable PDF packing plans (100% browser-local)?**
> Try **[FreightPack (`https://pallet.hanzilla.co`)](https://pallet.hanzilla.co)** — fast browser-local freight & palletization toolkit:
> - [NMFC Freight Class & Density Calculator](https://pallet.hanzilla.co/freight-class-calculator)
> - [Ti×Hi Palletization Calculator (GMA & EUR-1)](https://pallet.hanzilla.co/palletization-calculator)
> - [20ft / 40ft / 40ft HC Container Load Calculator](https://pallet.hanzilla.co/container-load-calculator)

## What It Computes

- **PCF Density & 18-Tier NMFC Freight Class:** Calculates exact pounds per cubic foot (PCF) and maps across all 18 standard NMFC density tiers (`50, 55, 60, 65, 70, 77.5, 85, 92.5, 100, 110, 125, 150, 175, 200, 250, 300, 400, 500`) for both loose cartons and fully built pallets (including pallet tare weight and deck height).
- **CBM & Chargeable Weights:** Computes cubic feet (`ft³`), cubic meters (`CBM`), **Air Freight Chargeable Weight** (IATA `÷6000` default or courier `÷5000`), and **Ocean LCL W/M Chargeable Weight** (`max(CBM, metric tons)`).
- **Optimal Ti×Hi Pallet Stacking (GMA 48×40 & EUR-1 1200×800 mm):** Evaluates lengthwise, crosswise, **and 2-zone mixed/pinwheel splits** along both pallet axes to maximize cartons per layer (`Ti`), caps layers (`Hi`) by both max stack height and max pallet payload weight, and reports area/volume utilization and total pallets required.
- **Imperial (`in`/`lb`) & Metric (`cm`/`kg`) + Batch CSV:** Run quick one-off calculations or process multi-SKU shipment CSV manifests into Markdown or JSON.

## Quick Usage

```bash
# Single SKU: 16x12x12 in, 28 lb, 120 cartons (achieves mixed 10x5=50 on GMA with 100% footprint!)
python3 pallet_nmfc.py -L 16 -W 12 -H 12 --weight 28 --qty 120 \
  --sku SKU-101 --description "Ceramic Mug Master Case (24pc)"

# Metric input with express courier air divisor (5000 cm³/kg)
python3 pallet_nmfc.py -L 60 -W 40 -H 40 --weight 12 --qty 40 --unit cm --air-divisor 5000

# Batch CSV manifest -> JSON output
python3 pallet_nmfc.py --csv samples/shipment_cartons.csv --format json --output freight_plan.json
```

### Sample Output

```markdown
# Freight Density, NMFC Class & Palletization Report

- **SKU:** `SKU-101` — Ceramic Mug Master Case (24pc)
- **Carton Dimensions:** 16.00 × 12.00 × 12.00 in (40.6 × 30.5 × 30.5 cm)
- **Carton Weight:** 28.00 lb (12.70 kg) | **Quantity:** 120 cartons

## Density, NMFC Freight Class & Chargeable Weight

| Metric | Value |
| --- | ---: |
| Carton Density (PCF) | 21.00 lb/ft³ |
| **NMFC Freight Class (18-Tier Density)** | **Class 70** |
| Total Volume | 160.000 ft³ / 4.5307 CBM |
| Total Gross Weight | 3,360.00 lb (1,524.07 kg) |
| Air Volumetric Weight (÷6000) | 755.12 kg |
| **Air Chargeable Weight** | **1,524.07 kg (3,360.00 lb)** |
| **Ocean LCL Chargeable (W/M)** | **4.5307 W/M (4,530.70 kg eq.)** |

## Optimal Ti×Hi Pallet Stacking

| Pallet | Layout | Ti × Hi | Cartons/Pallet | Area Util | Vol Util | Gross Wt | Height | Pallet PCF / Class | Pallets Req |
| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| GMA | mixed-width-split | 10 × 5 | 50 | 100.0% | 90.2% | 1,445.0 lb | 65.5 in | 19.85 / **Cl. 70** | 3 |
| EUR-1 | mixed-length-split | 5 × 5 | 25 | 64.5% | 58.4% | 755.1 lb | 65.7 in | 13.35 / **Cl. 85** | 5 |
```

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--csv` | — | Path to batch shipment CSV manifest |
| `-L`, `--length` | — | Carton length (`in` or `cm`) |
| `-W`, `--width` | — | Carton width (`in` or `cm`) |
| `-H`, `--height` | — | Carton height (`in` or `cm`) |
| `--weight` | — | Carton gross weight (`lb` or `kg`) |
| `--qty` | `1` | Number of cartons |
| `--unit` | `in` | Input unit system (`in` for in+lb, `cm` for cm+kg) |
| `--pallet` | `all` | Pallet spec to evaluate (`all`, `GMA`, or `EUR-1`) |
| `--max-height` | `72.0` | Maximum total pallet height in inches (incl. pallet deck) |
| `--max-payload` | *(spec)* | Maximum cargo weight per pallet in lbs (`2500` GMA / `3307` EUR-1) |
| `--overhang` | `0.0` | Allowed overhang per side in inches |
| `--air-divisor` | `6000` | Air volumetric divisor (`6000` IATA, `5000` express courier) |
| `--format` | `markdown` | Output format (`markdown` or `json`) |
| `-o`, `--output` | *(stdout)* | Write output to a file path |

## Running Tests

```bash
python3 -m unittest
```

## License

MIT — see [LICENSE](LICENSE).
