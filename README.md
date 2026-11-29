# Speech to Text

Real-time multilingual transcription with a React + TypeScript frontend and a FastAPI backend. Audio is streamed to Gemini Live for automatic multilingual transcription, including speech that switches between languages. Transcriptions use PostgreSQL when `DATABASE_URL` is configured, or a local SQLite database otherwise.

## Project layout

- `backend/` — FastAPI REST/WebSocket API, SQLAlchemy model, PostgreSQL connection, Gemini Live integration.
- `frontend/` — Vite + React + TypeScript microphone UI and transcription history dashboard.

## Prerequisites

- Python 3.10 or newer (Python 3.12 recommended).
- Node.js 20 or newer and npm.
- PostgreSQL running locally or a PostgreSQL connection URL (optional; SQLite is the local default).
- A Gemini API key from Google AI Studio.

## Configure environment

From the project root, copy the examples:

```powershell
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env
```

Edit `backend\.env` and set a **newly created** Gemini API key. To use the default local SQLite database, leave `DATABASE_URL` unset or comment it out. To use PostgreSQL, uncomment and set a real connection URL:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
# DATABASE_URL=postgresql://username:password@localhost:5432/speech_to_text
GEMINI_LIVE_MODEL=gemini-2.5-flash-native-audio-preview-12-2025
FRONTEND_ORIGINS=http://localhost:5173
```

With `DATABASE_URL` unset, the backend creates and uses `backend\local.db`. A configured PostgreSQL URL is used as-is; if that server is unavailable, startup reports the connection error rather than silently switching databases. Create the `speech_to_text` database in PostgreSQL before starting the API. If the database password contains reserved URL characters, URL-encode them. Set `FRONTEND_ORIGINS` to the frontend origin(s), comma-separated, when deploying.

The key previously shared in chat should be revoked and must not be reused. Environment files are git-ignored; never commit them.

## Run the backend

In PowerShell, from the project root:

```powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
python -m uvicorn main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Wait for `Application startup complete` before opening the API. It is available at `http://127.0.0.1:8000`. Interactive Swagger UI is at `http://127.0.0.1:8000/docs`, the raw OpenAPI JSON document is at `http://127.0.0.1:8000/openapi.json`, and ReDoc is at `http://127.0.0.1:8000/redoc`. The REST endpoints are covered by OpenAPI; WebSocket message examples are in [backend/API.md](backend/API.md).

## Run the frontend

Open another PowerShell terminal in the project root:

```powershell
cd frontend
npm install
npm run dev
```

Open the Vite URL printed in the terminal (normally `http://localhost:5173`). Microphone access requires localhost or HTTPS. The default frontend environment points to the local backend:

```dotenv
VITE_API_URL=http://127.0.0.1:8000
VITE_WS_URL=ws://127.0.0.1:8000
```

For production, set these to the deployed HTTPS API origin and secure WebSocket origin (`https://...` and `wss://...`) before building with `npm run build`.

The root `Dockerfile` builds the backend API only. Supply `GEMINI_API_KEY`, `GEMINI_LIVE_MODEL`, and `FRONTEND_ORIGINS` as runtime environment variables when deploying that image; set `DATABASE_URL` to use PostgreSQL. Without it, SQLite is used inside the container.

## Troubleshooting

- If `/docs` or `/openapi.json` times out, check the backend terminal for `Application startup complete`. A Uvicorn reload process can remain on the port even after its application worker failed. Stop it with `Ctrl+C`, restart the backend with `python -m uvicorn`, and wait for startup to complete.
- Confirm which Python is running Uvicorn with `python -c "import sys; print(sys.executable)"`. Install backend requirements into that same interpreter and launch with `python -m uvicorn`, not a `uvicorn` executable from a different environment.
- If the UI cannot connect, confirm `http://127.0.0.1:8000/docs` responds before starting a recording, then restart Vite after changing `frontend/.env`. If it connects but no words appear, confirm microphone permission and that `GEMINI_API_KEY` and `GEMINI_LIVE_MODEL` in `backend/.env` are valid. The UI now shows backend/Gemini connection failures rather than silently appearing to listen.

## API

- `GET /api/transcriptions` — list saved transcriptions.
- `POST /api/transcriptions` — create a transcription.
- `PUT /api/transcriptions/{id}` — update a transcription.
- `DELETE /api/transcriptions/{id}` — delete a transcription.
- `WS /ws/transcribe` — stream 16 kHz PCM audio and receive transcription text events.

The PostgreSQL `content` field is `TEXT`, and the API/UI apply no transcription-length cap. Gemini Live context-window compression uses a sliding window, and session resumption is enabled. On Gemini GoAway or connection errors, the backend reconnects with the latest resumption handle and retains queued audio; the browser keeps the accumulated transcript while reconnecting.
