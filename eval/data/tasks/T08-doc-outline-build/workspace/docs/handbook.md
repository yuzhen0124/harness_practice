# Engineering Handbook

## Getting Started

This handbook covers the daily workflow of the platform team. Read the first
section before touching any deployment.

### Prerequisites

You need Python 3.11 or newer and Docker Desktop running in Linux mode.

### First Run

Clone the repository and run the bootstrap script exactly once.

```bash
python tools/bootstrap.py --profile dev
```

## Deployment

Deployments go through the release pipeline and never from a laptop.

### Environment

Each environment has its own credentials file kept outside the repository.

### Rollback

A rollback must be triggered within ten minutes of a failed release.

## Monitoring

Dashboards are grouped by service and refreshed every minute.

### Metrics

The four golden signals are latency, traffic, errors and saturation.

### Alerts

Every alert must link to a runbook. Alerts without a runbook are deleted.

## Troubleshooting

Start from the log directory and confirm the build identifier first.

### Log Locations

Application logs live under var/log and are rotated every night.

### Common Failures

Most failures come from stale credentials or a port that is already bound.
