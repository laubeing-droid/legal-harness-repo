# Command Center (Dashboard)

Analytics, benchmarking, and agentic insights for legal AI operations.

## Overview

The Command Center reads run records from the legal AI system's state directory and provides analytics on agent performance, gate effectiveness, cost tracking, and trends over time. Inspired by Harvey AI's Command Center product architecture.

## Features

| Feature | Description |
|---------|-------------|
| **Run Summary** | Success rate, block rate, average duration for recent runs |
| **Agent Performance** | Per-agent pass/block/error statistics with rates |
| **Gate Analytics** | Per-gate pass/block rates, sorted by most problematic |
| **Cost Tracking** | Token usage and cost aggregation, per-model breakdown |
| **Trend Analysis** | Daily time-series for any supported metric |

## Data Source

Run records are expected as JSON files under:

```
~/.workbuddy/state/legal-harness/runs/
```

Each run record should contain:

| Field | Type | Description |
|-------|------|-------------|
| `run_id` | str | Unique run identifier |
| `timestamp` | str (ISO) | Run start time |
| `status` | str | `success`, `blocked`, or `error` |
| `duration_seconds` | float | Run duration |
| `agents` | dict/list | Per-agent status records |
| `gates` | dict/list | Per-gate status records |
| `tokens` | int | Total tokens consumed |
| `cost` | float | Total cost (USD) |
| `model` | str | Model identifier |

## Usage

### Python API

```python
from pathlib import Path
from dashboard import Dashboard

dash = Dashboard(Path.home() / ".workbuddy/state/legal-harness")

# Run summary (last 30 days)
summary = dash.run_summary(days=30)

# Agent performance
agents = dash.agent_performance()

# Gate analytics (most problematic first)
gates = dash.gate_analytics()

# Cost summary
cost = dash.cost_summary(days=7)

# Trend: daily success rate over last 14 days
trend = dash.trend_analysis("success_rate", days=14)
```

### CLI

```bash
# Run summary
python cli.py summary --days 30

# Agent performance
python cli.py agents

# Gate analytics
python cli.py gates

# Cost summary
python cli.py cost --days 7
```

## Supported Trend Metrics

| Metric | Description |
|--------|-------------|
| `success_rate` | Daily success rate (0.0–1.0) |
| `block_rate` | Daily block rate (0.0–1.0) |
| `total_runs` | Number of runs per day |
| `cost` | Total cost per day |
| `tokens` | Total tokens consumed per day |
