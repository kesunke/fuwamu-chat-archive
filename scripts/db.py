"""Thin wrapper around Turso's libSQL HTTP API (POST /v2/pipeline).

Uses only the `requests` library (no native/compiled client), so the exact same
code runs unmodified on GitHub Actions (ubuntu-latest) and on a local Windows
checkout. Reads connection info from the TURSO_DATABASE_URL / TURSO_AUTH_TOKEN
environment variables.

Reference: https://docs.turso.tech/sdk/http/reference
"""
import os

import requests

_TIMEOUT = 60


def _endpoint():
    url = os.environ["TURSO_DATABASE_URL"]
    for proto in ("libsql://", "turso://"):
        if url.startswith(proto):
            url = "https://" + url[len(proto):]
            break
    return url.rstrip("/") + "/v2/pipeline"


def _headers():
    token = os.environ["TURSO_AUTH_TOKEN"]
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _to_arg(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    return {"type": "text", "value": str(value)}


def _from_cell(cell):
    cell_type = cell.get("type")
    value = cell.get("value")
    if cell_type == "null" or value is None:
        return None
    if cell_type == "integer":
        return int(value)
    if cell_type == "float":
        return float(value)
    return value  # text, or base64 blob (unused by this schema)


def _stmt(sql, args):
    stmt = {"sql": sql}
    if args:
        stmt["args"] = [_to_arg(a) for a in args]
    return stmt


def _post(request_items):
    resp = requests.post(
        _endpoint(), headers=_headers(), json={"requests": request_items}, timeout=_TIMEOUT
    )
    resp.raise_for_status()
    data = resp.json()
    results = data.get("results", [])
    for item in results:
        if item.get("type") != "ok":
            raise RuntimeError(f"Turso request failed: {item}")
    return results


def execute(sql, args=None):
    """Run one SQL statement. Returns rows as a list of dicts (empty for
    statements that don't SELECT)."""
    results = _post([
        {"type": "execute", "stmt": _stmt(sql, args)},
        {"type": "close"},
    ])
    result = results[0]["response"]["result"]
    cols = [c["name"] for c in result.get("cols", [])]
    return [
        {col: _from_cell(cell) for col, cell in zip(cols, row)}
        for row in result.get("rows", [])
    ]


def batch(statements):
    """Run multiple statements atomically inside one BEGIN/COMMIT.

    `statements` is a list of either plain SQL strings or (sql, args) tuples.
    Does not return rows - use this for INSERT/UPDATE batches only.
    """
    if not statements:
        return
    request_items = [{"type": "execute", "stmt": {"sql": "BEGIN"}}]
    for s in statements:
        if isinstance(s, str):
            sql, args = s, None
        else:
            sql, args = s
        request_items.append({"type": "execute", "stmt": _stmt(sql, args)})
    request_items.append({"type": "execute", "stmt": {"sql": "COMMIT"}})
    request_items.append({"type": "close"})
    _post(request_items)
