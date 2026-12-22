FROM python:3.12-slim

WORKDIR /app

# Install dependencies first (layer cache)
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir .
COPY scripts/oauth_setup.py scripts/

# Config files are mounted at runtime — not baked into the image
# Volumes expected:
#   /app/infra.yaml        (required)
#   /app/guardrails.yaml   (optional)
#   /root/.ssh             (required — SSH keys for server access)
#   /app/data              (OAuth token store, when OAuth is on)

EXPOSE 8080

ENTRYPOINT ["proxmox-mcp"]
CMD ["--config", "/app/infra.yaml", "--guardrails", "/app/guardrails.yaml", "--transport", "http", "--host", "0.0.0.0", "--port", "8080"]
