"""Command Center: analytics, benchmarking, and insights for legal AI operations.

Features:
- Run analytics: success rate, block rate, average duration
- Agent performance: per-agent pass/block statistics
- Gate analytics: which gates fail most often
- Cost tracking: token usage and cost per run
- Trend analysis: performance over time
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


class Dashboard:
    """Command Center — analytics and insights for legal AI operations."""

    def __init__(self, state_root: Path) -> None:
        """Initialize from a state root directory.

        Expects run records under ``<state_root>/runs/`` as JSON files,
        each containing at least: run_id, timestamp, status, agents, gates,
        tokens, cost.
        """
        self.state_root = Path(state_root)
        self.runs_dir = self.state_root / "runs"

    # -- data loading -------------------------------------------------------

    def _load_runs(self, days: int | None = None) -> list[dict[str, Any]]:
        """Load run records from the runs directory."""
        if not self.runs_dir.exists():
            return []

        cutoff: datetime | None = None
        if days is not None:
            cutoff = datetime.now() - timedelta(days=days)

        runs: list[dict[str, Any]] = []
        for path in sorted(self.runs_dir.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue

            ts_str = record.get("timestamp")
            if ts_str and cutoff:
                try:
                    ts = datetime.fromisoformat(ts_str)
                    if ts < cutoff:
                        continue
                except ValueError:
                    pass

            runs.append(record)

        return runs

    # -- run summary --------------------------------------------------------

    def run_summary(self, days: int = 30) -> dict[str, Any]:
        """Aggregate summary of runs in the last N days."""
        runs = self._load_runs(days=days)

        total = len(runs)
        if total == 0:
            return {
                "total_runs": 0,
                "success_rate": 0.0,
                "block_rate": 0.0,
                "avg_duration_seconds": 0.0,
                "days": days,
            }

        success_count = sum(1 for r in runs if r.get("status") == "success")
        block_count = sum(1 for r in runs if r.get("status") == "blocked")

        durations: list[float] = []
        for r in runs:
            dur = r.get("duration_seconds")
            if dur is not None:
                durations.append(float(dur))

        return {
            "total_runs": total,
            "success_rate": round(success_count / total, 4),
            "block_rate": round(block_count / total, 4),
            "avg_duration_seconds": round(sum(durations) / len(durations), 2) if durations else 0.0,
            "days": days,
        }

    # -- agent performance --------------------------------------------------

    def agent_performance(self) -> dict[str, dict[str, Any]]:
        """Per-agent pass/block statistics."""
        runs = self._load_runs()

        stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "pass": 0, "block": 0, "error": 0}
        )

        for run in runs:
            agents = run.get("agents", {})
            if isinstance(agents, dict):
                for agent_name, agent_data in agents.items():
                    stats[agent_name]["total"] += 1
                    status = agent_data.get("status", "unknown")
                    if status == "pass":
                        stats[agent_name]["pass"] += 1
                    elif status == "block":
                        stats[agent_name]["block"] += 1
                    elif status == "error":
                        stats[agent_name]["error"] += 1
            elif isinstance(agents, list):
                for entry in agents:
                    name = entry.get("agent", "unknown")
                    stats[name]["total"] += 1
                    status = entry.get("status", "unknown")
                    if status == "pass":
                        stats[name]["pass"] += 1
                    elif status == "block":
                        stats[name]["block"] += 1
                    elif status == "error":
                        stats[name]["error"] += 1

        result: dict[str, dict[str, Any]] = {}
        for name, counts in stats.items():
            total = counts["total"]
            result[name] = {
                "total": total,
                "pass": counts["pass"],
                "block": counts["block"],
                "error": counts["error"],
                "pass_rate": round(counts["pass"] / total, 4) if total else 0.0,
                "block_rate": round(counts["block"] / total, 4) if total else 0.0,
            }

        return result

    # -- gate analytics -----------------------------------------------------

    def gate_analytics(self) -> dict[str, dict[str, Any]]:
        """Per-gate pass/block statistics."""
        runs = self._load_runs()

        stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "pass": 0, "block": 0}
        )

        for run in runs:
            gates = run.get("gates", {})
            if isinstance(gates, dict):
                for gate_name, gate_data in gates.items():
                    stats[gate_name]["total"] += 1
                    status = gate_data.get("status", "unknown")
                    if status == "pass":
                        stats[gate_name]["pass"] += 1
                    elif status == "block":
                        stats[gate_name]["block"] += 1
            elif isinstance(gates, list):
                for entry in gates:
                    name = entry.get("gate", "unknown")
                    stats[name]["total"] += 1
                    status = entry.get("status", "unknown")
                    if status == "pass":
                        stats[name]["pass"] += 1
                    elif status == "block":
                        stats[name]["block"] += 1

        result: dict[str, dict[str, Any]] = {}
        for name, counts in stats.items():
            total = counts["total"]
            result[name] = {
                "total": total,
                "pass": counts["pass"],
                "block": counts["block"],
                "pass_rate": round(counts["pass"] / total, 4) if total else 0.0,
                "block_rate": round(counts["block"] / total, 4) if total else 0.0,
            }

        # Sort by block rate descending (most problematic gates first)
        result = dict(
            sorted(result.items(), key=lambda kv: kv[1]["block_rate"], reverse=True)
        )
        return result

    # -- cost summary -------------------------------------------------------

    def cost_summary(self, days: int = 30) -> dict[str, Any]:
        """Token usage and cost summary for the last N days."""
        runs = self._load_runs(days=days)

        total_tokens = 0
        total_cost = 0.0
        per_model: dict[str, dict[str, float]] = defaultdict(
            lambda: {"tokens": 0, "cost": 0.0}
        )

        for run in runs:
            tokens = run.get("tokens", 0)
            cost = run.get("cost", 0.0)
            model = run.get("model", "unknown")

            total_tokens += tokens
            total_cost += cost
            per_model[model]["tokens"] += tokens
            per_model[model]["cost"] += cost

        return {
            "days": days,
            "total_tokens": total_tokens,
            "total_cost": round(total_cost, 4),
            "per_model": dict(per_model),
            "avg_cost_per_run": round(total_cost / len(runs), 4) if runs else 0.0,
        }

    # -- trend analysis -----------------------------------------------------

    def trend_analysis(self, metric: str, days: int = 30) -> list[dict[str, Any]]:
        """Daily trend for a given metric over the last N days.

        Supported metrics: success_rate, block_rate, total_runs, cost, tokens.
        """
        runs = self._load_runs(days=days)

        # Group runs by date
        by_date: dict[str, list[dict]] = defaultdict(list)
        for run in runs:
            ts = run.get("timestamp", "")
            date = ts[:10] if ts else "unknown"
            by_date[date].append(run)

        trends: list[dict[str, Any]] = []
        for date in sorted(by_date.keys()):
            day_runs = by_date[date]
            total = len(day_runs)
            success = sum(1 for r in day_runs if r.get("status") == "success")
            blocked = sum(1 for r in day_runs if r.get("status") == "blocked")
            cost = sum(r.get("cost", 0.0) for r in day_runs)
            tokens = sum(r.get("tokens", 0) for r in day_runs)

            entry: dict[str, Any] = {"date": date, "total_runs": total}
            if metric == "success_rate":
                entry["value"] = round(success / total, 4) if total else 0.0
            elif metric == "block_rate":
                entry["value"] = round(blocked / total, 4) if total else 0.0
            elif metric == "total_runs":
                entry["value"] = total
            elif metric == "cost":
                entry["value"] = round(cost, 4)
            elif metric == "tokens":
                entry["value"] = tokens
            else:
                entry["value"] = None
                entry["error"] = f"Unknown metric: {metric}"

            trends.append(entry)

        return trends
