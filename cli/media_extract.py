#!/usr/bin/env python3
"""
Resumable Eager 100% Content-Addressed Media & Text Cache Extractor (`gw media-extract`).

Keyed by source SHA-256 (`02_extractions/by_hash/<sha256_12>.md`) so each unique file
is extracted ONCE regardless of duplicates or incremental re-runs.

Extraction modes (gracefully ordered):
1. `gemini-api` CLI (for audio, unless `--no-gemini`): two-stage `gemini-api files upload`
   (when >13.5 MB or extensionless) + `gemini-api transcribe` (`--no-speakers` for >14 min)
   followed by `gemini-api analyze` to extract Evidence Explained metadata, atomic assertions,
   and mentioned persons from the verbatim transcript. Handles recordings up to 2 GB / 8 hours.
2. `GEMINI_API_KEY` set (unless `--no-gemini`): parallel REST API calls to Gemini
   (`GW_GEMINI_MODEL`, default `gemini-helium`) using inline base64 payloads
   (or downscaled JPEG/PDF page renders via `thumbs.py` for oversized files).
3. Local `whisper` CLI on PATH (for audio when Gemini CLI/API is absent).
4. Fallback queue (`01_catalog/media_subagent_queue.json`) + <=90KB thumbnails in
   `02_extractions/thumbs/` for Antigravity multimodal subagents (`gw-extractor`).

Zero external Python dependencies beyond Pillow + Poppler (all HTTP uses stdlib `urllib`).
"""
import argparse
import base64
import concurrent.futures
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import thumbs  # noqa: E402

EXTRACTOR_VERSION = "1.0.0"

VISUAL_REQUIRED_FLAGS = {
    "font_offset_garbled_visual_required",
    "ocr_garbage_visual_required",
    "metadata_only_clipping_visual_required",
    "image_wrapper_visual_required",
    "partially_scanned_pdf_visual_required",
    "multi_column_visual_tree_verify_visually",
    "pptx_has_image_only_slides_visual_required",
    "docx_contains_embedded_scans_visual_required",
    "doc_contains_embedded_media_visual_required",
    "doc_large_binary_low_text_visual_required",
}

MEDIA_STATUSES = {"scanned_pdf", "image_doc_priority", "image_photo_likely", "audio"}


def needs_media_extraction(rec: dict) -> bool:
    if rec.get("is_duplicate"):
        return False
    if rec.get("status") in MEDIA_STATUSES:
        return True
    if set(rec.get("flags", [])) & VISUAL_REQUIRED_FLAGS:
        return True
    return False


def parse_frontmatter_version(md_path: str) -> str | None:
    if not os.path.isfile(md_path):
        return None
    try:
        with open(md_path, "r", encoding="utf-8") as f:
            head = f.read(1500)
        m = re.search(r'^extractor_version:\s*["\']?([^"\'\n]+)', head, re.M)
        return m.group(1).strip() if m else None
    except OSError:
        return None


def yaml_escape(val: str) -> str:
    return json.dumps(str(val), ensure_ascii=False)


def render_extraction_md(
    rec: dict,
    extraction_method: str,
    verbatim_text: str,
    atomic_assertions: list[str] | None = None,
    mentioned_persons: list[str] | None = None,
    citation: str = "",
    source_layer: str = "indeterminate",
    info_layer: str = "indeterminate",
    informant: str = "unknown",
    creation_date: str = "",
) -> str:
    src_path = rec.get("workspace_path") or f"sources/{rec['rel_path']}"
    pii = rec.get("pii_warnings", [])
    assertions = atomic_assertions or ["- [pending_tagging | indeterminate | indeterminate] \"Pending structured assertion tagging\""]
    persons = mentioned_persons or ["- (Pending person/FAN-club entity extraction)"]
    lines = [
        "---",
        f"sha256: {yaml_escape(rec['sha256'])}",
        f"canonical_source_id: {yaml_escape(rec.get('research_id') or rec['id'])}",
        f"source_path: {yaml_escape(src_path)}",
        f"origin: {yaml_escape(rec.get('origin', 'user_archive'))}",
        f"review_status: {yaml_escape(rec.get('review_status', 'approved'))}",
        f"extractor_version: {yaml_escape(EXTRACTOR_VERSION)}",
        f"extraction_method: {yaml_escape(extraction_method)}",
        "evidence_explained:",
        f"  citation: {yaml_escape(citation or src_path)}",
        f"  source_layer: {yaml_escape(source_layer)}",
        f"  info_layer: {yaml_escape(info_layer)}",
        f"  informant: {yaml_escape(informant)}",
        f"  creation_date: {yaml_escape(creation_date)}",
        f"pii_warnings: {json.dumps(pii)}",
        "---",
        "",
        "## Verbatim Transcription / Visual Reading",
        verbatim_text.strip() or "(No text extracted)",
        "",
        "## Atomic Assertions",
        *assertions,
        "",
        "## Mentioned Persons & FAN-Club Associates",
        *persons,
        "",
    ]
    return "\n".join(lines)


def build_thumbs_for_record(workspace: str, rec: dict, thumbs_dir: str) -> list[str]:
    """Generate <=90KB grayscale thumbnails in 02_extractions/thumbs/ for visual inspection."""
    src_full = os.path.join(workspace, rec.get("workspace_path") or f"sources/{rec['rel_path']}")
    short = rec["sha256"][:12]
    created: list[str] = []

    if not os.path.isfile(src_full):
        return created

    # Unpacked media from docx/doc/zip takes priority if present
    for idx, media_path in enumerate(rec.get("extracted_media", [])[:4], 1):
        if os.path.isfile(media_path):
            dst = os.path.join(thumbs_dir, f"{short}_m{idx}.jpg")
            try:
                thumbs.make_thumb(media_path, dst, page=1, max_dim=950, max_kb=90)
                created.append(os.path.relpath(dst, workspace).replace("\\", "/"))
            except Exception:
                pass

    status = rec.get("status", "")
    magic = rec.get("magic", "")
    ext = rec.get("norm_ext", "")

    if status in ("image_doc_priority", "image_photo_likely") or magic in ("jpeg", "png", "gif", "tiff", "webp", "bmp"):
        dst = os.path.join(thumbs_dir, f"{short}_p1.jpg")
        try:
            thumbs.make_thumb(src_full, dst, page=1, max_dim=950, max_kb=90)
            created.append(os.path.relpath(dst, workspace).replace("\\", "/"))
            # Add left/right crops for ultra-wide double-page ledgers
            w = rec.get("width") or 0
            h = rec.get("height") or 0
            if w >= 2400 and h > 0 and (w / h) >= 1.25:
                for q in ("left", "right"):
                    qdst = os.path.join(thumbs_dir, f"{short}_{q}.jpg")
                    thumbs.make_thumb(src_full, qdst, page=1, max_dim=950, max_kb=90, crop_box=thumbs.QUADRANTS[q])
                    created.append(os.path.relpath(qdst, workspace).replace("\\", "/"))
        except Exception:
            pass
    elif magic == "pdf" or ext == ".pdf":
        pages = min(max(int(rec.get("pages") or 1), 1), 6)
        for p in range(1, pages + 1):
            dst = os.path.join(thumbs_dir, f"{short}_p{p}.jpg")
            try:
                thumbs.make_thumb(src_full, dst, page=p, max_dim=950, max_kb=90)
                created.append(os.path.relpath(dst, workspace).replace("\\", "/"))
            except Exception:
                break
    return created


def guess_mime(path: str, magic: str = "") -> str:
    m_map = {
        "pdf": "application/pdf",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "gif": "image/gif",
        "tiff": "image/tiff",
        "webp": "image/webp",
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "isobmff": "audio/mp4",
    }
    if magic in m_map:
        return m_map[magic]
    mt, _ = mimetypes.guess_type(path)
    return mt or "application/octet-stream"


def call_gemini_multimodal(api_key: str, model: str, file_paths: list[tuple[str, str]], prompt: str) -> dict:
    parts: list[dict] = [{"text": prompt}]
    for fpath, mime in file_paths:
        with open(fpath, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})

    body = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }).encode("utf-8")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    last_err = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** (attempt + 1))
                continue
            raise
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise
    raise RuntimeError(f"Gemini API failed: {last_err}")


def extract_via_gemini(workspace: str, rec: dict, thumbs_rel: list[str], api_key: str, model: str) -> str:
    src_full = os.path.join(workspace, rec.get("workspace_path") or f"sources/{rec['rel_path']}")
    size = os.path.getsize(src_full) if os.path.isfile(src_full) else 0
    payload_files: list[tuple[str, str]] = []

    if rec.get("status") == "audio" and size <= 18 * 1024 * 1024:
        payload_files.append((src_full, guess_mime(src_full, rec.get("magic", ""))))
    elif rec.get("magic") == "pdf" and size <= 15 * 1024 * 1024 and (rec.get("pages") or 1) <= 10:
        payload_files.append((src_full, "application/pdf"))
    elif thumbs_rel:
        for tr in thumbs_rel[:6]:
            payload_files.append((os.path.join(workspace, tr), "image/jpeg"))
    elif size <= 15 * 1024 * 1024:
        payload_files.append((src_full, guess_mime(src_full, rec.get("magic", ""))))

    if not payload_files:
        raise RuntimeError("No payload files available for Gemini extraction")

    prompt = (
        "You are a forensic genealogy paleographer and archivist. "
        "Transcribe ALL legible text verbatim (or transcribe spoken audio with speaker labels). "
        "For illegible handwriting write [illegible]. Return strict JSON with keys: "
        '{"verbatim_text": str, "citation": str, "source_layer": "original|derivative|authored|indeterminate", '
        '"info_layer": "primary|secondary|primary_mixed|indeterminate", "informant": str, "creation_date": str, '
        '"atomic_assertions": [str], "mentioned_persons": [str]}. '
        "Format each atomic_assertion as '[claim_type | info_layer | direct|indirect] \"quote\" (locator: ...)'. "
        f"Source filename context (do NOT trust blindly if document differs): {rec['rel_path']}"
    )
    parsed = call_gemini_multimodal(api_key, model, payload_files, prompt)
    return render_extraction_md(
        rec=rec,
        extraction_method=f"gemini_api:{model}",
        verbatim_text=parsed.get("verbatim_text", ""),
        atomic_assertions=[f"- {a}" if not str(a).startswith("- ") else str(a) for a in parsed.get("atomic_assertions", [])],
        mentioned_persons=[f"- {p}" if not str(p).startswith("- ") else str(p) for p in parsed.get("mentioned_persons", [])],
        citation=parsed.get("citation", ""),
        source_layer=parsed.get("source_layer", "indeterminate"),
        info_layer=parsed.get("info_layer", "indeterminate"),
        informant=parsed.get("informant", "unknown"),
        creation_date=parsed.get("creation_date", ""),
    )


def detect_gemini_cli() -> str:
    """Return path to authenticated `gemini-api` CLI if available, else empty string."""
    candidates = [
        shutil.which("gemini-api") or "",
        os.path.expanduser("~/.local/bin/gemini-api"),
    ]
    bin_path = next((c for c in candidates if c and os.path.isfile(c) and os.access(c, os.X_OK)), "")
    if not bin_path:
        return ""
    try:
        res = subprocess.run([bin_path, "whoami"], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return ""
        out = res.stdout or ""
        # Require at least one configured credential (not both unset)
        has_key = "--api-key" in out and not re.search(r"--api-key\s+\[unset\s*\]", out)
        has_tok = "--access-token" in out and not re.search(r"--access-token\s+\[unset\s*\]", out)
        return bin_path if (has_key or has_tok) else ""
    except Exception:
        return ""


def probe_audio_duration_sec(path: str) -> float | None:
    """Best-effort audio duration probe using ffprobe or macOS afinfo."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            res = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=15,
            )
            if res.returncode == 0 and res.stdout.strip():
                return float(res.stdout.strip())
        except Exception:
            pass
    afinfo = shutil.which("afinfo")
    if afinfo:
        try:
            res = subprocess.run([afinfo, path], capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if "estimated duration" in line:
                        return float(line.split(":", 1)[1].strip().split()[0])
        except Exception:
            pass
    return None


def parse_json_lenient(text: str) -> dict:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else {}
            except Exception:
                return {}
        return {}


def _fmt_mmss(total_sec: int) -> str:
    m, s = divmod(max(0, total_sec), 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def extract_via_gemini_cli_audio(workspace: str, rec: dict, gemini_cli: str) -> str:
    """Two-stage audio extraction via `gemini-api transcribe` + `gemini-api analyze`.

    Uses `ffmpeg` (when available) to normalize non-MP3/WAV containers (e.g. `.m4a` /
    `audio/mp4`, which the Interactions API rejects by URI) and segment recordings >14 min
    into 14-min mono 16 kHz 32 kbps MP3 chunks (~3.3 MB each) so every chunk stays well
    within `gemini-3.5-transcribe`'s inline size, token limit, and 15-min speaker-label cap.
    """
    src_full = os.path.join(workspace, rec.get("workspace_path") or f"sources/{rec['rel_path']}")
    if not os.path.isfile(src_full):
        raise RuntimeError(f"Audio file not found: {src_full}")

    size = os.path.getsize(src_full)
    mime = guess_mime(src_full, rec.get("magic", ""))
    dur = probe_audio_duration_sec(src_full)
    ffmpeg_bin = shutil.which("ffmpeg") or ""
    chunk_sec = 840  # 14 minutes (< 15 min speaker-diarization limit & < transcribe token limit)

    needs_transcode_or_split = bool(
        ffmpeg_bin
        and (
            mime not in ("audio/mpeg", "audio/wav")
            or size > 13_500_000
            or (dur is not None and dur > chunk_sec)
            or not os.path.splitext(src_full)[1]
        )
    )

    def transcribe_one_file(fpath: str, fmime: str, est_dur: float | None, out_path: str) -> str:
        fsize = os.path.getsize(fpath)
        need_up = (fsize > 13_500_000) or (not os.path.splitext(fpath)[1])
        uploaded_uri = ""
        try:
            if need_up:
                up_cmd = [gemini_cli, "files", "upload", fpath, "--wait", "--mime-type", fmime]
                up_res = subprocess.run(up_cmd, capture_output=True, text=True, timeout=360)
                if up_res.returncode != 0:
                    raise RuntimeError(f"files upload failed: {(up_res.stderr or up_res.stdout).strip()[:300]}")
                for line in reversed(up_res.stdout.splitlines()):
                    line = line.strip()
                    if line.startswith("files/"):
                        uploaded_uri = line
                        break
                if not uploaded_uri:
                    raise RuntimeError(f"files upload returned no files/<id>: {up_res.stdout.strip()[:200]}")
                tr_in = uploaded_uri
            else:
                tr_in = fpath

            use_no_speakers = (est_dur is not None and est_dur > 870) or (est_dur is None and fsize > 15_000_000)

            def run_tr(no_speakers: bool) -> subprocess.CompletedProcess:
                cmd = [gemini_cli, "transcribe", "-i", tr_in, "--format", "md", "--out", out_path]
                if no_speakers:
                    cmd.append("--no-speakers")
                return subprocess.run(cmd, capture_output=True, text=True, timeout=600)

            tr_res = run_tr(use_no_speakers)
            if tr_res.returncode != 0 and not use_no_speakers:
                tr_res = run_tr(True)
            if tr_res.returncode != 0 or not os.path.isfile(out_path):
                raise RuntimeError(f"transcribe failed: {(tr_res.stderr or tr_res.stdout).strip()[:300]}")
            with open(out_path, "r", encoding="utf-8", errors="replace") as tf:
                return tf.read().strip()
        finally:
            if uploaded_uri:
                try:
                    subprocess.run([gemini_cli, "files", "delete", uploaded_uri], capture_output=True, text=True, timeout=30)
                except Exception:
                    pass

    with tempfile.TemporaryDirectory() as td:
        chunk_files: list[tuple[str, str, float | None, int]] = []
        if needs_transcode_or_split:
            seg_pattern = os.path.join(td, "chunk_%03d.mp3")
            ff_cmd = [
                ffmpeg_bin, "-v", "error", "-y", "-i", src_full,
                "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
                "-f", "segment", "-segment_time", str(chunk_sec), "-reset_timestamps", "1",
                seg_pattern,
            ]
            ff_res = subprocess.run(ff_cmd, capture_output=True, text=True, timeout=300)
            if ff_res.returncode != 0:
                raise RuntimeError(f"ffmpeg transcode failed: {(ff_res.stderr or ff_res.stdout).strip()[:300]}")
            segs = sorted(
                os.path.join(td, fn) for fn in os.listdir(td)
                if fn.startswith("chunk_") and fn.endswith(".mp3")
            )
            if not segs:
                raise RuntimeError("ffmpeg produced no audio segments")
            for idx, sp in enumerate(segs):
                c_dur = probe_audio_duration_sec(sp)
                chunk_files.append((sp, "audio/mpeg", c_dur, idx * chunk_sec))
        else:
            chunk_files.append((src_full, mime, dur, 0))

        transcript_parts: list[str] = []
        multi = len(chunk_files) > 1
        for idx, (cpath, cmime, cdur, offset_sec) in enumerate(chunk_files, 1):
            c_out = os.path.join(td, f"transcript_{idx:03d}.md")
            part_txt = transcribe_one_file(cpath, cmime, cdur, c_out)
            if multi:
                end_sec = offset_sec + int(cdur or chunk_sec)
                transcript_parts.append(
                    f"### Segment {idx} ({_fmt_mmss(offset_sec)}–{_fmt_mmss(end_sec)})\n\n{part_txt}"
                )
            else:
                transcript_parts.append(part_txt)

        transcript = "\n\n".join(p for p in transcript_parts if p).strip()
        out_md = os.path.join(td, "transcript_combined.md")
        with open(out_md, "w", encoding="utf-8") as cf:
            cf.write(transcript)

        # Stage 2: Extract structured Evidence Explained metadata, assertions & FAN-club persons
        parsed: dict = {}
        if transcript:
            struct_prompt = (
                "You are a forensic genealogy archivist. Analyze this audio transcript and return ONLY strict JSON "
                "(no markdown prose outside JSON) with keys: "
                '{"citation": str, "source_layer": "original|derivative|authored|indeterminate", '
                '"info_layer": "primary|secondary|primary_mixed|indeterminate", "informant": str, "creation_date": str, '
                '"atomic_assertions": [str], "mentioned_persons": [str]}. '
                "Format each atomic_assertion as '[claim_type | info_layer | direct|indirect] \"short quote\" (locator: MM:SS)'. "
                "Format each mentioned_person as 'Full Name (role: speaker / subject / relative / associate)'. "
                "Never invent facts not present in the transcript. "
                f"Source path context (verify against transcript): {rec['rel_path']}"
            )
            an_cmd = [gemini_cli, "analyze", "-i", out_md, struct_prompt]
            try:
                an_res = subprocess.run(an_cmd, capture_output=True, text=True, timeout=240)
                if an_res.returncode == 0 and an_res.stdout.strip():
                    parsed = parse_json_lenient(an_res.stdout)
            except Exception:
                parsed = {}

    assertions = [
        f"- {a}" if not str(a).startswith("- ") else str(a)
        for a in (parsed.get("atomic_assertions") or [])
    ] or None
    persons = [
        f"- {p}" if not str(p).startswith("- ") else str(p)
        for p in (parsed.get("mentioned_persons") or [])
    ] or None

    return render_extraction_md(
        rec=rec,
        extraction_method="gemini_api_cli:transcribe",
        verbatim_text=transcript,
        atomic_assertions=assertions,
        mentioned_persons=persons,
        citation=parsed.get("citation") or "",
        source_layer=parsed.get("source_layer") or "original",
        info_layer=parsed.get("info_layer") or "primary_mixed",
        informant=parsed.get("informant") or "Audio speaker(s) (verify from transcript)",
        creation_date=parsed.get("creation_date") or "",
    )


def extract_via_whisper(workspace: str, rec: dict, whisper_bin: str) -> str:
    src_full = os.path.join(workspace, rec.get("workspace_path") or f"sources/{rec['rel_path']}")
    with tempfile.TemporaryDirectory() as td:
        cmd = [whisper_bin, src_full, "--output_format", "txt", "--output_dir", td]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or f"whisper exited {res.returncode}")
        txts = [f for f in os.listdir(td) if f.endswith(".txt")]
        if not txts:
            raise RuntimeError("whisper produced no transcript")
        with open(os.path.join(td, txts[0]), "r", encoding="utf-8", errors="replace") as f:
            transcript = f.read()
    return render_extraction_md(
        rec=rec,
        extraction_method="whisper_cli",
        verbatim_text=transcript,
        source_layer="original",
        info_layer="primary_mixed",
        informant="Audio speaker (verify identity from recording)",
    )


def main():
    parser = argparse.ArgumentParser(description="Resumable eager 100% media & text extraction cache builder.")
    parser.add_argument("--workspace", required=True, help="Family workspace root")
    parser.add_argument("--include-text", action="store_true", help="Also populate cache stubs for plain text-extracted records")
    parser.add_argument("--no-gemini", action="store_true", help="Disable Gemini API even if GEMINI_API_KEY is set")
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers for Gemini/thumbnail prep")
    parser.add_argument("--limit", type=int, default=0, help="Optional max media items to process this run (0 = all)")
    args = parser.parse_args()

    ws = os.path.abspath(args.workspace)
    cat_dir = os.path.join(ws, "01_catalog")
    manifest_path = os.path.join(cat_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        print(f"ERROR: manifest not found at {manifest_path}. Run `gw ingest` first.", file=sys.stderr)
        sys.exit(1)

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    by_hash_dir = os.path.join(ws, "02_extractions", "by_hash")
    thumbs_dir = os.path.join(ws, "02_extractions", "thumbs")
    os.makedirs(by_hash_dir, exist_ok=True)
    os.makedirs(thumbs_dir, exist_ok=True)

    api_key = "" if args.no_gemini else os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_cli = "" if args.no_gemini else detect_gemini_cli()
    model = os.environ.get("GW_GEMINI_MODEL", "gemini-helium").strip()
    whisper_bin = shutil.which("whisper") or ""

    records = manifest.get("files", [])
    cached_skip = 0
    text_cached = 0
    media_targets: list[dict] = []

    for rec in records:
        if rec.get("is_duplicate"):
            continue
        short = rec["sha256"][:12]
        cache_path = os.path.join(by_hash_dir, f"{short}.md")
        existing_ver = parse_frontmatter_version(cache_path)
        if existing_ver == EXTRACTOR_VERSION:
            cached_skip += 1
            continue

        if needs_media_extraction(rec):
            media_targets.append(rec)
        elif args.include_text and rec.get("status") == "extracted":
            raw_txt = ""
            tp = rec.get("text_path")
            if tp and os.path.isfile(os.path.join(cat_dir, tp)):
                with open(os.path.join(cat_dir, tp), "r", encoding="utf-8", errors="replace") as tf:
                    raw_txt = tf.read()
            md = render_extraction_md(rec, extraction_method="deterministic_text", verbatim_text=raw_txt)
            with open(cache_path, "w", encoding="utf-8") as cf:
                cf.write(md)
            text_cached += 1

    if args.limit > 0:
        media_targets = media_targets[: args.limit]

    # Pre-generate <=90KB thumbnails for visual items
    thumbs_by_hash: dict[str, list[str]] = {}
    for rec in media_targets:
        if rec.get("status") != "audio":
            thumbs_by_hash[rec["sha256"]] = build_thumbs_for_record(ws, rec, thumbs_dir)

    gemini_done = 0
    gemini_cli_audio_done = 0
    whisper_done = 0
    subagent_queue: list[dict] = []
    errors: list[dict] = []

    def process_one(rec: dict) -> tuple[str, str, str]:
        short = rec["sha256"][:12]
        cache_path = os.path.join(by_hash_dir, f"{short}.md")
        tlist = thumbs_by_hash.get(rec["sha256"], [])
        if rec.get("status") == "audio" and gemini_cli:
            md = extract_via_gemini_cli_audio(ws, rec, gemini_cli)
            with open(cache_path, "w", encoding="utf-8") as cf:
                cf.write(md)
            return ("gemini_cli_audio", rec["id"], "")
        if api_key:
            md = extract_via_gemini(ws, rec, tlist, api_key, model)
            with open(cache_path, "w", encoding="utf-8") as cf:
                cf.write(md)
            return ("gemini", rec["id"], "")
        if rec.get("status") == "audio" and whisper_bin:
            md = extract_via_whisper(ws, rec, whisper_bin)
            with open(cache_path, "w", encoding="utf-8") as cf:
                cf.write(md)
            return ("whisper", rec["id"], "")
        return ("queue", rec["id"], "")

    use_pool = bool(media_targets and (api_key or (gemini_cli and any(r.get("status") == "audio" for r in media_targets))))
    if use_pool:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {pool.submit(process_one, rec): rec for rec in media_targets}
            for fut in concurrent.futures.as_completed(futs):
                rec = futs[fut]
                try:
                    kind, _, _ = fut.result()
                    if kind == "gemini":
                        gemini_done += 1
                    elif kind == "gemini_cli_audio":
                        gemini_cli_audio_done += 1
                    elif kind == "whisper":
                        whisper_done += 1
                    elif kind == "queue":
                        subagent_queue.append({
                            "id": rec["id"],
                            "sha256": rec["sha256"],
                            "cache_target": f"02_extractions/by_hash/{rec['sha256'][:12]}.md",
                            "source_path": rec.get("workspace_path") or f"sources/{rec['rel_path']}",
                            "status": rec.get("status"),
                            "flags": rec.get("flags", []),
                            "thumbs": thumbs_by_hash.get(rec["sha256"], []),
                        })
                except Exception as e:
                    errors.append({"id": rec["id"], "rel_path": rec["rel_path"], "error": str(e)[:200]})
                    subagent_queue.append({
                        "id": rec["id"],
                        "sha256": rec["sha256"],
                        "cache_target": f"02_extractions/by_hash/{rec['sha256'][:12]}.md",
                        "source_path": rec.get("workspace_path") or f"sources/{rec['rel_path']}",
                        "status": rec.get("status"),
                        "flags": rec.get("flags", []),
                        "thumbs": thumbs_by_hash.get(rec["sha256"], []),
                    })
    else:
        for rec in media_targets:
            try:
                kind, _, _ = process_one(rec)
                if kind == "whisper":
                    whisper_done += 1
                elif kind == "queue":
                    subagent_queue.append({
                        "id": rec["id"],
                        "sha256": rec["sha256"],
                        "cache_target": f"02_extractions/by_hash/{rec['sha256'][:12]}.md",
                        "source_path": rec.get("workspace_path") or f"sources/{rec['rel_path']}",
                        "status": rec.get("status"),
                        "flags": rec.get("flags", []),
                        "thumbs": thumbs_by_hash.get(rec["sha256"], []),
                    })
            except Exception as e:
                errors.append({"id": rec["id"], "rel_path": rec["rel_path"], "error": str(e)[:200]})
                subagent_queue.append({
                    "id": rec["id"],
                    "sha256": rec["sha256"],
                    "cache_target": f"02_extractions/by_hash/{rec['sha256'][:12]}.md",
                    "source_path": rec.get("workspace_path") or f"sources/{rec['rel_path']}",
                    "status": rec.get("status"),
                    "flags": rec.get("flags", []),
                    "thumbs": thumbs_by_hash.get(rec["sha256"], []),
                })

    queue_path = os.path.join(cat_dir, "media_subagent_queue.json")
    batches = [subagent_queue[i : i + 3] for i in range(0, len(subagent_queue), 3)]
    with open(queue_path, "w", encoding="utf-8") as qf:
        json.dump({
            "extractor_version": EXTRACTOR_VERSION,
            "pending_count": len(subagent_queue),
            "batches_of_3": batches,
            "errors": errors,
        }, qf, indent=2)

    print(
        f"MEDIA EXTRACT COMPLETE: cached_skip={cached_skip}, text_cached={text_cached}, "
        f"gemini_done={gemini_done}, gemini_cli_audio_done={gemini_cli_audio_done}, "
        f"whisper_done={whisper_done}, subagent_queued={len(subagent_queue)}, errors={len(errors)}"
    )


if __name__ == "__main__":
    main()
