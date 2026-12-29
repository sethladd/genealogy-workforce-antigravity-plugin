"""
run_workflow script: Incremental Dirty-Set Rebuild (after remote sources/ syncs, moves,
additions, deletions, or Workbench decisions).

Args:
  workspace (str): Absolute path to family genealogy workspace
"""
import json
import os

ws = args["workspace"]
plugin_dir = os.path.expanduser("~/.gemini/config/plugins/genealogy-workforce")
gw = os.path.join(plugin_dir, "cli", "gw.py")

phase("Reconcile sources/, Media-Extract & Replay Human Decisions")
out = await call_tool(
    "run_command",
    CommandLine=f'python3 "{gw}" sync-sources --workspace "{ws}" && python3 "{gw}" media-extract --workspace "{ws}" --include-text --workers 4',
    toolSummary="Reconcile sources and extract media",
)
log(out)

queue_path = os.path.join(ws, "01_catalog", "media_subagent_queue.json")
if os.path.isfile(queue_path):
    with open(queue_path, "r", encoding="utf-8") as qf:
        qdata = json.load(qf)
    batches = qdata.get("batches_of_3", [])
    if batches:
        log(f"Dispatching {len(batches)} remaining visual/media batch(es) to gw-extractor...")
        await parallel(
            batches,
            lambda batch: agent(
                f"Workspace: {ws}\nExtract each queued item in this batch into its `cache_target` (`02_extractions/by_hash/<sha12>.md`) following `{plugin_dir}/references/schemas.md`. Inspect only the pre-generated `thumbs` (<=90KB) via `read_file`.\nBatch:\n{json.dumps(batch, indent=2)}",
                schema={"type": "array", "items": {"type": "string"}},
                role="Media Extractor",
                type_name="gw-extractor",
                model="flash",
            ),
        )

sync_out = await call_tool("run_command", CommandLine=f'python3 "{gw}" sync-state --workspace "{ws}"', toolSummary="Sync state DAG")
log(sync_out)

with open(os.path.join(ws, "01_catalog", "state.json"), "r", encoding="utf-8") as sf:
    st = json.load(sf)

if st.get("dirty_hashes") or st.get("dirty_people"):
    phase("Dirty-Set Re-Synthesis")
    await agent(
        f"Workspace: {ws}\n"
        f"New/modified dirty hashes detected: {st.get('dirty_hashes', [])}\n"
        f"Affected people (new, modified, or tombstoned sources): {st.get('dirty_people', [])}\n"
        f"Cited missing/superseded hashes: {st.get('cited_missing_hashes', [])}\n"
        f"Update only affected entity pages, claims, DNA matches (always include sha256), contradictions, and proof arguments while respecting all `human_locked: true` flags and preserving tombstoned citations cleanly. Always create target files (`PA-###`, `X-###`, `C-####`, `P-####`) before referencing their IDs in prose. Run `gw.py score-check`, `gw.py sync-state`, and `gw.py verify`.",
        schema={"type": "string"},
        role="Incremental Re-Synthesizer",
        type_name="gw-synthesizer",
    )

phase("Verify & Republish")
pub = await call_tool("run_command", CommandLine=f'python3 "{gw}" verify --workspace "{ws}" && python3 "{gw}" build-story --workspace "{ws}" && python3 "{gw}" workbench --workspace "{ws}" --build-only && python3 "{gw}" export-gedcom --workspace "{ws}"', toolSummary="Verify and republish derived views")
log(pub)
