"""UI unit conversion tests independent of Qt."""
import unittest

from hyperfame.modules.headless_production.adjustments import catalogue, FEATURES
from hyperfame.ui.adjustment_numbers import number_display


class NumberDisplayTests(unittest.TestCase):
    def test_scale_uses_percent_and_ten_point_step(self):
        scale = catalogue("Transform")[0]["params"][0]
        fmt = number_display(scale, "Transform")
        self.assertEqual((fmt.display(1), fmt.step, fmt.suffix, fmt.decimals), (100, 10, "%", 0))
        self.assertEqual(fmt.native(110), 1.1)
        self.assertEqual(fmt.minimum, 5)
        self.assertEqual(fmt.maximum, 800)

    def test_native_percent_values_are_not_scaled_twice(self):
        fmt = number_display(dict(key="intensity", min=0, max=100, default=75, step=1, unit="%"))
        self.assertEqual((fmt.display(75), fmt.native(85), fmt.step), (75, 85, 10))

    def test_discrete_values_preserve_native_counting(self):
        fmt = number_display(dict(key="direction", min=0, max=3, default=1, step=1))
        self.assertEqual((fmt.display(1), fmt.native(2), fmt.step, fmt.suffix), (1, 2, 1, ""))
        fmt = number_display(dict(key="points", min=4, max=6, default=4, step=2))
        self.assertEqual(fmt.step, 2)

    def test_all_catalogue_controls_keep_native_range(self):
        for feature in FEATURES:
            for preset in catalogue(feature):
                for spec in preset["params"]:
                    if spec.get("type") == "color":
                        continue
                    with self.subTest(feature=feature, preset=preset["id"], key=spec["key"]):
                        fmt = number_display(spec, feature)
                        self.assertGreater(fmt.step, 0)
                        self.assertAlmostEqual(fmt.native(fmt.minimum), spec["min"])
                        self.assertAlmostEqual(fmt.native(fmt.maximum), spec["max"])
                        self.assertGreaterEqual(fmt.display(spec["default"]), fmt.minimum - 1e-8)
                        self.assertLessEqual(fmt.display(spec["default"]), fmt.maximum + 1e-8)


if __name__ == "__main__":
    unittest.main()
