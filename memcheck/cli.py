"""CLI entrypoint for MemCheck."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from memcheck.bench import load_scenarios, run_benchmark
from memcheck.extract_scenarios import write_scenarios_file
from memcheck.gate import evaluate_gate, extract_git_diff
from memcheck.lifecycle import compute_memory_health, supersede_capsule
from memcheck.llm_bench import run_llm_benchmark
from memcheck.meko_client import LocalCapsuleBackend, MekoConfig, MekoMcpBackend
from memcheck.models import CapsuleStore, VerdictStatus
from memcheck.oracle import RepoOracle
from memcheck.reviewer import review_workspace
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
    gate_p.add_argument("--meko-datapack", default="", help="Log receipt & trace to live Meko datapack UUID")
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
    serve_p.add_argument("--meko-datapack", default="", help="Optional live Meko datapack UUID")
    serve_p.add_argument("--scenarios", type=Path, default=None, help="Optional scenarios JSON for /api/bench")

    bench_p = sub.add_parser("bench", help="Run 4-arm paired benchmark")
    bench_p.add_argument("repo", type=Path, help="Path to target git repository")
    bench_p.add_argument("--scenarios", type=Path, required=True, help="Scenarios JSON file")
    bench_p.add_argument("--json", action="store_true", help="Output JSON report")
    bench_p.add_argument("--markdown", action="store_true", help="Output Markdown table")

    ext_p = sub.add_parser("extract-scenarios", help="Mine git history into benchmark scenarios")
    ext_p.add_argument("repo", type=Path, help="Path to target git repository")
    ext_p.add_argument("--out", type=Path, required=True, help="Output scenarios JSON path")
    ext_p.add_argument("--max-commits", type=int, default=100)
    ext_p.add_argument("--max-scenarios", type=int, default=30)

    rev_p = sub.add_parser("review", help="Run PR reviewer (Strata Qwen + MemCheck gate)")
    rev_p.add_argument("repo", type=Path, help="Path to target git repository")
    rev_p.add_argument("--store", type=Path, default=Path("capsules.json"))
    rev_p.add_argument("--staged", action="store_true")
    rev_p.add_argument("--cite", action="append", default=[])
    rev_p.add_argument("--no-llm", action="store_true", help="Use deterministic fallback only")
    rev_p.add_argument("--meko-datapack", default="", help="Optional live Meko datapack UUID")
    rev_p.add_argument("--json", action="store_true", help="Output JSON verdict")

    llm_p = sub.add_parser("llm-bench", help="Run 4-arm LLM-in-the-loop benchmark via Strata")
    llm_p.add_argument("repo", type=Path, help="Path to target git repository")
    llm_p.add_argument("--scenarios", type=Path, required=True, help="Scenarios JSON file")
    llm_p.add_argument("--json", action="store_true", help="Output JSON report")

    health_p = sub.add_parser("health", help="Print memory store health summary")
    health_p.add_argument("repo", type=Path, help="Path to target git repository")
    health_p.add_argument("--store", type=Path, default=Path("capsules.json"))
    health_p.add_argument("--json", action="store_true")

    init_p = sub.add_parser("init", help="Initialize capsules.json and optional pre-commit hook")
    init_p.add_argument("repo", type=Path, help="Path to target git repository")
    init_p.add_argument("--store", type=Path, default=Path("capsules.json"))
    init_p.add_argument("--hook", action="store_true", help="Install git pre-commit hook")

    sync_p = sub.add_parser("sync", help="Push capsules.json into a live Meko datapack")
    sync_p.add_argument("--store", type=Path, default=Path("capsules.json"))
    sync_p.add_argument("--meko-datapack", required=True, help="Target Meko datapack UUID")
    sync_p.add_argument("--kb", action="append", default=[], type=Path, help="Optional KB doc(s) to upload")

    sup_p = sub.add_parser("supersede", help="Deprecate a stale capsule and add its replacement")
    sup_p.add_argument("repo", type=Path, help="Path to target git repository")
    sup_p.add_argument("--store", type=Path, default=Path("capsules.json"))
    sup_p.add_argument("--old-id", required=True)
    sup_p.add_argument("--new-id", required=True)
    sup_p.add_argument("--claim", required=True)
    sup_p.add_argument("--author", default="agent")
    sup_p.add_argument("--type", dest="assertion_type", required=True)
    sup_p.add_argument("--target", required=True)
    sup_p.add_argument("--symbol", default="")
    sup_p.add_argument("--pattern", default="")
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
    meko_datapack: str = "",
) -> int:
    store = CapsuleStore.load(store_path)
    diff = extract_git_diff(repo, staged=staged)
    receipt = evaluate_gate(repo, store.capsules, diff, cited_ids=cited_ids)

    if meko_datapack:
        backend = MekoMcpBackend(MekoConfig(datapack_id=meko_datapack))
        receipt_json = json.dumps(receipt.to_dict(), indent=2)
        backend.log_decision_trace(
            input_text=f"memcheck gate on {len(diff.changed_files)} changed file(s)",
            output_text=f"Decision: {receipt.decision}",
            plan="Verify cited and relevant capsules against live repository state.",
            reasoning="; ".join(receipt.blocked_reasons or receipt.stale_warnings or ["All checked rules current."]),
            metadata={"memcheck_receipt": receipt.to_dict()},
        )
        backend.put_artifact(f"receipt-{receipt.commit_sha[:8]}.json", receipt_json)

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
        return _cmd_gate(
            args.repo,
            args.store,
            args.staged,
            args.cite,
            args.json,
            meko_datapack=args.meko_datapack,
        )
    if args.command == "serve":
        server = create_server(
            args.repo,
            args.store,
            host=args.host,
            port=args.port,
            meko_datapack_id=args.meko_datapack or None,
            scenarios_path=args.scenarios,
        )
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
        elif args.markdown:
            ora = report["oracle"]
            print(
                f"**Oracle vs Git Truth:** P={ora['precision']:.4f} · R={ora['recall']:.4f} · "
                f"F1={ora['f1']:.4f} (tp={ora['tp']}, fp={ora['fp']}, fn={ora['fn']}, tn={ora['tn']})\n"
            )
            print("| Arm | Compliance | Compliant/Total | Contamination@5 | Avg Items | Avg Tokens |")
            print("|---|---:|---:|---:|---:|---:|")
            for arm in report["arms"]:
                print(
                    f"| `{arm['arm']}` | {arm['compliance_rate']:.2%} | "
                    f"{arm['compliant']}/{arm['total']} | {arm['contamination_at_5']:.2%} | "
                    f"{arm['context_items_avg']:.2f} | {arm['context_tokens_avg']:.1f} |"
                )
            ci = report["paired_delta_ci"]
            print(
                f"\nExact McNemar p (C vs D): `{report['mcnemar_p_c_vs_d']}` · "
                f"Paired Delta 95% CI (D - C): `[{ci[0]:+.4f}, {ci[1]:+.4f}]`"
            )
        else:
            ora = report["oracle"]
            print(
                f"Oracle: P={ora['precision']:.4f} R={ora['recall']:.4f} F1={ora['f1']:.4f} "
                f"(tp={ora['tp']} fp={ora['fp']} fn={ora['fn']} tn={ora['tn']})"
            )
            for arm in report["arms"]:
                print(
                    f"{arm['arm']:14s} | compliance={arm['compliance_rate']:.2%} "
                    f"({arm['compliant']}/{arm['total']}) | Contamination@5={arm['contamination_at_5']:.2%} "
                    f"| items={arm['context_items_avg']:.2f} tokens={arm['context_tokens_avg']:.1f}"
                )
            ci = report["paired_delta_ci"]
            print(
                f"Exact McNemar p (C vs D): {report['mcnemar_p_c_vs_d']} | "
                f"95% CI (D-C): [{ci[0]:+.4f}, {ci[1]:+.4f}]"
            )
        return 0
    if args.command == "extract-scenarios":
        count = write_scenarios_file(
            args.repo,
            args.out,
            max_commits=args.max_commits,
            max_scenarios=args.max_scenarios,
        )
        print(f"Extracted {count} scenario(s) to {args.out}")
        return 0
    if args.command == "review":
        backend = (
            MekoMcpBackend(MekoConfig(datapack_id=args.meko_datapack))
            if args.meko_datapack
            else LocalCapsuleBackend(args.store)
        )
        verdict = review_workspace(
            args.repo,
            args.store,
            backend,
            staged=args.staged,
            cited_ids=args.cite,
            use_llm=not args.no_llm,
        )
        if args.json:
            print(json.dumps(verdict.to_dict(), indent=2))
        else:
            print(f"[{verdict.action}] ({verdict.model_used}) {verdict.summary}")
        return 0 if verdict.action == "APPROVE" else 1
    if args.command == "llm-bench":
        scenarios = load_scenarios(args.scenarios)
        report = run_llm_benchmark(args.repo, scenarios)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for arm in report["arms"]:
                print(
                    f"{arm['arm']:12s} | compliance={arm['compliance_rate']:.2%} "
                    f"| stale_adopt={arm['stale_adoption_rate']:.2%} "
                    f"| prompt_tok={arm['avg_prompt_tokens']:.1f}"
                )
            print(f"Exact McNemar p (C vs D): {report['mcnemar_p_c_vs_d']}")
        return 0
    if args.command == "health":
        store = CapsuleStore.load(args.store)
        summary = compute_memory_health(args.repo, store.capsules)
        if args.json:
            print(json.dumps(summary.to_dict(), indent=2))
        else:
            print(
                f"total={summary.total} current={summary.current} invalid={summary.invalid} "
                f"coverage={summary.assertion_coverage_pct}% stale_rate={summary.stale_rate_pct}%"
            )
        return 0
    if args.command == "init":
        store_file = args.store if args.store.is_absolute() else (args.repo / args.store)
        if not store_file.exists():
            CapsuleStore([]).save(store_file)
            print(f"Created {store_file}")
        if args.hook:
            hooks_dir = args.repo / ".git" / "hooks"
            hooks_dir.mkdir(parents=True, exist_ok=True)
            hook_path = hooks_dir / "pre-commit"
            hook_path.write_text(
                f"#!/usr/bin/env sh\npython3 -m memcheck.cli gate . --store {store_file.name} --staged\n",
                encoding="utf-8",
            )
            hook_path.chmod(0o755)
            print(f"Installed pre-commit hook at {hook_path}")
        return 0
    if args.command == "sync":
        store = CapsuleStore.load(args.store)
        backend = MekoMcpBackend(MekoConfig(datapack_id=args.meko_datapack))
        for cap in store.capsules:
            backend.add_capsule(cap)
        for kb_path in args.kb:
            backend.upload_knowledge_file(kb_path)
        print(
            f"Synced {len(store.capsules)} capsule(s) and {len(args.kb)} KB file(s) "
            f"to Meko datapack {args.meko_datapack}"
        )
        return 0
    if args.command == "supersede":
        from memcheck.models import Assertion

        store = CapsuleStore.load(args.store)
        params: dict[str, str] = {}
        if args.symbol:
            params["symbol"] = args.symbol
        if args.pattern:
            params["pattern"] = args.pattern
        new_cap = supersede_capsule(
            args.repo,
            store,
            old_id=args.old_id,
            new_id=args.new_id,
            new_claim=args.claim,
            author=args.author,
            new_assertion=Assertion(args.assertion_type, args.target, params),
        )
        store.save(args.store)
        print(f"Superseded '{args.old_id}' -> '{new_cap.id}' ({new_cap.trust_tier.value})")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
