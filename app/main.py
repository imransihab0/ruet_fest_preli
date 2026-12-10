"""Night Watch - real-time fraud decision engine."""
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, ORJSONResponse

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None)


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        event = json.loads(raw)
    except Exception:
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)
    if not isinstance(event, dict):
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)

    # engine wired in next
    return JSONResponse(
        {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    )
