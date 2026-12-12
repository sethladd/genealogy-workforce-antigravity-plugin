#!/usr/bin/env python3
"""
Resumable Eager 100% Content-Addressed Media & Text Cache Extractor (`gw media-extract`).

Keyed by source SHA-256 (`02_extractions/by_hash/<sha256_12>.md`) so each unique file
is extracted ONCE regardless of duplicates or incremental re-runs.

Extraction modes (gracefully ordered):
1. `GEMINI_API_KEY` set (unless `--no-gemini`): parallel REST API calls to Gemini
   (`GW_GEMINI_MODEL`, default `gemini-2.5-flash`) using inline base64 payloads
   (or downscaled JPEG/PDF page renders via `thumbs.py` for oversized files).
2. Local `whisper` CLI on PATH (for audio when Gemini API is absent).
3. Fallback queue (`01_catalog/media_subagent_queue.json`) + <=90KB thumbnails in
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
    model = os.environ.get("GW_GEMINI_MODEL", "gemini-2.5-flash").strip()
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
    whisper_done = 0
    subagent_queue: list[dict] = []
    errors: list[dict] = []

    def process_one(rec: dict) -> tuple[str, str, str]:
        short = rec["sha256"][:12]
        cache_path = os.path.join(by_hash_dir, f"{short}.md")
        tlist = thumbs_by_hash.get(rec["sha256"], [])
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

    if api_key and media_targets:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {pool.submit(process_one, rec): rec for rec in media_targets}
            for fut in concurrent.futures.as_completed(futs):
                rec = futs[fut]
                try:
                    kind, _, _ = fut.result()
                    if kind == "gemini":
                        gemini_done += 1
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
        f"gemini_done={gemini_done}, whisper_done={whisper_done}, subagent_queued={len(subagent_queue)}, errors={len(errors)}"
    )


if __name__ == "__main__":
    main()
