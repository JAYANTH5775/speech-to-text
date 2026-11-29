# Backend API reference

The backend generates its OpenAPI 3 schema automatically from the FastAPI route
definitions:

- Swagger UI: `http://localhost:8000/docs`
- OpenAPI JSON: `http://localhost:8000/openapi.json`
- ReDoc: `http://localhost:8000/redoc`

The generated OpenAPI document describes the REST API. WebSocket operations are
not part of the OpenAPI standard used by Swagger UI; the `/ws/transcribe`
protocol is documented below.

## REST endpoints

All REST endpoints use JSON except `DELETE`, which returns an empty `204`.
Transcription `content` has no application-level length limit.

| Method | Path | Success |
| --- | --- | --- |
| `GET` | `/api/transcriptions` | `200` with an array of transcriptions |
| `POST` | `/api/transcriptions` | `201` with the created transcription |
| `GET` | `/api/transcriptions/{transcription_id}` | `200` with one transcription |
| `PUT` | `/api/transcriptions/{transcription_id}` | `200` with the updated transcription |
| `DELETE` | `/api/transcriptions/{transcription_id}` | `204` with no response body |

Unknown IDs return `404`. Invalid request bodies return FastAPI's `422`
validation response.

Example create request:

```json
{
  "title": "Meeting notes",
  "content": "Bonjour, hello everyone. Let's get started.",
  "language_detected": null
}
```

## Live transcription WebSocket

Connect to `ws://localhost:8000/ws/transcribe` (use `wss://` over HTTPS).
Send binary WebSocket messages containing mono, 16 kHz, signed 16-bit PCM audio.
The server returns JSON text events as transcription arrives:

```json
{"text": "नमस्ते"}
```

If the backend is missing `GEMINI_API_KEY`, it sends a JSON error before
closing:

```json
{"error": "Set GEMINI_API_KEY in backend/.env"}
```

Gemini connection recovery and audio replay are handled by the backend while
the WebSocket remains connected. The frontend keeps the text already received
in the current recording session.
