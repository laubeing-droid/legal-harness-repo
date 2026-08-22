"""Dashboard CLI — command-line interface for the Command Center.

Usage:
    python -m tools.workflow-tools.dashboard.cli summary [--days N]
    python -m tools.workflow-tools.dashboard.cli agents
    python -m tools.workflow-tools.dashboard.cli gates
    python -m tools.workflow-tools.dashboard.cli cost [--days N]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Resolve state root
_HOME = Path.home()
_STATE_ROOT = _HOME / ".workbuddy" / "state" / "legal-harness"

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard import Dashboard  # noqa: E402


def cmd_summary(args: argparse.Namespace) -> None:
    dash = Dashboard(_STATE_ROOT)
    summary = dash.run_summary(days=args.days)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def cmd_agents(args: argparse.Namespace) -> None:
    dash = Dashboard(_STATE_ROOT)
    perf = dash.agent_performance()
    if not perf:
        print("No agent data found.")
        return
    print(f"{'Agent':<30} {'Total':>6} {'Pass':>6} {'Block':>6} {'Error':>6} {'Pass%':>8} {'Block%':>8}")
    print("-" * 90)
    for name, stats in perf.items():
        print(
            f"{name:<30} {stats['total']:>6} {stats['pass']:>6} "
            f"{stats['block']:>6} {stats['error']:>6} "
            f"{stats['pass_rate'] * 100:>7.1f}% {stats['block_rate'] * 100:>7.1f}%"
        )


def cmd_gates(args: argparse.Namespace) -> None:
    dash = Dashboard(_STATE_ROOT)
    gates = dash.gate_analytics()
    if not gates:
        print("No gate data found.")
        return
    print(f"{'Gate':<30} {'Total':>6} {'Pass':>6} {'Block':>6} {'Pass%':>8} {'Block%':>8}")
    print("-" * 80)
    for name, stats in gates.items():
        print(
            f"{name:<30} {stats['total']:>6} {stats['pass']:>6} "
            f"{stats['block']:>6} "
            f"{stats['pass_rate'] * 100:>7.1f}% {stats['block_rate'] * 100:>7.1f}%"
        )


def cmd_cost(args: argparse.Namespace) -> None:
    dash = Dashboard(_STATE_ROOT)
    cost = dash.cost_summary(days=args.days)
    print(json.dumps(cost, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="dashboard",
        description="Command Center — analytics and insights for legal AI operations",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # summary
    p_summary = sub.add_parser("summary", help="Run summary for the last N days")
    p_summary.add_argument("--days", type=int, default=30, help="Number of days (default: 30)")
    p_summary.set_defaults(func=cmd_summary)

    # agents
    p_agents = sub.add_parser("agents", help="Per-agent performance")
    p_agents.set_defaults(func=cmd_agents)

    # gates
    p_gates = sub.add_parser("gates", help="Gate analytics")
    p_gates.set_defaults(func=cmd_gates)

    # cost
    p_cost = sub.add_parser("cost", help="Cost summary")
    p_cost.add_argument("--days", type=int, default=30, help="Number of days (default: 30)")
    p_cost.set_defaults(func=cmd_cost)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
