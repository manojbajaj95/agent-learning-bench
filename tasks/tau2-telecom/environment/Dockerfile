FROM public.ecr.aws/docker/library/python:3.12-slim

ARG TAU2_COMMIT=fc0055dc4e0a316c3f83133267fbd6faaa770992

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       sudo git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 2000 --create-home --shell /bin/bash agent

RUN python3 -m venv /opt/tau2-telecom/venv \
    && /opt/tau2-telecom/venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/tau2-telecom/venv/bin/pip install --no-cache-dir \
       "tau2 @ git+https://github.com/sierra-research/tau2-bench.git@${TAU2_COMMIT}"

COPY tau2_adapter/ /opt/tau2-telecom/tau2_adapter/
COPY admin.py manifest.json /opt/tau2-telecom/
COPY data/ /opt/tau2-telecom/data/
COPY public.py /usr/local/libexec/tau2-telecom-public
COPY telecom /usr/local/bin/telecom

RUN chmod 755 /usr/local/libexec/tau2-telecom-public /usr/local/bin/telecom \
    && printf '%s\n' \
       'Defaults:agent env_reset, !setenv' \
       'Defaults!/usr/local/libexec/tau2-telecom-public env_keep += "OPENAI_API_KEY ANTHROPIC_API_KEY OPENROUTER_API_KEY GEMINI_API_KEY AZURE_API_KEY AZURE_API_BASE AZURE_API_VERSION TAU2_USER_LLM TAU2_USER_LLM_ARGS TAU2_FEEDBACK_MODE TAU2_SEED"' \
       'agent ALL=(root) NOPASSWD: /usr/local/libexec/tau2-telecom-public' \
       > /etc/sudoers.d/tau2-telecom \
    && chmod 440 /etc/sudoers.d/tau2-telecom \
    && visudo -cf /etc/sudoers.d/tau2-telecom \
    && mkdir -p /opt/tau2-telecom/state /app/world /app/call /app/desk /app/sessions /logs/verifier \
    && /opt/tau2-telecom/venv/bin/python -I /opt/tau2-telecom/admin.py export-policy /app/world/POLICY.md \
    && chmod 644 /app/world/POLICY.md \
    && chown -R root:root /opt/tau2-telecom /logs/verifier /app/world \
    && chmod 700 /opt/tau2-telecom /opt/tau2-telecom/state /logs/verifier \
    && chown agent:agent /app /app/call /app/desk /app/sessions \
    && chmod 755 /app /app/world /app/call /app/desk /app/sessions

WORKDIR /app
