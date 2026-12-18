"""Offscreen Qt checks for compact Studio dialogs."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class AdjustmentDialogTests(unittest.TestCase):
    def test_transform_controls_stay_visible_and_only_apply_checked(self):
        app = QApplication.instance() or QApplication([])
        from hyperfame.ui.adjustments import AdjustmentDialog
        dialog = AdjustmentDialog("Transform", [], {})
        dialog.show()
        app.processEvents()
        try:
            _, group, controls = dialog.rows[0]
            self.assertFalse(group.isVisible())
            self.assertEqual(set(controls), {"scale", "x", "y", "rotation", "opacity"})
            self.assertTrue(all(field.isVisible() for _, field, _, _ in controls.values()))
            self.assertEqual(dialog.selections(), [])
            controls["scale"][1].setValue(110)
            self.assertEqual(dialog.selections(), [("transform", {"scale": 1.1})])
            dialog.reset()
            self.assertEqual(dialog.selections(), [])
            self.assertTrue(all(field.isVisible() for _, field, _, _ in controls.values()))
        finally:
            dialog.close()

    def test_adjust_master_selects_and_reveals_every_parameter(self):
        app = QApplication.instance() or QApplication([])
        from hyperfame.ui.adjustments import AdjustmentDialog
        dialog = AdjustmentDialog("Visual Adjustments", [], {})
        dialog.show()
        app.processEvents()
        try:
            _, group, controls = dialog.rows[0]
            self.assertGreater(len(controls), 5)
            self.assertFalse(any(field.isVisible() for _, field, _, _ in controls.values()))
            group.setChecked(True)
            app.processEvents()
            self.assertTrue(all(check.isChecked() and field.isVisible()
                                for check, field, _, _ in controls.values()))
            self.assertEqual(set(dialog.selections()[0][1]), set(controls))
            controls["contrast"][0].setChecked(False)
            self.assertNotIn("contrast", dialog.selections()[0][1])
            self.assertTrue(controls["contrast"][1].isVisible())
            group.setChecked(False)
            self.assertFalse(any(check.isChecked() for check, _, _, _ in controls.values()))
            self.assertEqual(dialog.selections(), [])
        finally:
            dialog.close()

    def test_typography_master_selects_both_controls(self):
        app = QApplication.instance() or QApplication([])
        from hyperfame.ui.adjustments import AdjustmentDialog
        dialog = AdjustmentDialog("Typography", [], {})
        dialog.show()
        app.processEvents()
        try:
            _, group, controls = dialog.rows[0]
            self.assertEqual(set(controls), {"size", "fontWeight"})
            group.setChecked(True)
            app.processEvents()
            self.assertTrue(all(check.isChecked() and field.isVisible()
                                for check, field, _, _ in controls.values()))
            self.assertEqual(dialog.selections(), [("style", {"size": 54, "fontWeight": 600})])
            controls["size"][0].setChecked(False)
            self.assertTrue(controls["size"][1].isVisible())
            self.assertEqual(dialog.selections(), [("style", {"fontWeight": 600})])
            dialog.reset()
            self.assertEqual(dialog.selections(), [])
        finally:
            dialog.close()

    def test_audio_controls_roundtrip(self):
        app = QApplication.instance() or QApplication([])
        from hyperfame.ui.adjustments import AudioAdjustmentsDialog
        dialog = AudioAdjustmentsDialog([])
        try:
            dialog.fields["supporting"].setValue(70)
            dialog.ducking.setChecked(False)
            self.assertFalse(dialog.fields["ducked_music"].isEnabled())
            values = dict(dialog.selections())["audio"]
            self.assertEqual(values["supporting"], .7)
            self.assertFalse(values["ducking"])
            dialog.reset()
            self.assertTrue(dialog.fields["ducked_music"].isEnabled())
            self.assertEqual(dict(dialog.selections())["audio"]["supporting"], 1)
        finally:
            dialog.close()

    def test_canvas_presets_use_shared_scale_and_y(self):
        app = QApplication.instance() or QApplication([])
        from hyperfame.ui.adjustments import AdjustmentDialog
        dialog = AdjustmentDialog("Canvas Presets", [], {})
        dialog.show()
        app.processEvents()
        try:
            self.assertTrue(all(not fields for _, _, fields in dialog.rows))
            self.assertFalse(dialog.canvas_panel.isVisible())
            dialog.rows[0][1].setChecked(True)
            dialog.rows[1][1].setChecked(True)
            app.processEvents()
            self.assertTrue(dialog.canvas_panel.isVisible())
            dialog.canvas_controls["pictureSize"][0].setValue(80)
            dialog.canvas_controls["positionY"][0].setValue(10)
            self.assertEqual(dialog.selections(), [(7, {"pictureSize": 80., "positionY": .1}),
                                                  (8, {"pictureSize": 80., "positionY": .1})])
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()
