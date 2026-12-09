"""Write the API's OpenAPI spec (input for the generated TypeScript client).

python scripts/export_openapi.py && (cd apps/web && npm run gen:api)
"""

import json
from pathlib import Path

from vap.api.app import create_app

out = Path(__file__).resolve().parents[1] / "apps/web/lib/api/openapi.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(create_app().openapi(), indent=2) + "\n")
print(f"wrote {out}")
