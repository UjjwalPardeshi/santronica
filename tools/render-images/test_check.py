#!/usr/bin/env python3
"""Tests for render.py (no browser): --check, the slots' <img sizes>, the inputs fingerprint.
   python3 tools/render-images/test_check.py"""
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("render", Path(__file__).resolve().parent / "render.py")
render = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render)

FP = "inputs-now"


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patch = {"ROOT": root, "INDEX": root / "index.html", "OUT": root / "images" / "objects",
                      "LOCK": root / "images.lock.json", "fingerprint": lambda: FP}
        self.saved = {k: getattr(render, k) for k in self.patch}
        for k, v in self.patch.items():
            setattr(render, k, v)
        render.OUT.mkdir(parents=True)
        # A fresh, complete render: every job's files, a lock that matches them, index.html showing them.
        lock, slots = {"images": {}}, []
        for name in render.JOBS:
            files = {}
            for rel in render.expected_files(name):
                data = f"{rel}-pixels".encode()
                (root / rel).write_bytes(data)
                files[rel] = hashlib.sha256(data).hexdigest()
            lock["images"][name] = {"files": files, "aspect": [4, 3], "version": 1, "inputs": FP}
            slots.append(f'<div class="pcb-slot" data-slot="{name}">{render.img_tag(name, lock["images"][name])}</div>')
        self.write_lock(lock)
        render.INDEX.write_text("<main>" + "\n".join(slots) + "</main>", encoding="utf-8")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(render, k, v)
        self.tmp.cleanup()

    def write_lock(self, lock):
        render.LOCK.write_text(json.dumps(lock), encoding="utf-8")

    def lock(self):
        return json.loads(render.LOCK.read_text(encoding="utf-8"))

    def check(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = render.check()
        return code, out.getvalue()

    def test_fresh_render_passes(self):
        self.assertEqual(self.check()[0], 0)

    def test_missing_lock_fails(self):
        render.LOCK.unlink()
        self.assertEqual(self.check()[0], 1)

    def test_partial_rerender_after_input_change_fails(self):
        lock = self.lock()  # inputs changed, only "hero" re-rendered with --only
        for name in lock["images"]:
            lock["images"][name]["inputs"] = FP if name == "hero" else "inputs-before"
        self.write_lock(lock)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("why: rendered from older", out)
        self.assertNotIn("hero: rendered from older", out)

    def test_never_rendered_job_fails(self):
        lock = self.lock()
        del lock["images"]["process"]
        self.write_lock(lock)
        self.assertIn("process: never rendered", self.check()[1])

    def test_changed_file_fails(self):
        (render.ROOT / render.expected_files("why")[0]).write_bytes(b"edited by hand")
        self.assertIn("changed since it was rendered", self.check()[1])

    def test_missing_file_fails(self):
        (render.ROOT / render.expected_files("why")[0]).unlink()
        self.assertIn(": missing", self.check()[1])

    def test_extra_file_fails(self):
        (render.OUT / "old-hero.webp").write_bytes(b"x")
        self.assertIn("old-hero.webp: not made by any job", self.check()[1])

    def test_widths_not_matching_job_fail(self):
        lock = self.lock()
        files = lock["images"]["why"]["files"]
        files.pop(next(iter(files)))
        self.write_lock(lock)
        self.assertIn("why: its files are not the widths", self.check()[1])

    def test_index_out_of_step_fails(self):
        render.INDEX.write_text(render.INDEX.read_text(encoding="utf-8").replace("?v=1", "?v=0", 1), encoding="utf-8")
        self.assertIn("index.html does not show this render", self.check()[1])

    def test_slot_settings_edit_without_markup_fails(self):
        self.saved_slots = dict(render.SLOTS["why"])
        render.SLOTS["why"]["fit"] = 0.5
        try:
            self.assertIn("why: index.html does not show", self.check()[1])
        finally:
            render.SLOTS["why"] = self.saved_slots

    def test_unknown_lock_entry_fails(self):
        lock = self.lock()
        lock["images"]["contact"] = {"files": {}, "aspect": [1, 1], "version": 1, "inputs": FP}
        self.write_lock(lock)
        self.assertIn("contact: in the lock but no job makes it", self.check()[1])

    def test_markup_writer_output_passes_check(self):
        html = "".join(f'<div class="pcb-slot" data-pcb-slot="{n}" data-pcb-model="x"><picture><img src="old"></picture></div>'
                       for n in render.JOBS)
        render.INDEX.write_text(html, encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            render.write_markup()
            render.write_markup()  # running it twice changes nothing
        self.assertEqual(self.check()[0], 0)
        self.assertEqual(render.INDEX.read_text(encoding="utf-8").count('class="slot-img"'), len(render.JOBS))


class SizesTest(unittest.TestCase):
    def test_side_slot_is_desktop_only(self):
        # 0.86 x 0.45 x (980 - 56) and x (1400 - 56)
        self.assertEqual(render.slot_sizes("why", [1100, 977]), "(min-width: 2560px) 520px, 358px")

    def test_stage_slot_is_held_to_its_height_on_phones(self):
        s = render.slot_sizes("services", [1600, 1095])
        self.assertTrue(s.startswith("(max-width: 1024px) calc(1.02 * min(100vw - 32px, 1.461 * clamp(200px, min(62vw, 50vh), 420px)))"), s)
        self.assertTrue(s.endswith(", (min-width: 2560px) 617px, 424px"), s)

    def test_hero_desktop_is_its_grid_column(self):
        s = render.slot_sizes("hero", [2000, 1314])
        self.assertIn(", calc(1.06 * min((min(1200px, 100vw - 44px) - 40px) * 0.512, 1.522 * clamp(360px", s)

    def test_every_slot_balanced(self):
        for name in render.SLOTS:
            s = render.slot_sizes(name, [4, 3])
            self.assertEqual(s.count("("), s.count(")"), name)


class FingerprintTest(unittest.TestCase):
    """fingerprint() follows what changes the images, and nothing else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        tool = root / "tools" / "render-images"
        tool.mkdir(parents=True)
        for f in ("main.js", "audit.js", "index.html"):
            (tool / f).write_text(f"// {f}\n", encoding="utf-8")
        self.tool = tool
        self.saved = {"ROOT": render.ROOT, "__file__": render.__file__, "export": render.export}
        render.ROOT, render.__file__ = root, str(tool / "render.py")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(render, k, v)
        self.tmp.cleanup()

    def test_renderer_change_counts(self):
        before = render.fingerprint()
        (self.tool / "main.js").write_text("// main.js, edited\n", encoding="utf-8")
        self.assertNotEqual(render.fingerprint(), before)

    def test_audit_change_does_not(self):
        before = render.fingerprint()
        (self.tool / "audit.js").write_text("// audit.js, edited\n", encoding="utf-8")
        self.assertEqual(render.fingerprint(), before)

    def test_export_code_change_counts(self):
        before = render.fingerprint()

        def export(name, master):  # stands in for an edited export()
            return {}

        render.export = export
        self.assertNotEqual(render.fingerprint(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
