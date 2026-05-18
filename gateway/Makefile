.PHONY: dev test claude

dev:
	python -m gateway.server

test:
	pytest tests/test_gateway.py

claude:
	@python - <<'PY'
import json
from config import get_settings

settings = get_settings()
print(json.dumps({
    "mcpServers": {
        "osm-ai-mirror": {
            "url": f"http://{settings.gateway_host}:{settings.gateway_port}/mcp"
        }
    }
}, indent=2))
PY

