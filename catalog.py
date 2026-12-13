"""SQLite catalog, scan jobs and copy-only export."""
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid

import cv2
from PIL import Image
from contextlib import closing
from pathlib import Path

from imaging import BASE_VERSION, Faces, analyze, extensions, hash_file, write_preview
from ranking import apply_rank, group, train

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS cache (
    sha TEXT, version TEXT, data TEXT NOT NULL, PRIMARY KEY(sha, version)
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, root TEXT NOT NULL, path TEXT NOT NULL COLLATE NOCASE,
    size INTEGER, modified INTEGER, created INTEGER, sha TEXT, version TEXT, visit TEXT,
    present INTEGER NOT NULL DEFAULT 0, error TEXT, group_id INTEGER, base REAL, rating REAL,
    preference REAL, decision TEXT NOT NULL DEFAULT 'pending', vote INTEGER NOT NULL DEFAULT 0,
    UNIQUE(root, path)
);
CREATE INDEX IF NOT EXISTS files_gallery ON files(root, present, rating DESC);
CREATE INDEX IF NOT EXISTS files_group ON files(root, present, group_id);
CREATE INDEX IF NOT EXISTS files_hash ON files(root, present, sha);
CREATE TABLE IF NOT EXISTS reviewed_photos (
    root TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    sha TEXT NOT NULL,
    PRIMARY KEY (root, file_id, sha)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
DECISIONS = {"selected", "hold", "excluded", "pending"}
FILES = """SELECT f.*, c.data FROM files f LEFT JOIN cache c USING(sha, version)"""


def serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def setting(db, key, value=None):
    if value is not None:
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, serialize(value)))
        return value
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def metadata(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class Cancelled(Exception):
    pass


class Catalog:
    def __init__(self, data, yunet, landmark, aesthetic_factory):
        self.data = data.resolve()
        self.previews = self.data / "previews"
        self.thumbnails = self.data / "thumbnails"
        self.previews.mkdir(parents=True, exist_ok=True)
        self.thumbnails.mkdir(exist_ok=True)
        self.yunet = yunet
        self.landmark = landmark
        self.aesthetic_factory = aesthetic_factory
        mark = hash_file(landmark)[:12] if landmark else "no-landmark"
        self.version = f"{BASE_VERSION}/{hash_file(yunet)[:12]}/{mark}"
        self.lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.worker = None
        self.closing = False
        self.job = {"state": "idle"}
        with self.connect() as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.data / "catalog.sqlite3", timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        return closing(db)

    def visible(self, db):
        return setting(db, "root")

    def start(self, path, ai=False):
        root = Path(path).expanduser().resolve(strict=True)
        if not path.strip() or not root.is_dir():
            raise ValueError("사진 폴더의 전체 경로를 입력해 주세요.")
        if root.is_relative_to(self.data):
            raise ValueError("사진 원본 폴더를 지정해 주세요.")
        if ai and self.aesthetic_factory is None:
            raise ValueError("SigLIP 로컬 모델을 준비한 뒤 AI 미적 평가를 선택해 주세요.")
        with self.lock:
            if self.closing or self.job["state"] == "running":
                raise ValueError("사진 분석이 진행 중입니다.")
            self.cancel_event.clear()
            self.job = dict(state="running", kind="scan", phase="파일 찾는 중", root=str(root), total=0,
                            done=0, analyzed=0, reused=0, errors=0)
            self.worker = threading.Thread(target=self._run, args=(root, ai), daemon=True)
            self.worker.start()

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def cancel(self):
        with self.lock:
            if self.job["state"] == "running":
                self.cancel_event.set()
                self.job.update(phase="중단 중", cancelling=True)

    def _run(self, root, ai):
        try:
            self.scan(root, ai)
        except Cancelled:
            self.job.update(state="cancelled", phase="분석 중단 · 기존 결과 유지")
        except Exception as error:
            self.job.update(state="failed", phase=str(error))
        else:
            self.job.update(state="completed", phase="분석 완료")

    def _sources(self, root):
        supported = extensions()
        excluded = self.data
        walk_errors = []
        paths = []
        for folder, dirs, names in os.walk(root, onerror=walk_errors.append):
            self.check_cancelled()
            base = Path(folder)
            dirs[:] = sorted(name for name in dirs if (base / name).resolve() != excluded
                              and not (base / name).is_symlink()
                              and not (base / name).is_junction())
            paths.extend(base / name for name in sorted(names, key=str.casefold)
                         if (base / name).suffix.lower() in supported and not (base / name).is_symlink())
        if walk_errors:
            raise OSError(f"폴더를 읽을 수 없습니다. {walk_errors[0]}")
        return paths

    def _upsert(self, db, root, path, stamp, sha, version, visit, error=None):
        db.execute("INSERT OR REPLACE INTO scan_files VALUES (?,?,?,?,?,?,?,?,?)",
                   (str(root), str(path), *stamp, sha, version, visit, error))

    def _publish_file(self, db, root, path, stamp, sha, version, visit, error=None):
        db.execute("""
            INSERT INTO files(root,path,size,modified,created,sha,version,visit,error)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(root,path) DO UPDATE SET
            size=excluded.size, modified=excluded.modified, created=excluded.created,
            sha=excluded.sha, version=excluded.version, visit=excluded.visit, error=excluded.error,
            present=CASE WHEN files.sha IS excluded.sha AND files.version IS excluded.version
                    AND files.error IS excluded.error THEN files.present ELSE 0 END,
            decision=CASE WHEN excluded.sha IS NULL OR files.sha IS excluded.sha
                     THEN files.decision ELSE 'pending' END,
            vote=CASE WHEN excluded.sha IS NULL OR files.sha IS excluded.sha THEN files.vote ELSE 0 END
        """, (str(root), str(path), *stamp, sha, version, visit, error))

    def scan(self, root, ai=False):
        begin = time.perf_counter()
        paths = self._sources(root)
        self.job.update(total=len(paths), phase="사진 평가", device="cpu", analyzed=0, reused=0, errors=0, done=0)
        visit = uuid.uuid4().hex
        version = self.version + ("/" + self.aesthetic_factory.version if ai else "/heuristic")
        scorer = None
        faces = None
        pending = []
        pending_keys = {}

        def commit_batch(db):
            nonlocal scorer
            self.check_cancelled()
            if not pending:
                return
            if ai and scorer is None:
                self.job.update(phase="SigLIP 모델 로딩")
                scorer = self.aesthetic_factory()
                self.job.update(phase="사진 평가", device=scorer.device)
            if scorer:
                predictions = scorer.predict([entry[1] for entry in pending])
            else:
                predictions = [None] * len(pending)
            with db:
                db.execute("BEGIN IMMEDIATE")
                for (digest, image, data, items), prediction in zip(pending, predictions, strict=True):
                    if prediction is not None:
                        data.update(aesthetic_mode="siglip-v2.5", aesthetic_raw=prediction[0],
                                    embedding=prediction[1])
                        data["metrics"]["aesthetic"] = round(max(0, min(100, (prediction[0] - 2) * 22)), 1)
                    write_preview(image, self.previews / f"{digest}.jpg")
                    image.thumbnail((460, 460))
                    write_preview(image, self.thumbnails / f"{digest}.jpg")
                    db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (digest, version, serialize(data)))
                    for path, stamp in items:
                        try:
                            current = metadata(path)
                        except OSError:
                            current = None
                        if current != stamp:
                            self._upsert(db, root, path, stamp, digest, version, visit, "분석 중 파일이 변경됨")
                            self.job["errors"] += 1
                        else:
                            self._upsert(db, root, path, stamp, digest, version, visit)
                    self.job["analyzed"] += 1
            pending.clear()
            pending_keys.clear()

        try:
            with self.connect() as db:
                db.execute("CREATE TEMP TABLE scan_files (root,path PRIMARY KEY,size,modified,created,sha,version,visit,error)")
                for i, path in enumerate(paths, 1):
                    self.check_cancelled()
                    stamp = (0, 0, 0)
                    digest = None
                    previous = None
                    try:
                        stamp = metadata(path)
                        previous = db.execute("SELECT size,modified,created,sha,error FROM files "
                                              "WHERE root=? AND path=?", (str(root), str(path))).fetchone()
                        if previous and tuple(previous)[:3] == stamp and not previous["error"]:
                            digest = previous["sha"]
                        digest = digest or hash_file(path)
                        exists = db.execute("SELECT 1 FROM cache WHERE sha=? AND version=?",
                                            (digest, version)).fetchone()
                        if exists and (self.previews / f"{digest}.jpg").is_file() and (
                                self.thumbnails / f"{digest}.jpg").is_file():
                            self._upsert(db, root, path, stamp, digest, version, visit)
                            self.job["reused"] += 1
                        elif digest in pending_keys:
                            pending_keys[digest].append((path, stamp))
                            self.job["reused"] += 1
                        else:
                            if faces is None:
                                faces = Faces(self.yunet, self.landmark)
                            image, data = analyze(path, faces)
                            items = [(path, stamp)]
                            pending.append((digest, image, data, items))
                            pending_keys[digest] = items
                    except (OSError, ValueError, ImportError, RuntimeError, SyntaxError, cv2.error, Image.DecompressionBombError) as error:
                        if previous and not digest:
                            digest = previous["sha"]
                        self._upsert(db, root, path, stamp, digest, version, visit, str(error)[:240])
                        self.job["errors"] += 1
                    self.job["done"] = i
                    if len(pending) >= 4:
                        commit_batch(db)
                commit_batch(db)
                self.job.update(phase="유사 사진 그룹화")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    self.check_cancelled()
                    for staged in db.execute("SELECT * FROM scan_files").fetchall():
                        self._publish_file(db, staged["root"], staged["path"],
                                           (staged["size"], staged["modified"], staged["created"]),
                                           staged["sha"], staged["version"], staged["visit"], staged["error"])
                    db.execute("UPDATE files SET present=(visit=?) WHERE root=?", (visit, str(root)))
                    rows = [dict(row) | {"data": json.loads(row["data"])}
                            for row in db.execute(FILES + " WHERE root=? AND present AND error IS NULL ORDER BY path",
                                                  (str(root),))]
                    groups = group(rows, self.check_cancelled)
                    self.check_cancelled()
                    model = setting(db, "preference")
                    for row, group_id in zip(rows, groups, strict=True):
                        self.check_cancelled()
                        result, base, preference = apply_rank(row["data"], model)
                        db.execute("UPDATE files SET group_id=?, rating=?, base=?, preference=? WHERE id=?",
                                   (group_id, result, base, preference, row["id"]))
                    setting(db, "root", str(root))
                    setting(db, "last_scan", {"device": self.job.get("device", "CPU"),
                                              "algorithm": "SigLIP V2.5" if ai else "기본 미적 추정"})
        finally:
            if faces:
                faces.close()
            if scorer:
                peak = scorer.peak_mib()
                if peak is not None:
                    self.job.update(gpu_peak_mib=peak, batch=scorer.batch)
                scorer.close()
        self.job.update(seconds=round(time.perf_counter() - begin, 2))

    def retrain(self):
        with self.lock, self.connect() as db, db:
            if self.closing or self.job["state"] == "running":
                raise ValueError("분석 완료 후 취향 모델을 재학습해 주세요.")
            db.execute("BEGIN IMMEDIATE")
            model = train((row["sha"], json.loads(row["data"]), row["vote"])
                          for row in db.execute(FILES + " WHERE present AND vote != 0 AND error IS NULL"))
            setting(db, "preference", model)
            for row in db.execute(FILES + " WHERE present AND error IS NULL"):
                result, base, preference = apply_rank(json.loads(row["data"]), model)
                db.execute("UPDATE files SET rating=?,base=?,preference=? WHERE id=?",
                           (result, base, preference, row["id"]))
        return model["counts"]

    def start_export(self, destination=None):
        with self.lock:
            if self.closing or self.job["state"] == "running":
                raise ValueError("진행 중인 작업을 마친 후 내보내 주세요.")
            self.cancel_event.clear()
            self.job = dict(state="running", kind="export", phase="내보내기 준비", total=0, done=0,
                            analyzed=0, reused=0, errors=0)
            self.worker = threading.Thread(target=self._export_job, args=(destination,), daemon=True)
            self.worker.start()

    def _export_job(self, destination):
        try:
            path, count = self.export(destination)
        except Cancelled:
            self.job.update(state="cancelled", phase="내보내기 중단")
        except Exception as error:
            self.job.update(state="failed", phase=str(error))
        else:
            self.job.update(state="completed", phase=f"{count}장 복사 완료", destination=path)

    def export(self, destination=None):
        with self.lock, self.connect() as db:
            root = self.visible(db)
            rows = db.execute("SELECT path,sha FROM files WHERE root=? AND present AND error IS NULL "
                              "AND decision='selected' ORDER BY rating DESC,id", (root,)).fetchall()
        if not rows:
            raise ValueError("선정된 사진이 없습니다.")
        parent = Path(destination).expanduser().resolve(strict=True) if destination else self.data / "exports"
        parent.mkdir(exist_ok=True)
        with self.connect() as db:
            setting(db, "export_directory", str(parent))
        self.job.update(total=len(rows), phase="선정 사진 복사")
        destination = parent / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
        incoming = parent / ("." + destination.name + ".incomplete")
        incoming.mkdir()
        try:
            for i, row in enumerate(rows, 1):
                self.check_cancelled()
                source = Path(row["path"])
                if source.is_symlink() or not source.resolve().is_relative_to(Path(root)):
                    raise ValueError(f"원본 경로가 바뀌었습니다. {source.name}")
                target = incoming / f"{i:04d}_{source.name}"
                with source.open("rb") as origin, target.open("xb") as copy:
                    while chunk := origin.read(1024 * 1024):
                        self.check_cancelled()
                        copy.write(chunk)
                if hash_file(target) != row["sha"]:
                    raise ValueError(f"원본 파일이 바뀌었습니다. 폴더를 다시 분석해 주세요. {source.name}")
                self.job["done"] = i
            self.check_cancelled()
            incoming.rename(destination)
        finally:
            if incoming.exists():
                for file in incoming.iterdir():
                    file.unlink()
                incoming.rmdir()
        return str(destination), len(rows)
