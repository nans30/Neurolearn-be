# API Conventions (`/api/v1`)

## Source of Truth
- OpenAPI specification is served at `GET /api/v1/openapi.json` (Swagger UI at `/docs`).
- Frontend types in `Neurolearn-fe` must match this OpenAPI contract.

## Error Envelope
All non-2xx API errors follow one schema:
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed.",
    "details": []
  },
  "request_id": "hex-request-id"
}
```

## Pagination Envelope
```json
{
  "items": [],
  "total": 0,
  "page": 1,
  "page_size": 20
}
```

## Tracing
- Every response includes `X-Request-ID` (propagated if provided by caller, generated otherwise).
