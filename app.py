"""
VidEncode - a minimal web-based video encoder for AWS EC2.

Flow: browser upload -> Flask -> FFmpeg transcode -> (optional) S3 -> download link.

Config (environment variables, all optional):
  S3_BUCKET        S3 bucket name. If unset, files stay on the instance's disk
                   and downloads are served directly by Flask.
  AWS_REGION       Region of the bucket (default: ap-south-1)
  PORT             Port to listen on (default: 5000)
  MAX_UPLOAD_MB    Max upload size in MB (default: 500)
  WORK_DIR         Temp/working directory (default: /tmp/videnc)
"""
import os
import re
import uuid
import shutil
import threading
import subprocess

from flask import Flask, request, jsonify, send_from_directory, send_file
from werkzeug.utils import secure_filename

BUCKET = os.environ.get("S3_BUCKET", "").strip()
REGION = os.environ.get("AWS_REGION", "ap-south-1")
PORT = int(os.environ.get("PORT", "5000"))
MAX_MB = int(os.environ.get("MAX_UPLOAD_MB", "500"))
WORK_DIR = os.environ.get("WORK_DIR", "/tmp/videnc")
os.makedirs(WORK_DIR, exist_ok=True)

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = MAX_MB * 1024 * 1024

# S3 is optional so the app can be tried without any AWS setup.
s3 = None
if BUCKET:
    try:
        import boto3
        s3 = boto3.client("s3", region_name=REGION)
    except Exception as exc:  # pragma: no cover
        print(f"[warn] S3 disabled ({exc}); falling back to local files")
        BUCKET = ""

ALLOWED_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".m4v"}
ALLOWED_FMT = {"mp4", "webm", "mkv"}
ALLOWED_RES = {"480", "720", "1080"}

# format -> ffmpeg codec flags
CODECS = {
    "mp4":  ["-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"],
    "webm": ["-c:v", "libvpx-vp9", "-b:v", "0", "-row-mt", "1", "-cpu-used", "5",
             "-deadline", "good", "-c:a", "libopus", "-b:a", "128k"],
    "mkv":  ["-c:v", "libx265", "-preset", "fast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k"],
}

jobs = {}
jobs_lock = threading.Lock()


def set_job(jid, **fields):
    with jobs_lock:
        jobs.setdefault(jid, {}).update(fields)


def get_job(jid):
    with jobs_lock:
        return dict(jobs.get(jid, {}))


def probe_duration(path):
    """Return media duration in seconds (0 if unknown)."""
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            text=True, timeout=30)
        return float(out.strip())
    except Exception:
        return 0.0


def encode(jid, src, fmt, res, crf, orig_name):
    out_name = f"{os.path.splitext(orig_name)[0]}_{res}p.{fmt}"
    out_path = os.path.join(WORK_DIR, f"{jid}_out.{fmt}")
    try:
        set_job(jid, status="encoding", pct=0)
        duration = probe_duration(src)

        cmd = ["ffmpeg", "-y", "-i", src,
               "-vf", f"scale=-2:{res}", "-crf", str(crf),
               *CODECS[fmt],
               "-progress", "pipe:1", "-nostats", out_path]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

        # ffmpeg -progress prints key=value lines, incl. out_time_ms (microseconds)
        for line in proc.stdout:
            m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
            if m and duration > 0:
                done = int(m.group(1)) / 1_000_000
                set_job(jid, pct=min(99, int(done / duration * 100)))
        _, err = proc.communicate()

        if proc.returncode != 0:
            tail = (err or "").strip().splitlines()[-3:]
            raise RuntimeError("ffmpeg failed: " + " | ".join(tail))

        size_mb = round(os.path.getsize(out_path) / 1048576, 1)

        if s3:
            key = f"output/{jid}/{out_name}"
            s3.upload_file(out_path, BUCKET, key)
            url = s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": BUCKET, "Key": key,
                        "ResponseContentDisposition": f'attachment; filename="{out_name}"'},
                ExpiresIn=3600)
            os.remove(out_path)
            set_job(jid, status="done", pct=100, url=url,
                    out_name=out_name, out_mb=size_mb, storage="s3")
        else:
            set_job(jid, status="done", pct=100, url=f"/download/{jid}",
                    out_name=out_name, out_mb=size_mb, storage="local",
                    local_path=out_path)
    except Exception as exc:
        print(f"[error] job {jid}: {exc}")
        set_job(jid, status="failed", error=str(exc))
    finally:
        if os.path.exists(src):
            os.remove(src)


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return jsonify(ok=True, ffmpeg=bool(shutil.which("ffmpeg")),
                   s3=bool(s3), bucket=BUCKET or None)


@app.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="No file uploaded"), 400

    name = secure_filename(f.filename) or "video"
    if os.path.splitext(name)[1].lower() not in ALLOWED_EXT:
        return jsonify(error="Unsupported file type"), 400

    fmt = request.form.get("fmt", "mp4")
    res = request.form.get("res", "720")
    crf = request.form.get("crf", "23")
    if fmt not in ALLOWED_FMT or res not in ALLOWED_RES or not crf.isdigit():
        return jsonify(error="Invalid settings"), 400

    jid = uuid.uuid4().hex[:8]
    src = os.path.join(WORK_DIR, f"{jid}_in_{name}")
    f.save(src)
    set_job(jid, status="queued", pct=0)

    if s3:
        try:
            s3.upload_file(src, BUCKET, f"uploads/{jid}/{name}")
        except Exception as exc:
            print(f"[warn] source upload to S3 failed: {exc}")

    threading.Thread(target=encode, args=(jid, src, fmt, res, crf, name),
                     daemon=True).start()
    return jsonify(job_id=jid)


@app.route("/status/<jid>")
def status(jid):
    job = get_job(jid)
    if not job:
        return jsonify(status="not_found"), 404
    job.pop("local_path", None)
    return jsonify(job)


@app.route("/download/<jid>")
def download(jid):
    job = get_job(jid)
    path = job.get("local_path")
    if job.get("status") == "done" and path and os.path.exists(path):
        return send_file(path, as_attachment=True, download_name=job["out_name"])
    return "Not found", 404


if __name__ == "__main__":
    print(f"VidEncode listening on http://0.0.0.0:{PORT}  "
          f"(storage: {'S3 ' + BUCKET if s3 else 'local disk'})")
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
