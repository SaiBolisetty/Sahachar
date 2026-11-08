"""Replay the test set against the assistant and score it. No person judges anything.

  .venv/Scripts/python scripts/replay.py                       every authored case
  .venv/Scripts/python scripts/replay.py --only tailor         id, business or tag containing "tailor"
  .venv/Scripts/python scripts/replay.py --stored              also the examples owners have answered
  .venv/Scripts/python scripts/replay.py --out run.json        keep the full results
  .venv/Scripts/python scripts/replay.py --baseline run.json   what broke and what got fixed since
  .venv/Scripts/python scripts/replay.py --thinking low        try another setting without editing .env
  .venv/Scripts/python scripts/replay.py --repeat 3 --min 0.9  the model is not deterministic; fail under 90%

Authored cases run on throwaway businesses that are deleted afterwards. Stored examples are
replayed dry: nothing is executed. It calls the live model and costs a few rupees a run.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def arguments() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Replay the test set against the assistant.")
    p.add_argument("--only", action="append", default=[], help="keep cases whose id, business or tag contains this")
    p.add_argument("--stored", action="store_true", help="also replay the examples owners answered")
    p.add_argument("--out", help="write the full results to this JSON file")
    p.add_argument("--baseline", help="compare with the results of an earlier run")
    p.add_argument("--model", help="override GEMINI_MODEL for this run")
    p.add_argument("--thinking", help="override GEMINI_THINKING_LEVEL for this run (minimal, low, medium, high)")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--min", type=float, default=0.0, help="exit with an error under this pass rate")
    p.add_argument("--quiet", action="store_true", help="only the summary")
    return p.parse_args()


async def main(args: argparse.Namespace) -> int:
    # Settings are read once, so overrides go into the environment before anything is imported.
    if args.model:
        os.environ["GEMINI_MODEL"] = args.model
    if args.thinking:
        os.environ["GEMINI_THINKING_LEVEL"] = args.thinking
    from channels.agent import Agent
    from channels.brain_client import Brain
    from evals import harness
    from mcp_server.server import build_server
    from mcp_server.state import AppState

    started = time.time()
    app = await AppState.create()
    if app.chat is None:
        print("Vertex AI is not configured, so there is no model to replay against.")
        await app.close()
        return 2
    brain = Brain(server=build_server(app))
    await brain.start()
    agent = Agent(app.settings, brain, app.chat)
    businesses, cases = harness.load_cases()
    if args.only:
        cases = [c for c in cases if any(
            o.lower() in " ".join([c["id"], c["business"], *harness._as_list(c.get("tags"))]).lower() for o in args.only)]
    jobs = []
    for n in range(args.repeat):
        for case in cases:
            run = {**case, "id": case["id"] if args.repeat == 1 else f"{case['id']}#{n + 1}"}
            jobs.append(lambda run=run: harness.run_case(app, brain, agent, run, businesses[run["business"]]))
    if args.stored:
        rows = await harness.stored_cases(app)
        print(f"{len(rows)} stored examples with a saved context")
        jobs += [lambda row=row: harness.run_stored(brain, app.settings, app.chat, row) for row in rows]
    print(f"replaying {len(jobs)} cases on {app.settings.gemini_model}"
          f" (thinking: {app.settings.gemini_thinking_level or 'model default'})")

    def progress(o: harness.Outcome) -> None:
        if not args.quiet:
            print(("  pass  " if o.passed else "  FAIL  ") + o.id, flush=True)

    try:
        await agent.warm()
        outcomes = await harness.run_many(jobs, args.concurrency, progress)
        await app.drain()
    finally:
        await brain.stop()
        await app.close()

    failed = [o for o in outcomes if not o.passed]
    for o in failed:
        print(f"\nFAIL {o.id}  [{o.business}]")
        for said in o.said:
            print(f"  owner     : {said}")
        print(f"  assistant : " + o.reply.replace("\n", "\n              "))
        print(f"  calls     : {', '.join(o.calls) or 'none'}")
        for line in o.state:
            print(f"  saved     : {line}")
        for failure in o.failures:
            print(f"  WRONG     : {failure}")
    summary = harness.summarize(outcomes)
    print(f"\n{summary['passed']}/{summary['cases']} passed ({summary['pass_rate']:.0%})"
          f" | reply median {summary['ms_median']} ms, p90 {summary['ms_p90']} ms,"
          f" first output median {summary['first_ms_median']} ms"
          f" | {summary['llm_calls_avg']} model calls per case | cost ₹{summary['cost_inr_total']}")
    print("  " + "  ".join(f"{k} {v}" for k, v in summary["by_group"].items()))
    if args.repeat > 1:
        by_case: dict[str, list[bool]] = {}
        for o in outcomes:
            by_case.setdefault(o.id.split("#")[0], []).append(o.passed)
        flaky = sorted(k for k, v in by_case.items() if len(set(v)) > 1)
        print(f"  unstable across repeats: {', '.join(flaky) or 'none'}")
    if args.baseline:
        diff = harness.compare(outcomes, json.loads(Path(args.baseline).read_text(encoding="utf-8")))
        print(f"  against {args.baseline}: regressed {diff['regressed'] or 'none'}; fixed {diff['fixed'] or 'none'};"
              f" new {len(diff['new'])}")
    if args.out:
        Path(args.out).write_text(json.dumps(harness.to_json(outcomes, app.settings, started), ensure_ascii=False,
                                             indent=1, default=str), encoding="utf-8")
        print(f"  results written to {args.out}")
    return 0 if summary["pass_rate"] >= args.min else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main(arguments())))
