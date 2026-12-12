# VidEncode — Web-Based Video Encoding App on AWS EC2

A small Flask web app that runs on an EC2 instance. Upload a video in the
browser, it is transcoded with FFmpeg on the instance, optionally stored in
Amazon S3, and you get a download link.

> Built as an academic cloud-computing project (demonstration use, not hardened for public deployment).

```
Browser ──HTTP──▶ EC2 (Flask + FFmpeg) ──Boto3──▶ S3  (uploads/  output/)
                       ▲
                  IAM role (no keys stored)
```

## Features

- Drag-and-drop upload with upload progress
- Output formats: MP4 (H.264), WebM (VP9), MKV (H.265)
- Resolutions: 480p / 720p / 1080p, quality via CRF
- Live encoding progress (parsed from FFmpeg, based on real duration)
- Pre-signed S3 download links (or direct download if S3 is not configured)
- Works without S3 for a quick local try-out
- `/health` endpoint to check FFmpeg and storage status

## Repository layout

```
app.py                  Flask backend (upload, encode, status, download)
static/index.html       Frontend (single file, no build step)
requirements.txt        Python dependencies
.env.example            Config template (S3 bucket, region, port)
scripts/setup_ec2.sh    One-time install of ffmpeg + Python deps (Ubuntu)
scripts/run.sh          Start / stop the app
scripts/iam-policy.json Least-privilege S3 policy (optional)
demo/standalone-demo.html  Simulated UI that needs no server (for presentations)
docs/AWS_CONSOLE_SETUP.md  Step-by-step AWS console guide
docs/TROUBLESHOOTING.md    "Site can't be reached" and other fixes
```

## Quick start (on EC2, Ubuntu 24.04)

Full console walkthrough: [docs/AWS_CONSOLE_SETUP.md](docs/AWS_CONSOLE_SETUP.md).

```bash
git clone https://github.com/<your-username>/video-encoder-ec2.git
cd video-encoder-ec2
bash scripts/setup_ec2.sh      # installs ffmpeg, creates venv
nano .env                      # set S3_BUCKET=your-bucket (or leave empty)
bash scripts/run.sh --bg       # start in background
```

Open `http://<EC2-PUBLIC-IP>:5000` in your browser.

Stop it with `bash scripts/run.sh --stop`.

## Try it on your own computer first

Needs Python 3.9+ and FFmpeg installed.

```bash
python3 -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
# open http://localhost:5000
```

## Configuration

| Variable        | Default        | Meaning                                              |
|-----------------|----------------|------------------------------------------------------|
| `S3_BUCKET`     | *(empty)*      | Bucket for uploads/outputs. Empty = local disk only  |
| `AWS_REGION`    | `ap-south-1`   | Region of the bucket                                 |
| `PORT`          | `5000`         | Listening port                                       |
| `MAX_UPLOAD_MB` | `500`          | Upload size limit                                    |
| `WORK_DIR`      | `/tmp/videnc`  | Temporary working directory                          |

## API

| Method | Path             | Description                                              |
|--------|------------------|----------------------------------------------------------|
| GET    | `/`              | Web UI                                                   |
| GET    | `/health`        | `{ok, ffmpeg, s3, bucket}`                               |
| POST   | `/upload`        | multipart: `file`, `fmt` (mp4/webm/mkv), `res` (480/720/1080), `crf` → `{job_id}` |
| GET    | `/status/<id>`   | `{status: queued/encoding/done/failed, pct, url, ...}`   |
| GET    | `/download/<id>` | Direct download (local-disk mode only)                   |

## Security notes

- The EC2 instance uses an **IAM role**; no AWS keys are stored in the code or on disk.
- S3 "Block all public access" stays **on**; downloads use pre-signed URLs (1 hour).
- Restrict SSH (port 22) to your own IP. For a demo, limit port 5000 to your IP too.
- This is a demo: single process, in-memory job list (lost on restart), no login.
  For production add authentication, HTTPS, SQS for the job queue, and Auto Scaling.

## Cost & cleanup

A `t2.medium` costs a few rupees per hour. After the demo: terminate the
instance, empty and delete the S3 bucket.

## License

MIT
