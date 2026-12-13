import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
import catalog as module
from catalog import Catalog, Cancelled
from app import create_app
from imaging import hash_file

YUNET = Path(__file__).resolve().parents[1] / "models" / "face_detection_yunet_2023mar.onnx"


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="keeper-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / "photos"
        self.source.mkdir()
        for n in range(4):
            Image.new("RGB", (5000, 24), (n * 40, 50, 100)).save(self.source / f"{n}.jpg")
        self.originals = {p.name: hash_file(p) for p in self.source.iterdir()}
        self.cat = Catalog(self.base / "data", YUNET, None, None)
        self.cat.scan(self.source)
        with self.cat.connect() as db:
            db.execute("UPDATE files SET decision='selected',vote=1")
        self.app = create_app(self.cat, 9876)
        self.client = self.app.test_client()
        html = self.client.get("/", base_url="http://127.0.0.1:9876").text
        self.token = re.search('name="local-token" content="([^"]+)"', html)[1]

    def request(self, path, body=None):
        return self.client.open(path, method="GET" if body is None else "POST", json=body,
                                base_url="http://127.0.0.1:9876", headers={"X-Local-Token":self.token})

    def rows(self):
        with self.cat.connect() as db:
            return [tuple(row) for row in db.execute("SELECT * FROM files ORDER BY id")]

    def tearDown(self):
        self.assertEqual(self.originals, {p.name: hash_file(p) for p in self.source.iterdir()})

    def test_failed_reanalysis_rolls_back(self):
        before = self.rows()
        self.cat.version += "/changed"
        with patch.object(module, "group", side_effect=RuntimeError("injected group failure")):
            self.cat._run(self.source, False)
        self.assertEqual(self.cat.job["state"], "failed")
        self.assertEqual(before, self.rows())
        self.cat.scan(self.source)
        with self.cat.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM files WHERE present AND decision='selected' AND vote=1").fetchone()[0], 4)

    def test_cancel_during_group_rolls_back(self):
        before = self.rows()
        self.cat.version += "/changed"
        def cancel(rows, check):
            self.cat.cancel_event.set()
            check()
        with patch.object(module, "group", side_effect=cancel):
            self.cat._run(self.source, False)
        self.assertEqual(self.cat.job["state"], "cancelled")
        self.assertEqual(before, self.rows())

    def test_live_votes_survive_publication(self):
        original = self.cat._upsert
        def staged(*args, **kwargs):
            original(*args, **kwargs)
            with self.cat.connect() as db:
                db.execute("UPDATE files SET decision='hold',vote=-1")
        with patch.object(self.cat, "_upsert", side_effect=staged):
            self.cat.scan(self.source)
        with self.cat.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM files WHERE decision='hold' AND vote=-1 AND present").fetchone()[0], 4)

    def test_async_export_and_hashes(self):
        out = self.base / "output"; out.mkdir()
        response = self.request("/api/export", {"destination":str(out)})
        self.assertEqual(response.status_code, 202)
        self.cat.worker.join(20)
        self.assertEqual(self.cat.job["state"], "completed")
        exported = list(Path(self.cat.job["destination"]).iterdir())
        self.assertEqual(len(exported), 4)
        self.assertEqual(sorted(map(hash_file, exported)), sorted(self.originals.values()))

    def test_cancel_export_cleans_partial_files(self):
        self.cat.cancel_event.set()
        with self.assertRaises(Cancelled):
            self.cat.export()
        self.assertEqual(list((self.cat.data / "exports").iterdir()), [])

    def test_native_image_is_full_resolution(self):
        response = self.request("/image/1/native")
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.data)) as photo:
            self.assertEqual(photo.size, (5000, 24))
        with Image.open(io.BytesIO(self.request("/image/1/detail").data)) as photo:
            self.assertEqual(photo.width, 4200)

    def test_shutdown_blocks_new_work(self):
        from threading import Event
        stopped = Event()
        self.app.config["STOP_SERVER"] = stopped.set
        self.assertEqual(self.request("/api/shutdown", {}).status_code, 200)
        self.assertTrue(stopped.wait(2))
        with self.assertRaises(ValueError):
            self.cat.start(str(self.source))

    def test_mutations_require_token(self):
        for endpoint in ("cancel", "shutdown", "pick-folder", "open-export", "export"):
            response = self.client.post("/api/" + endpoint, json={}, base_url="http://127.0.0.1:9876")
            self.assertEqual(response.status_code, 403)

if __name__ == "__main__":
    unittest.main()
