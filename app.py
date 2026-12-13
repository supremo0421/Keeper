"""Run the Keeper gallery on localhost."""
import argparse
import importlib.util
import io
import json
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"

from flask import Flask, abort, jsonify, render_template, request, send_file, send_from_directory
from PIL import Image

from aesthetics import Factory
from catalog import Catalog, DECISIONS, metadata, setting
from imaging import Faces, METRICS, read_photo
from ranking import usage_hint

PHOTO_FIELDS = """f.id,f.path,f.decision,f.vote,f.rating,f.base,f.preference,f.group_id,f.error,
    json_remove(c.data,'$.visual','$.signature','$.color_hist','$.embedding','$.hash') AS data,
    EXISTS(SELECT 1 FROM reviewed_photos v WHERE v.root=f.root AND v.file_id=f.id AND v.sha=f.sha) AS reviewed,
    (SELECT count(*) FROM files n JOIN reviewed_photos v ON v.root=n.root AND v.file_id=n.id AND v.sha=n.sha
        WHERE n.root=f.root AND n.present AND n.error IS NULL AND n.group_id=f.group_id) AS reviewed_group_count,
    (SELECT count(*) FROM files n WHERE n.root=f.root AND n.present AND n.error IS NULL
        AND n.group_id=f.group_id) AS group_count,
    (SELECT count(*) FROM files n WHERE n.root=f.root AND n.present AND n.error IS NULL
        AND n.sha=f.sha) AS exact_count,
    (SELECT n.id FROM files n WHERE n.root=f.root AND n.present AND n.error IS NULL
        AND n.group_id=f.group_id AND n.decision!='excluded' ORDER BY n.rating DESC,n.id LIMIT 1)
        = f.id AS recommended"""
PHOTO_QUERY = "SELECT " + PHOTO_FIELDS + " FROM files f LEFT JOIN cache c USING(sha,version)"


USAGE_FILTERS = {"ready", "retouch", "unusable"}
USAGE_PICKS = """
WITH assessed AS MATERIALIZED (
    SELECT f.id, COALESCE(f.group_id, f.id) AS group_key, f.rating, f.decision,
           photo_usage(json_extract(c.data,'$.metrics'), f.base) AS usage
    FROM files f JOIN cache c USING(sha,version)
    WHERE f.root=? AND f.present AND f.error IS NULL AND f.decision!='excluded'
), ranked AS (
    SELECT id, usage, ROW_NUMBER() OVER (
        PARTITION BY group_key ORDER BY (usage='ready') DESC, rating DESC, id
    ) AS position
    FROM assessed WHERE usage IN ('ready', 'retouch')
), usage_lists AS (
    SELECT id, usage FROM ranked WHERE position=1
    UNION ALL
    SELECT id, usage FROM assessed WHERE usage='unusable' AND decision!='selected'
)
"""


def register_usage(db):
    def classify(metrics, base):
        hint = usage_hint(json.loads(metrics) if metrics else {}, base)
        return hint["type"] if hint else None

    db.create_function("photo_usage", 2, classify, deterministic=True)


def photo(row):
    result = dict(row)
    result["name"] = Path(result.pop("path")).name
    result["data"] = json.loads(result["data"]) if result["data"] else None
    result["usage"] = usage_hint(result["data"]["metrics"], result["base"]) if result["data"] else None
    return result


def create_app(catalog, port):
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=16384, SERVER_NAME=None)
    token = secrets.token_urlsafe(32)
    picker_lock = threading.Lock()
    host = f"127.0.0.1:{port}"

    @app.before_request
    def protect():
        if request.host != host:
            abort(403)
        if request.method == "POST" and not secrets.compare_digest(request.headers.get("X-Local-Token", ""), token):
            abort(403)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        return response

    @app.errorhandler(ValueError)
    @app.errorhandler(OSError)
    def report(error):
        return jsonify(error=str(error)), 400

    @app.get("/")
    def index():
        return render_template("index.html", token=token)

    @app.get("/api/status")
    def status():
        with catalog.connect() as db:
            model = setting(db, "preference")
            root = catalog.visible(db)
            counts = dict(db.execute("""SELECT CASE WHEN error IS NULL THEN decision ELSE 'errors' END, COUNT(*)
                    FROM files WHERE root=? AND present GROUP BY 1""", (root,)).fetchall())
            register_usage(db)
            if root:
                counts.update(db.execute(USAGE_PICKS +
                    "SELECT usage, COUNT(*) FROM usage_lists GROUP BY usage", (root,)))
            votes = dict(db.execute("SELECT vote,COUNT(DISTINCT sha) FROM files WHERE present AND vote!=0 "
                                    "AND error IS NULL GROUP BY vote").fetchall())
            roots = [row[0] for row in db.execute("SELECT DISTINCT root FROM files WHERE present ORDER BY root")]
            if root and root not in roots:
                roots.append(root)
            review = setting(db, "review_position:" + root) if root else None
            if review:
                member = db.execute("SELECT group_id FROM files WHERE id=? AND root=? AND sha=? "
                                    "AND present AND error IS NULL",
                                    (review["id"], root, review["sha"])).fetchone()
                review = dict(review, group_id=member["group_id"]) if member else None
            return jsonify(root=root, roots=roots, counts=counts, votes=votes, metrics=METRICS, review=review,
                           model=model["counts"] if model else None, job=dict(catalog.job),
                           ai=catalog.aesthetic_factory is not None, landmark=catalog.landmark is not None,
                           last=setting(db, "last_scan"), export_directory=setting(db, "export_directory"))

    @app.post("/api/scan")
    def scan():
        body = request.get_json()
        if not isinstance(body, dict) or not isinstance(body.get("path"), str):
            raise ValueError("폴더 경로를 입력해 주세요.")
        catalog.start(body["path"], body.get("ai") is True)
        return jsonify(started=True), 202

    @app.post("/api/library")
    def library():
        body = request.get_json()
        root = body.get("root") if isinstance(body, dict) else None
        if not isinstance(root, str):
            raise ValueError("저장된 폴더를 선택해 주세요.")
        with catalog.lock, catalog.connect() as db:
            if catalog.closing or catalog.job["state"] == "running":
                raise ValueError("분석 완료 후 폴더를 바꿀 수 있습니다.")
            if not db.execute("SELECT 1 FROM files WHERE root=? AND present LIMIT 1", (root,)).fetchone():
                raise ValueError("저장된 폴더를 찾을 수 없습니다.")
            setting(db, "root", root)
        return jsonify(ok=True)

    @app.get("/api/photos")
    def photos():
        mode = request.args.get("filter", "all")
        query = request.args.get("q", "").strip()[:200]
        page = max(1, request.args.get("page", 1, type=int))
        group_id = request.args.get("group", type=int)
        locate = request.args.get("locate", type=int)
        with catalog.connect() as db:
            clauses = ["f.root=?", "f.present"]
            params = [catalog.visible(db)]
            if mode in DECISIONS:
                clauses.append("f.decision=? AND f.error IS NULL")
                params.append(mode)
            elif mode == "errors":
                clauses.append("f.error IS NOT NULL")
            else:
                clauses.append("f.error IS NULL")
            prefix = ""
            if mode in USAGE_FILTERS:
                register_usage(db)
                prefix = USAGE_PICKS
                params.insert(0, params[0])
                clauses.append("f.id IN (SELECT id FROM usage_lists WHERE usage=?)")
                params.append(mode)
            if mode == "recommended":
                clauses.append("f.id = (SELECT n.id FROM files n WHERE n.root=f.root AND n.present "
                               "AND n.error IS NULL AND n.group_id=f.group_id AND n.decision!='excluded' "
                               "ORDER BY n.rating DESC,n.id LIMIT 1)")
            if mode == "similar":
                clauses.append("(SELECT count(*) FROM files n WHERE n.root=f.root AND n.present AND n.error IS NULL "
                               "AND n.group_id=f.group_id) > 1")
            if group_id is not None:
                clauses.append("f.group_id=?")
                params.append(group_id)
            if query:
                clauses.append("instr(lower(f.path), lower(?)) > 0")
                params.append(query)
            grouped = mode == "all" and group_id is None and request.args.get("grouped") == "1"
            hide_reviewed = mode == "all" and group_id is None and request.args.get("unseen") == "1"
            reviewed = ("EXISTS (SELECT 1 FROM reviewed_photos v "
                        "WHERE v.root=f.root AND v.file_id=f.id AND v.sha=f.sha)")
            sort = {"name": "f.path,f.id", "base": "f.base DESC,f.id", "preference": "f.preference DESC,f.id"}.get(
                request.args.get("sort"), "f.rating DESC,f.id")
            joins = ""
            if grouped:
                candidates = " AND ".join(clauses)
                eligible = "WHERE NOT reviewed" if hide_reviewed else ""
                prefix = f"""
                    WITH group_members AS MATERIALIZED (
                        SELECT f.id, COALESCE(f.group_id,f.id) AS group_key, {reviewed} AS reviewed,
                               FIRST_VALUE(f.id) OVER representative AS anchor_id,
                               ROW_NUMBER() OVER representative AS member_rank
                        FROM files f WHERE {candidates}
                        WINDOW representative AS (PARTITION BY COALESCE(f.group_id,f.id)
                            ORDER BY (f.decision='excluded'),f.rating DESC,f.id)
                    ), visible_groups AS (
                        SELECT id, anchor_id, ROW_NUMBER() OVER (
                            PARTITION BY group_key ORDER BY member_rank) AS visible_rank
                        FROM group_members {eligible}
                    )
                """
                # Sort by the group's original representative even when showing another member.
                joins = """
                    JOIN visible_groups listing ON listing.id=f.id AND listing.visible_rank=1
                    JOIN files anchor ON anchor.id=listing.anchor_id
                """
                sort = sort.replace("f.", "anchor.")
                where = ""
            else:
                if hide_reviewed:
                    clauses.append("NOT " + reviewed)
                where = " WHERE " + " AND ".join(clauses)
            size = 36
            count = ("SELECT count(*) FROM visible_groups WHERE visible_rank=1" if grouped else
                     "SELECT count(*) FROM files f" + where)
            total = db.execute(prefix + count, params).fetchone()[0]
            if locate is not None:
                position = db.execute(prefix +
                    f"SELECT position FROM (SELECT f.id, ROW_NUMBER() OVER (ORDER BY {sort}) AS position "
                    "FROM files f" + joins + where + ") WHERE id=?", (*params, locate)).fetchone()
                if position is None:
                    return jsonify(items=[], total=total, size=size, page=None)
                page = (position["position"] - 1) // size + 1
            page = min(page, (max(1, total) - 1) // size + 1)
            if grouped:
                page_query = prefix + f"""
                    , page_cards AS MATERIALIZED (
                        SELECT f.id, ROW_NUMBER() OVER (ORDER BY {sort}) AS card_position
                        FROM files f {joins} ORDER BY {sort} LIMIT ? OFFSET ?
                    )
                """ + PHOTO_QUERY + " JOIN page_cards p ON p.id=f.id ORDER BY p.card_position"
            else:
                page_query = prefix + PHOTO_QUERY + where + f" ORDER BY {sort} LIMIT ? OFFSET ?"
            rows = db.execute(page_query, (*params, size, (page - 1) * size))
            return jsonify(items=[photo(row) for row in rows], total=total, size=size, page=page)

    @app.post("/api/reviewed-photo")
    def reviewed_photo():
        body = request.get_json()
        if not isinstance(body, dict) or type(body.get("id")) is not int:
            raise ValueError("사진 정보를 확인해 주세요.")
        with catalog.connect() as db:
            root = catalog.visible(db)
            if not root or root != body.get("root"):
                abort(404)
            db.execute("INSERT OR IGNORE INTO reviewed_photos(root,file_id,sha) "
                       "SELECT root,id,sha FROM files WHERE root=? AND id=? "
                       "AND present AND sha IS NOT NULL AND error IS NULL",
                       (root, body["id"]))
        return jsonify(ok=True)

    @app.post("/api/review-position")
    def review_position():
        body = request.get_json()
        if not isinstance(body, dict) or type(body.get("id")) is not int:
            raise ValueError("사진 정보를 확인해 주세요.")
        with catalog.connect() as db:
            root = catalog.visible(db)
            if not root or root != body.get("root"):
                abort(404)
            row = db.execute("SELECT path,sha,group_id FROM files WHERE id=? AND root=? AND present AND error IS NULL",
                             (body["id"], root)).fetchone()
            if not row:
                abort(404)
            position = {"id": body["id"], "name": Path(row["path"]).name, "sha": row["sha"],
                        "group_id": row["group_id"]}
            for key, limit in (("filter", 32), ("sort", 32), ("q", 200)):
                value = body.get(key)
                position[key] = value[:limit] if isinstance(value, str) else ""
            setting(db, "review_position:" + root, position)
        return jsonify(review=position)

    @app.post("/api/photos/<int:item>")
    def update_photo(item):
        body = request.get_json()
        if not isinstance(body, dict):
            raise ValueError("사진 평가 형식이 올바르지 않습니다.")
        decision, vote = body.get("decision"), body.get("vote")
        if decision is not None and (not isinstance(decision, str) or decision not in DECISIONS):
            raise ValueError("올바른 분류를 선택해 주세요.")
        if vote is not None and (type(vote) is not int or vote not in {-1, 0, 1}):
            raise ValueError("올바른 취향 평가를 선택해 주세요.")
        with catalog.connect() as db:
            result = db.execute("UPDATE files SET decision=COALESCE(?,decision),vote=COALESCE(?,vote) "
                                "WHERE id=? AND root=? AND present AND error IS NULL",
                                (decision, vote, item, catalog.visible(db)))
            if not result.rowcount:
                abort(404)
        return jsonify(ok=True)

    @app.get("/image/<int:item>/<kind>")
    def image(item, kind):
        if kind not in {"thumb", "preview", "detail", "native"}:
            abort(404)
        with catalog.connect() as db:
            row = db.execute("SELECT sha,root,path,size,modified,created FROM files WHERE id=? AND root=? AND present AND error IS NULL",
                             (item, catalog.visible(db))).fetchone()
        if not row:
            abort(404)
        if kind in {"detail", "native"}:
            original = Path(row["path"])
            try:
                stamp = (row["size"], row["modified"], row["created"])
                if original.is_symlink() or not original.resolve().is_relative_to(Path(row["root"])):
                    abort(404)
                if metadata(original) != stamp:
                    abort(404)
                large, *_ = read_photo(original, long=4200, full=kind == "native")
                if metadata(original) != stamp:
                    abort(404)
                buffer = io.BytesIO()
                large.save(buffer, "JPEG", quality=92)
                buffer.seek(0)
            except (OSError, ValueError, ImportError, SyntaxError, Image.DecompressionBombError):
                abort(404)
            return send_file(buffer, mimetype="image/jpeg", max_age=0)
        return send_from_directory(catalog.thumbnails if kind == "thumb" else catalog.previews,
                                   row["sha"] + ".jpg", max_age=0)

    @app.get("/api/photos/<int:item>/evidence")
    def evidence(item):
        import cv2
        import numpy as np
        with catalog.connect() as db:
            row = db.execute("SELECT sha FROM files WHERE id=? AND root=? AND present AND error IS NULL",
                             (item, catalog.visible(db))).fetchone()
        if not row:
            abort(404)
        with Image.open(catalog.previews / (row["sha"] + ".jpg")) as preview:
            rgb = np.asarray(preview.convert("RGB"))
        height, width = rgb.shape[:2]
        index = request.args.get("face", type=int)
        evaluator = Faces(catalog.yunet, catalog.landmark if index is not None else None)
        try:
            found, factor = evaluator.detect(rgb)
            found.sort(key=lambda face: float(face[-1]), reverse=True)
            if not found:
                return jsonify(faces=[], detail=None)
            if index is not None and (index < 0 or index >= len(found)):
                abort(404)
            faces = [
                {"box": (face[:4] / factor / np.array([width, height, width, height])).tolist(),
                 "confidence": float(face[-1])}
                for face in found
            ]
            if index is None:
                return jsonify(faces=faces, detail=None)
            face = found[index]
            detail = {"eyes": [], "eyes_open": None, "focus": None}
            if min(face[2:4]) / factor >= 36:
                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                scores, _, _, expression, focus = evaluator.evaluate_face(rgb, gray, face, factor)
                if expression and scores["visibility"] >= 75 and face[-1] >= .75:
                    eyes = face[4:8].reshape(2, 2) / factor / np.array([width, height])
                    if ((eyes >= 0) & (eyes <= 1)).all():
                        detail["eyes"] = eyes.tolist()
                        detail["focus"] = focus
                        left = expression["eye_closed_left"] >= .5
                        right = expression["eye_closed_right"] >= .5
                        if left == right:
                            detail["eyes_open"] = not left
            return jsonify(faces=faces, detail=detail)
        finally:
            evaluator.close()

    @app.post("/api/train")
    def learn():
        return jsonify(counts=catalog.retrain())

    @app.post("/api/export")
    def export():
        body = request.get_json() or {}
        destination = body.get("destination") if isinstance(body, dict) else None
        if destination is not None and not isinstance(destination, str):
            raise ValueError("저장 폴더를 확인해 주세요.")
        catalog.start_export(destination or None)
        return jsonify(started=True), 202

    @app.post("/api/cancel")
    def cancel():
        catalog.cancel()
        return jsonify(ok=True)

    @app.post("/api/pick-folder")
    def pick_folder():
        body = request.get_json() or {}
        initial = body.get("initial", "") if isinstance(body, dict) else ""
        if not isinstance(initial, str):
            raise ValueError("폴더 경로를 확인해 주세요.")
        if not picker_lock.acquire(blocking=False):
            raise ValueError("열려 있는 폴더 선택 창을 먼저 닫아 주세요.")
        try:
            result = subprocess.run([sys.executable, "-B", str(HERE / "desktop.py"), initial],
                                    capture_output=True, text=True, encoding="utf-8",
                                    env=dict(os.environ, PYTHONUTF8="1"),
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError("폴더 선택 창을 열지 못했습니다. 경로를 직접 입력해 주세요.")
            return jsonify(path=result.stdout.strip())
        finally:
            picker_lock.release()

    @app.post("/api/open-export")
    def open_export():
        destination = catalog.job.get("destination")
        if not destination or not Path(destination).is_dir():
            raise ValueError("완료된 내보내기 폴더가 없습니다.")
        os.startfile(destination)
        return jsonify(ok=True)

    @app.post("/api/shutdown")
    def shutdown():
        stop = app.config.get("STOP_SERVER")
        if stop is None:
            raise ValueError("이 실행 방식에서는 창을 닫고 서버를 직접 종료해 주세요.")
        with catalog.lock:
            catalog.closing = True
        catalog.cancel()
        def finish():
            if catalog.worker:
                catalog.worker.join()
            stop()
        threading.Thread(target=finish, daemon=True).start()
        return jsonify(ok=True)

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", type=Path, default=HERE / "work")
    parser.add_argument("--yunet", type=Path)
    parser.add_argument("--landmark", type=Path, default=MODELS / "face_landmarker.task")
    parser.add_argument("--encoder", type=Path, default=MODELS / "siglip-so400m-patch14-384")
    parser.add_argument("--head", type=Path, default=MODELS / "aesthetic_predictor_v2_5.pth")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--batch", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    yunet = args.yunet or MODELS / "face_detection_yunet_2023mar.onnx"
    if not yunet.is_file():
        parser.error("YuNet 모델이 없습니다. python fetch_models.py 실행 후 다시 시도하세요.")
    landmark = args.landmark if args.landmark.is_file() and importlib.util.find_spec("mediapipe") else None
    local_files = (args.encoder / "config.json", args.encoder / "preprocessor_config.json",
                   args.encoder / "model.safetensors", args.head)
    factory = None
    if all(path.is_file() for path in local_files) and importlib.util.find_spec("aesthetic_predictor_v2_5"):
        factory = Factory(args.encoder.resolve(), args.head.resolve(), args.device, args.batch)
    app = create_app(Catalog(args.data, yunet, landmark, factory), args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Keeper: {url}", flush=True)
    if not args.no_browser:
        threading.Timer(1, webbrowser.open, args=(url,)).start()
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", args.port, app, threaded=True)
    app.config["STOP_SERVER"] = server.shutdown
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
