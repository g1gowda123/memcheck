"""CLI entrypoint for MemCheck."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from memcheck.bench import load_scenarios, run_benchmark
from memcheck.gate import evaluate_gate, extract_git_diff
from memcheck.models import CapsuleStore, VerdictStatus
from memcheck.oracle import RepoOracle
from memcheck.server import create_server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memcheck",
        description="Live-repo grounded act-time memory verification for coding agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    audit_p = sub.add_parser("audit", help="Audit a capsule store against a live repo")
    audit_p.add_argument("repo", type=Path, help="Path to target git repository")
    audit_p.add_argument(
        "--store",
        type=Path,
        default=Path("capsules.json"),
        help="Path to capsule store JSON (default: capsules.json)",
    )
    audit_p.add_argument("--json", action="store_true", help="Output JSON report")

    gate_p = sub.add_parser("gate", help="Gate workspace/staged diff against live memories")
    gate_p.add_argument("repo", type=Path, help="Path to target git repository")
    gate_p.add_argument(
        "--store",
        type=Path,
        default=Path("capsules.json"),
        help="Path to capsule store JSON (default: capsules.json)",
    )
    gate_p.add_argument("--staged", action="store_true", help="Check staged changes only")
    gate_p.add_argument("--cite", action="append", default=[], help="Cited capsule ID(s)")
    gate_p.add_argument("--json", action="store_true", help="Output JSON receipt")

    serve_p = sub.add_parser("serve", help="Start the live demo web UI")
    serve_p.add_argument("repo", type=Path, help="Path to target git repository")
    serve_p.add_argument(
        "--store",
        type=Path,
        default=Path("capsules.json"),
        help="Path to capsule store JSON (default: capsules.json)",
    )
    serve_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")

    bench_p = sub.add_parser("bench", help="Run 4-arm paired benchmark")
    bench_p.add_argument("repo", type=Path, help="Path to target git repository")
    bench_p.add_argument("--scenarios", type=Path, required=True, help="Scenarios JSON file")
    bench_p.add_argument("--json", action="store_true", help="Output JSON report")
    return parser


def _cmd_audit(repo: Path, store_path: Path, as_json: bool) -> int:
    store = CapsuleStore.load(store_path)
    oracle = RepoOracle(repo)
    results = oracle.audit(store.capsules)

    counts = {status.value: 0 for status in VerdictStatus}
    for res in results:
        counts[res.status.value] += 1

    if as_json:
        payload = {
            "repo": str(repo.resolve()),
            "summary": counts,
            "results": [
                {
                    "capsule_id": r.capsule_id,
                    "status": r.status.value,
                    "reason": r.reason,
                    "commit_sha": r.commit_sha,
                    "evidence": r.evidence,
                }
                for r in results
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        for res in results:
            print(f"[{res.status.value}] {res.capsule_id}: {res.reason}")
        print(
            "Summary: "
            + ", ".join(f"{k}={v}" for k, v in counts.items() if v > 0)
        )

    has_failures = any(
        r.status in {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}
        for r in results
    )
    return 1 if has_failures else 0


def _cmd_gate(
    repo: Path,
    store_path: Path,
    staged: bool,
    cited_ids: list[str],
    as_json: bool,
) -> int:
    store = CapsuleStore.load(store_path)
    diff = extract_git_diff(repo, staged=staged)
    receipt = evaluate_gate(repo, store.capsules, diff, cited_ids=cited_ids)

    if as_json:
        print(json.dumps(receipt.to_dict(), indent=2))
    else:
        print(f"Decision: {receipt.decision} (commit {receipt.commit_sha[:8]})")
        for reason in receipt.blocked_reasons:
            print(f"  [BLOCK] {reason}")
        for warn in receipt.stale_warnings:
            print(f"  [WARN]  {warn}")
    return 0 if receipt.decision == "ALLOW" else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "audit":
        return _cmd_audit(args.repo, args.store, args.json)
    if args.command == "gate":
        return _cmd_gate(args.repo, args.store, args.staged, args.cite, args.json)
    if args.command == "serve":
        server = create_server(args.repo, args.store, host=args.host, port=args.port)
        print(f"MemCheck Live Demo running at http://{args.host}:{args.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.shutdown()
        return 0
    if args.command == "bench":
        scenarios = load_scenarios(args.scenarios)
        report = run_benchmark(args.repo, scenarios)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for arm in report["arms"]:
                print(
                    f"{arm['arm']:14s} | compliance={arm['compliance_rate']:.2%} "
                    f"({arm['compliant']}/{arm['total']}) | Contamination@5={arm['contamination_at_5']:.2%}"
                )
            print(f"Exact McNemar p (C vs D): {report['mcnemar_p_c_vs_d']}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
