"""
run_workflow script: Full End-to-End Genealogy Workforce Audit & Publish.

Args:
  workspace (str): Absolute path to family genealogy workspace containing sources/
  workers (int, optional): Parallel Gemini API workers for media-extract (default: 4)
"""
import json
import os

ws = args["workspace"]
workers = int(args.get("workers", 4))
plugin_dir = os.path.expanduser("~/.gemini/config/plugins/genealogy-workforce")
gw = os.path.join(plugin_dir, "cli", "gw.py")

phase("Phase 1-2: Deterministic Ingestion & Eager 100% Extraction")
out_init = await call_tool("run_command", CommandLine=f'python3 "{gw}" init --workspace "{ws}" && python3 "{gw}" ingest --workspace "{ws}" && python3 "{gw}" media-extract --workspace "{ws}" --include-text --workers {workers}', toolSummary="Ingest and extract media")
log(out_init)

queue_path = os.path.join(ws, "01_catalog", "media_subagent_queue.json")
if os.path.isfile(queue_path):
    with open(queue_path, "r", encoding="utf-8") as qf:
        qdata = json.load(qf)
    batches = qdata.get("batches_of_3", [])
    if batches:
        log(f"Dispatching {len(batches)} visual/audio batch(es) to gw-extractor...")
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

phase("Phase 3-4: Global Synthesis, DNA Correlation & GPS Audit")
syn_res = await agent(
    f"Workspace: {ws}\nRead `{plugin_dir}/skills/gw-synthesize-audit/SKILL.md` and `{plugin_dir}/references/gps-and-dna-rubric.md`. Synthesize ALL cached extractions in `{ws}/02_extractions/by_hash/`, `human_input/testimony.md`, and `human_input/goals.md` into `03_knowledge/` and `04_audit/` (always creating target `PA-###`/`X-###`/`C-####`/`P-####` records before referencing them in prose). Run `python3 \"{gw}\" score-check --workspace \"{ws}\"`, `python3 \"{gw}\" sync-state --workspace \"{ws}\"`, and `python3 \"{gw}\" verify --workspace \"{ws}\"`.",
    schema={"type": "object", "properties": {"people": {"type": "integer"}, "claims": {"type": "integer"}, "contradictions": {"type": "integer"}}},
    role="Global Synthesizer & Auditor",
    type_name="gw-synthesizer",
)
log(f"Synthesis result: {syn_res}")

phase("Phase 5-6: Verification Gate, Blind Critic & Publish")
verify_out = await call_tool("run_command", CommandLine=f'python3 "{gw}" verify --workspace "{ws}"', toolSummary="Run mechanical verification gate")
log(verify_out)

critic = await agent(
    f"Workspace: {ws}\nFollow `{plugin_dir}/references/blind-critic-checklist.md`. Spot-check claims, contradictions, >=3 rendered thumbnails via `gw.py thumb`, DNA plausibility, human locks, and zero-jargon compliance. Return score (0-10) and blockers.",
    schema={"type": "object", "properties": {"score": {"type": "number"}, "blockers": {"type": "array", "items": {"type": "string"}}, "summary": {"type": "string"}}, "required": ["score", "blockers"]},
    role="Independent Blind Critic",
    type_name="gw-blind-critic",
)
log(f"Blind Critic verdict: {critic}")
if critic["score"] < 9.0 or critic["blockers"]:
    raise RuntimeError(f"Blind Critic rejected release: score={critic['score']}, blockers={critic['blockers']}")

pub_out = await call_tool("run_command", CommandLine=f'python3 "{gw}" build-story --workspace "{ws}" && python3 "{gw}" workbench --workspace "{ws}" --build-only && python3 "{gw}" export-gedcom --workspace "{ws}"', toolSummary="Publish Story Site, Workbench & GEDCOM")
log(pub_out)
