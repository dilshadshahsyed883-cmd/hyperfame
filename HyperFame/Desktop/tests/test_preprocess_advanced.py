from pathlib import Path
import tempfile
import unittest
import time
import threading
from types import SimpleNamespace
from PIL import Image, ImageDraw

from hyperfame.core.preprocess_inventory import inventory_report
from hyperfame.core.project import create_project
from hyperfame.modules.headless_engines.context import project_context
from hyperfame.modules.headless_engines.jobs import JobManager
from hyperfame.modules.headless_engines.preprocess import start, status


class PreProcessAdvancedTests(unittest.TestCase):
    def test_near_duplicate_report_distinguishes_exact_and_similar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            image=Image.new("RGB",(640,480),"white")
            draw=ImageDraw.Draw(image)
            draw.rectangle((80,60,420,330),fill="black")
            image.save(root/"original.png")
            (root/"exact.png").write_bytes((root/"original.png").read_bytes())
            image.resize((320,240)).save(root/"resized.jpg",quality=88)
            Image.new("RGB",(320,240),"red").save(root/"different.png")
            result=inventory_report(root,{})
            rows={r["filename"]:r for r in result["rows"]}
            self.assertTrue(rows["original.png"]["duplicate"])
            self.assertIn("resized.jpg",rows["original.png"]["near_duplicates"])
            self.assertFalse(rows["resized.jpg"]["duplicate"])
            self.assertEqual(rows["different.png"]["near_duplicates"],[])

    def test_headless_inventory_revision_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"project"
            create_project(root,"Example")
            services={}
            _,_,revision=project_context(root,services)
            runtime=SimpleNamespace(jobs=JobManager(),preprocess_lock=threading.RLock(),
                                    current_preprocess={},preprocess_jobs={})
            args={"path":str(root),"expectedRevision":revision,"operation":"inventory"}
            with self.assertRaises(ValueError):
                start(dict(args,expectedRevision="stale"),services,runtime)
            with self.assertRaises(PermissionError):
                start(dict(args,operation="image_finish"),services,runtime)
            job=start(args,services,runtime)["jobId"]
            for _ in range(100):
                result=status({"path":str(root),"jobId":job},services,runtime)
                if result["state"] not in {"queued","running"}:
                    break
                time.sleep(.02)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(result["result"]["rows"],[])
            other=Path(tmp)/"another"
            create_project(other,"Other")
            with self.assertRaises(ValueError):
                status({"path":str(other),"jobId":job},services,runtime)
