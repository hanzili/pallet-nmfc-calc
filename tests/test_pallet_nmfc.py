import json
from pathlib import Path
import tempfile
import unittest

import pallet_nmfc as pn


SAMPLE_CSV = Path(__file__).resolve().parent.parent / "samples" / "shipment_cartons.csv"


class TestPalletNmfcCalc(unittest.TestCase):
    def test_all_18_nmfc_density_tiers(self) -> None:
        expected_cases = [
            (55.0, "50"),
            (50.0, "50"),
            (40.0, "55"),
            (32.0, "60"),
            (25.0, "65"),
            (18.0, "70"),
            (14.0, "77.5"),
            (12.5, "85"),
            (11.0, "92.5"),
            (9.5, "100"),
            (8.5, "110"),
            (7.5, "125"),
            (6.5, "150"),
            (5.5, "175"),
            (4.5, "200"),
            (3.5, "250"),
            (2.5, "300"),
            (1.5, "400"),
            (0.75, "500"),
        ]
        self.assertEqual(len(pn.NMFC_18_TIERS), 18)
        for pcf, expected_class in expected_cases:
            with self.subTest(pcf=pcf):
                self.assertEqual(pn.nmfc_class_from_pcf(pcf), expected_class)

    def test_single_carton_density_cbm_air_ocean_and_mixed_pallet_ti_hi(self) -> None:
        # 16x12x12 in = 2304 in^3 = 1.3333 ft^3; 28 lb -> 21.00 PCF -> Class 70
        carton = pn.CartonInput(
            sku="SKU-101",
            description="Ceramic Mug Master Case",
            length_in=16.0,
            width_in=12.0,
            height_in=12.0,
            weight_lb=28.0,
            qty=120,
        )
        res = pn.analyze_carton(carton, pallet_codes=("GMA", "EUR-1"), air_divisor=6000.0)

        self.assertAlmostEqual(res.pcf, 21.00, places=2)
        self.assertEqual(res.freight_class, "70")
        self.assertAlmostEqual(res.total_cuft, 160.000, places=3)
        self.assertAlmostEqual(res.total_cbm, 4.5307, places=4)
        # Actual weight (1524.07 kg) > Air vol weight (755.12 kg) -> chargeable = actual
        self.assertAlmostEqual(res.air_chargeable_weight_kg, res.total_weight_kg, places=2)
        # Ocean W/M: 4.5307 CBM > 1.5241 metric tons -> chargeable = 4.5307 W/M
        self.assertAlmostEqual(res.ocean_wm_ton, 4.5307, places=4)

        gma = next(p for p in res.pallet_plans if p.pallet_code == "GMA")
        # Mixed layout achieves Ti=10 (100% footprint utilization) vs 9 lengthwise / 8 crosswise
        self.assertEqual(gma.ti, 10)
        self.assertEqual(gma.hi, 5)
        self.assertEqual(gma.cartons_per_pallet, 50)
        self.assertAlmostEqual(gma.area_utilization_pct, 100.0, places=1)
        self.assertEqual(gma.pallets_required, 3)

        eur = next(p for p in res.pallet_plans if p.pallet_code == "EUR-1")
        self.assertEqual(eur.ti, 5)
        self.assertEqual(eur.hi, 5)
        self.assertEqual(eur.cartons_per_pallet, 25)
        self.assertEqual(eur.pallets_required, 5)

    def test_volumetric_air_weight_and_metric_input(self) -> None:
        # Bulky light carton: 60x40x40 cm = 96,000 cm^3 = 0.096 CBM; weight 5 kg
        # Air vol weight @ 6000 = 16.0 kg > 5 kg -> chargeable = 16.0 kg
        # Air vol weight @ 5000 = 19.2 kg
        carton = pn.CartonInput(
            sku="FOAM-01",
            description="Light Foam",
            length_in=60.0 * pn.CM_TO_IN,
            width_in=40.0 * pn.CM_TO_IN,
            height_in=40.0 * pn.CM_TO_IN,
            weight_lb=5.0 * pn.KG_TO_LB,
            qty=10,
        )
        iata = pn.analyze_carton(carton, air_divisor=6000.0)
        courier = pn.analyze_carton(carton, air_divisor=5000.0)
        self.assertAlmostEqual(iata.total_cbm, 0.96, places=4)
        self.assertAlmostEqual(iata.air_volumetric_weight_kg, 160.0, places=2)
        self.assertAlmostEqual(iata.air_chargeable_weight_kg, 160.0, places=2)
        self.assertAlmostEqual(courier.air_chargeable_weight_kg, 192.0, places=2)

    def test_weight_limited_pallet_capping(self) -> None:
        # Very heavy compact box: 12x10x10 in, 100 lb -> GMA Ti=16, Hi=6 -> 96 cartons = 9,600 lb
        # Capped by 2,500 lb GMA max payload -> 25 cartons/pallet
        carton = pn.CartonInput(
            sku="STEEL-01",
            description="Steel Fasteners",
            length_in=12.0,
            width_in=10.0,
            height_in=10.0,
            weight_lb=100.0,
            qty=60,
        )
        res = pn.analyze_carton(carton, pallet_codes=("GMA",))
        gma = res.pallet_plans[0]
        self.assertTrue(gma.weight_limited)
        self.assertEqual(gma.cartons_per_pallet, 25)
        self.assertEqual(gma.pallets_required, 3)

    def test_batch_csv_and_cli_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_json = Path(tmpdir) / "freight.json"
            rc = pn.main(["--csv", str(SAMPLE_CSV), "--format", "json", "--output", str(out_json)])
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["sku_count"], 5)
            self.assertEqual(payload["total_cartons"], 390)
            self.assertAlmostEqual(payload["total_cbm"], 26.2822, places=3)


if __name__ == "__main__":
    unittest.main()
