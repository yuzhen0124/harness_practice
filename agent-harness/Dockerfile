FROM python:3.12-slim-bookworm

# No third-party Python dependency is required; the task toolchain is what the
# agent uses through `bash`.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       bash ca-certificates git libsqlite3-0 ripgrep sqlite3 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --user-group --shell /bin/bash agent

COPY agent_harness /opt/agent-harness/agent_harness
COPY entrypoint.sh /opt/agent-harness/entrypoint.sh

ENV PYTHONPATH=/opt/agent-harness \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN chmod 0755 /opt/agent-harness/entrypoint.sh

USER 1000:1000
WORKDIR /workspace

ENTRYPOINT ["/opt/agent-harness/entrypoint.sh"]
