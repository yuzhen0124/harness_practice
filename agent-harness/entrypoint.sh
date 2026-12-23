#!/usr/bin/env bash
# One-shot container wrapper.
#
# Defaults follow the HarnessBench-style mount contract (/workspace, /trace,
# /state) but every path can be overridden through HARNESSBENCH_* variables or
# by passing the CLI flags after the image name.
#
#   docker run --rm -v "$PWD/work:/workspace" -v "$PWD/out:/trace" \
#     -v "$PWD/config.json:/run/harness/config.json:ro" \
#     -v "$PWD/prompt.txt:/run/harness/prompt.txt:ro" \
#     agent-harness:0.1.0
set -uo pipefail

workspace="${HARNESSBENCH_WORKSPACE:-/workspace}"
trace="${HARNESSBENCH_TRACE:-/trace}"
state="${HARNESSBENCH_STATE:-/state}"
prompt="${HARNESSBENCH_PROMPT:-}"
config="${HARNESSBENCH_CONFIG:-}"

export HOME="${state}/home"
export PYTHONPATH="/opt/agent-harness${PYTHONPATH:+:${PYTHONPATH}}"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUNBUFFERED=1

mkdir -p "${HOME}" "${trace}" "${workspace}" 2>/dev/null || true

arguments=(--workspace "${workspace}" --trace "${trace}")
if [ -n "${prompt}" ]; then
  arguments+=(--prompt-file "${prompt}")
fi
if [ -n "${config}" ]; then
  arguments+=(--config "${config}")
fi

python3 -m agent_harness "${arguments[@]}" "$@"
status=$?

chmod -R a+rX "${workspace}" "${trace}" 2>/dev/null || true
exit "${status}"
