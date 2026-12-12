"""
run_workflow script: Incremental Dirty-Set Rebuild (after new sources/ drops or Workbench decisions).

Args:
  workspace (str): Absolute path to family genealogy workspace
"""
import json
import os

ws = args["workspace"]
plugin_dir = os.path.expanduser("~/.gemini/config/plugins/genealogy-workforce")
gw = os.path.join(plugin_dir, "cli", "gw.py")

phase("Re-Ingest & Replay Human Decisions")
out = await call_tool("run_command", CommandLine=f'python3 "{gw}" ingest --workspace "{ws}" && python3 "{gw}" media-extract --workspace "{ws}" --include-text && python3 "{gw}" sync-state --workspace "{ws}"', toolSummary="Incremental ingest and sync")
log(out)

with open(os.path.join(ws, "01_catalog", "state.json"), "r", encoding="utf-8") as sf:
    st = json.load(sf)

if st.get("dirty_hashes") or st.get("dirty_people"):
    phase("Dirty-Set Re-Synthesis")
    await agent(
        f"Workspace: {ws}\nNew/dirty hashes detected: {st.get('dirty_hashes', [])}\nAffected people: {st.get('dirty_people', [])}\nUpdate only affected entity pages, claims, and contradictions while respecting all `human_locked: true` flags. Run `gw.py score-check` and `gw.py sync-state`.",
        schema={"type": "string"},
        role="Incremental Re-Synthesizer",
        type_name="gw-synthesizer",
    )

phase("Verify & Republish")
pub = await call_tool("run_command", CommandLine=f'python3 "{gw}" verify --workspace "{ws}" && python3 "{gw}" build-story --workspace "{ws}" && python3 "{gw}" workbench --workspace "{ws}" --build-only && python3 "{gw}" export-gedcom --workspace "{ws}"', toolSummary="Verify and republish derived views")
log(pub)
