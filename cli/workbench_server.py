#!/usr/bin/env python3
"""
Localhost Workflow Command Center & Researcher Workbench Server (`gw workbench`).

Builds the interactive Workflow & Researcher Workbench SPA in `06_published/workbench/`
and serves it on `127.0.0.1:<port>` with live endpoints that:
- Surface the 6-stage Genealogy Workforce workflow state & prioritized next actions
- Write human decisions atomically to `human_input/decisions.jsonl` and replay state
- Run safe local CLI operations (verify, sync-state, sync-sources, media-extract, rebuild,
  and optional Google Drive sync via workspace `scripts/pull_drive.sh`)
- Serve the static Family Story site (`/story/`), Audit Report (`/api/report`),
  GEDCOM 7.0 download (`/gedcom`), and source thumbnails (`/thumb/`).
"""
from __future__ import annotations

import argparse
import datetime
import functools
import http.server
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import build_story_site  # noqa: E402
import export_gedcom  # noqa: E402
import research_io  # noqa: E402
import state_graph  # noqa: E402
import workflow_status  # noqa: E402

UI_SRC_DIR = os.path.join(SCRIPT_DIR, "workbench_ui")
SHARED_UI_DIR = os.path.join(SCRIPT_DIR, "shared_ui")
GW_CLI = os.path.join(SCRIPT_DIR, "gw.py")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ACTION_LOCK = threading.Lock()


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def compile_workbench_state(workspace: str, include_verify: bool = True) -> dict:
    """Compile SSOT bundle enriched with provenance metadata, queued requests, and workflow status."""
    ws = os.path.abspath(workspace)
    bundle = build_story_site.compile_ssot_bundle(ws)
    people_by_id = {p.get("id", ""): p for p in bundle.get("people", []) if p.get("id")}
    bundle["research_sources"] = workflow_status.enrich_research_sources(
        ws, bundle.get("research_sources", []), people_by_id
    )
    bundle["research_requests"] = state_graph.read_jsonl(
        os.path.join(ws, "04_audit", "research_requests.jsonl")
    )
    bundle["workflow"] = workflow_status.compute_workflow_status(
        ws, bundle, include_verify=include_verify
    )
    return bundle


def build_workbench_assets(workspace: str, out_dir: str | None = None) -> str:
    ws = os.path.abspath(workspace)
    out = os.path.abspath(out_dir or os.path.join(ws, "06_published", "workbench"))
    os.makedirs(out, exist_ok=True)
    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(UI_SRC_DIR, fname)
        dst = os.path.join(out, fname)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Missing workbench UI asset: {src}")
        shutil.copy2(src, dst)
    md_src = os.path.join(SHARED_UI_DIR, "markdown.js")
    if os.path.isfile(md_src):
        shutil.copy2(md_src, os.path.join(out, "markdown.js"))
    return out


class WorkbenchHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, workspace: str, static_dir: str, **kwargs):
        self.workspace = workspace
        super().__init__(*args, directory=static_dir, **kwargs)

    def log_message(self, format, *args):
        pass

    def send_json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        if not raw.strip():
            return {}
        return json.loads(raw.decode("utf-8"))

    def _serve_safe_file(self, root_dir: str, rel_subpath: str, download_name: str | None = None):
        root_abs = os.path.abspath(root_dir)
        rel_clean = urllib.parse.unquote(rel_subpath).lstrip("/")
        if not rel_clean:
            rel_clean = "index.html"
        target = os.path.abspath(os.path.join(root_abs, rel_clean))
        if target != root_abs and not target.startswith(root_abs + os.sep):
            self.send_error(403, "Forbidden")
            return
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not os.path.isfile(target):
            self.send_error(404, "Not found")
            return
        ctype, _ = mimetypes.guess_type(target)
        if not ctype:
            ctype = "application/octet-stream"
        with open(target, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/state":
            self.send_json(200, compile_workbench_state(self.workspace))
            return

        if path == "/api/report":
            rep_path = os.path.join(self.workspace, "06_published", "AUDIT_REPORT.md")
            if not os.path.isfile(rep_path):
                self.send_json(200, {"exists": False, "markdown": "", "updated_at": None})
                return
            with open(rep_path, "r", encoding="utf-8", errors="replace") as rf:
                txt = rf.read()
            self.send_json(200, {
                "exists": True,
                "markdown": txt,
                "updated_at": workflow_status._iso_mtime(rep_path),
            })
            return

        if path.startswith("/api/extraction/"):
            short_hash = urllib.parse.unquote(path[len("/api/extraction/"):]).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{12}", short_hash):
                self.send_json(400, {"exists": False, "error": "Invalid source hash"})
                return
            ext_dir = os.path.abspath(os.path.join(self.workspace, "02_extractions", "by_hash"))
            target = os.path.abspath(os.path.join(ext_dir, f"{short_hash}.md"))
            if not target.startswith(ext_dir + os.sep) or not os.path.isfile(target):
                self.send_json(200, {"exists": False, "short_hash": short_hash, "markdown": ""})
                return
            with open(target, "r", encoding="utf-8", errors="replace") as ef:
                raw = ef.read()
            meta, body = state_graph.parse_md_frontmatter(target)
            # Extract nested evidence_explained fields cleanly without exposing internal pipeline tokens
            citation = ""
            source_layer = ""
            info_layer = ""
            informant = ""
            creation_date = ""
            if raw.startswith("---\n"):
                end_idx = raw.find("\n---\n", 4)
                if end_idx != -1:
                    fm_block = raw[4:end_idx]
                    for ln in fm_block.splitlines():
                        s = ln.strip()
                        if s.startswith("citation:"):
                            citation = s.split(":", 1)[1].strip().strip('"').strip("'")
                        elif s.startswith("source_layer:"):
                            source_layer = s.split(":", 1)[1].strip().strip('"').strip("'")
                        elif s.startswith("info_layer:"):
                            info_layer = s.split(":", 1)[1].strip().strip('"').strip("'")
                        elif s.startswith("informant:"):
                            informant = s.split(":", 1)[1].strip().strip('"').strip("'")
                        elif s.startswith("creation_date:"):
                            creation_date = s.split(":", 1)[1].strip().strip('"').strip("'")
            thumb_cand = f"{short_hash}_p1.jpg"
            thumb_path = os.path.join(self.workspace, "02_extractions", "thumbs", thumb_cand)
            self.send_json(200, {
                "exists": True,
                "short_hash": short_hash,
                "source_path": meta.get("source_path", ""),
                "citation": citation,
                "source_layer": source_layer,
                "info_layer": info_layer,
                "informant": informant,
                "creation_date": creation_date,
                "thumb": thumb_cand if os.path.isfile(thumb_path) else None,
                "markdown": body.strip(),
            })
            return

        if path == "/gedcom":
            ged_dir = os.path.join(self.workspace, "06_published")
            self._serve_safe_file(ged_dir, "family_tree.ged", download_name="family_tree.ged")
            return

        if path == "/story":
            self.send_response(301)
            self.send_header("Location", "/story/")
            self.end_headers()
            return

        if path.startswith("/story/"):
            story_dir = os.path.join(self.workspace, "06_published", "family_story")
            self._serve_safe_file(story_dir, path[len("/story/"):])
            return

        if path.startswith("/thumb/"):
            fname = os.path.basename(urllib.parse.unquote(path[len("/thumb/"):]))
            thumbs_dir = os.path.abspath(os.path.join(self.workspace, "02_extractions", "thumbs"))
            target = os.path.abspath(os.path.join(thumbs_dir, fname))
            if not target.startswith(thumbs_dir + os.sep) or not os.path.isfile(target):
                self.send_error(404, "Thumbnail not found")
                return
            with open(target, "rb") as tf:
                data = tf.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/decision":
                payload = self.read_json_body()
                if "action" not in payload:
                    self.send_json(400, {"error": "Missing 'action' field"})
                    return
                with ACTION_LOCK:
                    row = state_graph.append_decision(self.workspace, payload)
                    sync = state_graph.sync_state(self.workspace)
                self.send_json(200, {
                    "recorded": row,
                    "sync": sync,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/research-request":
                payload = self.read_json_body()
                ticket = payload.get("ticket_id", "")
                req_path = os.path.join(self.workspace, "04_audit", "research_requests.jsonl")
                os.makedirs(os.path.dirname(req_path), exist_ok=True)
                entry = {
                    "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "ticket_id": ticket,
                    "notes": payload.get("notes", ""),
                }
                with ACTION_LOCK:
                    with open(req_path, "a", encoding="utf-8") as rf:
                        rf.write(json.dumps(entry) + "\n")
                self.send_json(200, {
                    "queued": entry,
                    "prompt": f"Run gw-research-sprint on ticket {ticket} in workspace {self.workspace}",
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/log-critic":
                payload = self.read_json_body()
                if "score" not in payload or "blockers" not in payload:
                    self.send_json(400, {"ok": False, "error": "Missing 'score' or 'blockers' field"})
                    return
                with ACTION_LOCK:
                    recorded = research_io.append_critic_review(
                        workspace=self.workspace,
                        score=float(payload["score"]),
                        blockers=int(payload["blockers"]),
                        majors=int(payload.get("majors") or 0),
                        minors=int(payload.get("minors") or 0),
                        summary=str(payload.get("summary") or ""),
                        reviewer=str(payload.get("reviewer") or "gw-blind-critic"),
                    )
                self.send_json(200, {
                    "ok": True,
                    "recorded": recorded,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/sync-state":
                with ACTION_LOCK:
                    sync = state_graph.sync_state(self.workspace)
                self.send_json(200, {
                    "ok": True,
                    "sync": sync,
                    "output": json.dumps(sync, indent=2),
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/verify":
                with ACTION_LOCK:
                    vres = workflow_status.run_verify_structured(self.workspace)
                self.send_json(200, {
                    "ok": vres["passed"],
                    "verify": vres,
                    "output": vres["raw_output"],
                    "state": compile_workbench_state(self.workspace, include_verify=True),
                })
                return

            if path == "/api/rebuild":
                with ACTION_LOCK:
                    sync = state_graph.sync_state(self.workspace)
                    story = build_story_site.build_story_site(self.workspace)
                    ged_out = export_gedcom.export_gedcom(self.workspace)
                fresh_state = compile_workbench_state(self.workspace)
                report_note = (
                    "\nNote: 06_published/AUDIT_REPORT.md is an AI-authored narrative report and still needs a refresh via Antigravity (gw-publish-verify)."
                    if fresh_state.get("workflow", {}).get("counts", {}).get("report_stale")
                    else ""
                )
                self.send_json(200, {
                    "ok": True,
                    "sync": sync,
                    "story": story,
                    "gedcom": ged_out,
                    "output": (
                        f"State synced ({sync.get('replay', {}).get('decisions_applied', 0)} decisions replayed).\n"
                        f"Family Story site rebuilt ({story.get('people', 0)} people, {story.get('claims', 0)} claims).\n"
                        f"GEDCOM 7.0 exported to 06_published/family_tree.ged.{report_note}"
                    ),
                    "state": fresh_state,
                })
                return

            if path == "/api/sync-sources":
                payload = self.read_json_body()
                dry_run = bool(payload.get("dry_run", True))
                fast = bool(payload.get("fast", False))
                rebuild = bool(payload.get("rebuild", not dry_run))
                cmd = [sys.executable, GW_CLI, "sync-sources", "--workspace", self.workspace]
                if dry_run:
                    cmd.append("--dry-run")
                if fast:
                    cmd.append("--fast")
                if rebuild and not dry_run:
                    cmd.append("--rebuild")
                with ACTION_LOCK:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                combined = strip_ansi((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                self.send_json(200, {
                    "ok": proc.returncode == 0,
                    "dry_run": dry_run,
                    "returncode": proc.returncode,
                    "output": combined,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/media-extract":
                payload = self.read_json_body()
                use_gemini = bool(payload.get("use_gemini", False))
                cmd = [
                    sys.executable,
                    GW_CLI,
                    "media-extract",
                    "--workspace",
                    self.workspace,
                    "--include-text",
                ]
                if not use_gemini:
                    cmd.append("--no-gemini")
                with ACTION_LOCK:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                    state_graph.sync_state(self.workspace)
                combined = strip_ansi((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                self.send_json(200, {
                    "ok": proc.returncode == 0,
                    "returncode": proc.returncode,
                    "output": combined,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/deploy-story":
                deploy_script = os.path.abspath(
                    os.path.join(self.workspace, "scripts", "build_family_story_site.py")
                )
                firebase_json = os.path.abspath(os.path.join(self.workspace, "firebase.json"))
                firebaserc = os.path.abspath(os.path.join(self.workspace, ".firebaserc"))

                project_id = ""
                if os.path.isfile(firebaserc):
                    try:
                        with open(firebaserc, "r", encoding="utf-8") as f:
                            project_id = str((json.load(f).get("projects") or {}).get("default") or "").strip()
                    except Exception:
                        pass
                deploy_url = f"https://{project_id}.web.app" if project_id else ""

                if os.path.isfile(deploy_script):
                    cmd = [sys.executable, deploy_script, "--deploy"]
                elif os.path.isfile(firebase_json):
                    cmd = ["firebase", "deploy", "--only", "hosting", "--non-interactive"]
                    if project_id:
                        cmd.extend(["--project", project_id])
                else:
                    self.send_json(404, {
                        "ok": False,
                        "error": "No scripts/build_family_story_site.py or firebase.json found in this workspace.",
                    })
                    return

                env = dict(os.environ)
                env["NO_COLOR"] = "1"
                with ACTION_LOCK:
                    proc = subprocess.run(
                        cmd,
                        cwd=self.workspace,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                combined = strip_ansi((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                self.send_json(200, {
                    "ok": proc.returncode == 0,
                    "returncode": proc.returncode,
                    "deploy_url": deploy_url,
                    "output": combined,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            if path == "/api/pull-drive":
                script_path = os.path.abspath(os.path.join(self.workspace, "scripts", "pull_drive.sh"))
                if not os.path.isfile(script_path):
                    self.send_json(404, {
                        "ok": False,
                        "error": "No scripts/pull_drive.sh found in this workspace.",
                    })
                    return
                payload = self.read_json_body()
                dry_run = bool(payload.get("dry_run", True))
                copy_only = bool(payload.get("copy_only", False))
                fast = bool(payload.get("fast", False))
                cmd = ["bash", script_path]
                if dry_run:
                    cmd.append("--dry-run")
                if copy_only:
                    cmd.append("--copy")
                if fast:
                    cmd.append("--fast")
                env = dict(os.environ)
                env["NO_COLOR"] = "1"
                with ACTION_LOCK:
                    proc = subprocess.run(
                        cmd,
                        cwd=self.workspace,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=900,
                    )
                combined = strip_ansi((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                self.send_json(200, {
                    "ok": proc.returncode == 0,
                    "dry_run": dry_run,
                    "copy_only": copy_only,
                    "returncode": proc.returncode,
                    "output": combined,
                    "state": compile_workbench_state(self.workspace),
                })
                return

            self.send_json(404, {"error": "Unknown endpoint"})
        except subprocess.TimeoutExpired:
            self.send_json(504, {"ok": False, "error": "Operation timed out. Run it from your terminal for very large syncs."})
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})


def create_server(workspace: str, host: str = "127.0.0.1", port: int = 8765) -> http.server.ThreadingHTTPServer:
    ws = os.path.abspath(workspace)
    static_dir = build_workbench_assets(ws)
    handler = functools.partial(WorkbenchHandler, workspace=ws, static_dir=static_dir)
    return http.server.ThreadingHTTPServer((host, port), handler)


def main():
    parser = argparse.ArgumentParser(description="Build and serve localhost Genealogy Workflow & Researcher Workbench.")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--build-only", action="store_true", help="Only write static workbench assets without starting server")
    args = parser.parse_args()

    out = build_workbench_assets(args.workspace)
    if args.build_only:
        print(f"WORKBENCH ASSETS BUILT: {out}")
        return

    srv = create_server(args.workspace, args.host, args.port)
    print(f"RESEARCHER WORKBENCH SERVING at http://{args.host}:{srv.server_port} (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nWorkbench stopped.")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
