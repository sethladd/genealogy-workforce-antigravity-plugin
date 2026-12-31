#!/usr/bin/env python3
"""
Unified CLI Entrypoint (`gw`) for the `genealogy-workforce` plugin.

Subcommands:
  init | ingest | sync-sources | media-extract | thumb | sync-state | score-check |
  verify | build-story | workbench | export-gedcom | log-search |
  add-research-source | decision
"""
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)


def dispatch(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help"):
        print(
            "Usage: gw.py <subcommand> [args...]\n\n"
            "Subcommands:\n"
            "  init                  Initialize non-destructive workspace directories\n"
            "  ingest                Zero-loss content-addressed ingestion of sources/ + research_sources/\n"
            "  sync-sources          Reconcile moved, renamed, added, modified, or deleted files in sources/\n"
            "  media-extract         Resumable eager 100% media & text cache extraction\n"
            "  thumb                 Generate <=90KB grayscale JPEG thumbnail\n"
            "  sync-state            Replay human_input/decisions.jsonl, sync DAG & dashboards\n"
            "  score-check           Validate GPS 0-100 arithmetic & BCG DNA plausibility\n"
            "  verify                Run zero-tolerance release gate & PII warning check\n"
            "  build-story           Generate static read-only Family Story & Tree site\n"
            "  workbench             Build/serve localhost Researcher Workbench\n"
            "  export-gedcom         Export canonical SSoT to GEDCOM 7.0\n"
            "  log-search            Check or append to anti-duplication search_log.jsonl\n"
            "  log-critic            Record an Independent Blind Critic review in 04_audit/blind_critic_reviews.jsonl\n"
            "  add-research-source   Intake external artifact into research_sources/\n"
            "  decision              Append a human decision and replay state\n"
        )
        return

    cmd, rest = argv[0], argv[1:]
    sys.argv = [f"gw {cmd}"] + rest

    if cmd == "init":
        import state_graph
        sys.argv = ["gw init", "init"] + rest
        state_graph.main()
    elif cmd == "ingest":
        import ingest
        ingest.main()
    elif cmd == "sync-sources":
        import source_registry
        source_registry.main(rest)
    elif cmd == "media-extract":
        import media_extract
        media_extract.main()
    elif cmd == "thumb":
        import thumbs
        thumbs.main()
    elif cmd == "sync-state":
        import state_graph
        sys.argv = ["gw sync-state", "sync-state"] + rest
        state_graph.main()
    elif cmd == "decision":
        import state_graph
        sys.argv = ["gw decision", "decision"] + rest
        state_graph.main()
    elif cmd == "score-check":
        import gps_math
        gps_math.main()
    elif cmd == "verify":
        import verify
        verify.main()
    elif cmd == "build-story":
        import build_story_site
        build_story_site.main()
    elif cmd == "workbench":
        import workbench_server
        workbench_server.main()
    elif cmd == "export-gedcom":
        import export_gedcom
        export_gedcom.main()
    elif cmd == "log-search":
        import research_io
        sys.argv = ["gw log-search", "log-search"] + rest
        research_io.main()
    elif cmd == "log-critic":
        import research_io
        sys.argv = ["gw log-critic", "log-critic"] + rest
        research_io.main()
    elif cmd == "add-research-source":
        import research_io
        sys.argv = ["gw add-research-source", "add-research-source"] + rest
        research_io.main()
    else:
        print(f"ERROR: Unknown subcommand '{cmd}'. Run `gw.py --help`.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    dispatch(sys.argv[1:])
