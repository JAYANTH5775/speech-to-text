import asyncio
import logging
import os
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

load_dotenv(Path(__file__).resolve().with_name(".env"))

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
GEMINI_LIVE_MODEL = os.getenv(
    "GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025"
)
FRONTEND_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]

if not DATABASE_URL:
    sqlite_path = Path(__file__).resolve().with_name("local.db")
    DATABASE_URL = f"sqlite:///{sqlite_path.as_posix()}"
    logger.info("DATABASE_URL is unset; using local SQLite database at %s", sqlite_path)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

engine_options = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite:"):
    engine_options["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False)
Base = declarative_base()


class Transcription(Base):
    __tablename__ = "transcriptions"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False, default="Untitled")
    content = Column(Text, nullable=False, default="")
    language_detected = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )


app = FastAPI(
    title="Speech to Text API",
    summary="REST API for saved transcriptions and a WebSocket for live speech transcription.",
    description=(
        "Create, list, retrieve, update, and delete saved multilingual "
        "transcriptions. The REST API is documented in this OpenAPI "
        "schema. The `/ws/transcribe` WebSocket protocol is described separately "
        "because OpenAPI does not standardize WebSocket operations."
    ),
    version="1.0.0",
    openapi_tags=[
        {
            "name": "Transcriptions",
            "description": "CRUD operations for saved transcription text.",
        }
    ],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def create_database_tables() -> None:
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class TranscriptionIn(BaseModel):
    """Fields required to save a transcription."""

    title: str = Field(
        default="Untitled",
        max_length=200,
        description="A short label for this transcription.",
        examples=["Meeting notes"],
    )
    content: str = Field(
        description="Full transcription text. There is no application-level length limit.",
        examples=["नमस्ते, hello everyone. Let's get started."],
    )
    language_detected: Optional[str] = Field(
        default=None,
        description="Optional language label, including code-switched language pairs.",
        examples=["Hindi + English"],
    )


class TranscriptionUpdate(BaseModel):
    """Fields to update. Omitted fields are left unchanged."""

    title: Optional[str] = Field(
        default=None, max_length=200, description="Updated transcription title."
    )
    content: Optional[str] = Field(
        default=None,
        description="Replacement transcription text. There is no application-level length limit.",
    )
    language_detected: Optional[str] = Field(
        default=None, description="Updated optional language label."
    )


class TranscriptionResponse(BaseModel):
    """A saved transcription."""

    id: int = Field(description="Unique transcription identifier.", examples=[1])
    title: str = Field(description="Transcription title.", examples=["Meeting notes"])
    content: str = Field(
        description="Full transcription content. No application-level length limit."
    )
    language_detected: Optional[str] = Field(
        description="Detected or assigned language label.", examples=["Hindi + English"]
    )
    created_at: str = Field(
        description="Creation timestamp in ISO 8601 format.",
        examples=["2026-11-29T10:00:00Z"],
    )
    updated_at: str = Field(
        description="Last-update timestamp in ISO 8601 format.",
        examples=["2026-11-29T10:00:00Z"],
    )


class ErrorResponse(BaseModel):
    detail: str = Field(description="Human-readable error detail.", examples=["Not found"])


def to_dict(transcription: Transcription) -> dict:
    return {
        "id": transcription.id,
        "title": transcription.title,
        "content": transcription.content,
        "language_detected": transcription.language_detected,
        "created_at": transcription.created_at.isoformat() + "Z",
        "updated_at": transcription.updated_at.isoformat() + "Z",
    }


@app.post(
    "/api/transcriptions",
    status_code=201,
    response_model=TranscriptionResponse,
    tags=["Transcriptions"],
    summary="Create a transcription",
    description=(
        "Save a transcription. Content is stored as PostgreSQL TEXT (or SQLite TEXT "
        "in local mode) and has no application-level length limit."
    ),
    responses={422: {"description": "The request body failed validation."}},
)
def create_transcription(
    body: TranscriptionIn, db: Session = Depends(get_db)
) -> dict:
    transcription = Transcription(**body.model_dump())
    db.add(transcription)
    db.commit()
    db.refresh(transcription)
    return to_dict(transcription)


@app.get(
    "/api/transcriptions",
    response_model=list[TranscriptionResponse],
    tags=["Transcriptions"],
    summary="List transcriptions",
    description="Return saved transcriptions ordered from newest to oldest.",
)
def list_transcriptions(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.query(Transcription).order_by(Transcription.created_at.desc()).all()
    return [to_dict(row) for row in rows]


@app.get(
    "/api/transcriptions/{transcription_id}",
    response_model=TranscriptionResponse,
    tags=["Transcriptions"],
    summary="Get a transcription",
    description="Return one saved transcription by its identifier.",
    responses={404: {"model": ErrorResponse, "description": "Transcription not found."}},
)
def get_transcription(transcription_id: int, db: Session = Depends(get_db)) -> dict:
    transcription = db.get(Transcription, transcription_id)
    if transcription is None:
        raise HTTPException(status_code=404, detail="Transcription not found")
    return to_dict(transcription)


@app.put(
    "/api/transcriptions/{transcription_id}",
    response_model=TranscriptionResponse,
    tags=["Transcriptions"],
    summary="Update a transcription",
    description=(
        "Update one or more provided fields. Omitted fields remain unchanged; "
        "content has no application-level length limit."
    ),
    responses={
        404: {"model": ErrorResponse, "description": "Transcription not found."},
        422: {"description": "The request body failed validation."},
    },
)
def update_transcription(
    transcription_id: int,
    body: TranscriptionUpdate,
    db: Session = Depends(get_db),
) -> dict:
    transcription = db.get(Transcription, transcription_id)
    if transcription is None:
        raise HTTPException(status_code=404, detail="Transcription not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(transcription, field, value)
    db.commit()
    db.refresh(transcription)
    return to_dict(transcription)


@app.delete(
    "/api/transcriptions/{transcription_id}",
    status_code=204,
    tags=["Transcriptions"],
    summary="Delete a transcription",
    description="Permanently delete one saved transcription.",
    responses={
        204: {"description": "Transcription deleted successfully."},
        404: {"model": ErrorResponse, "description": "Transcription not found."},
    },
)
def delete_transcription(transcription_id: int, db: Session = Depends(get_db)) -> None:
    transcription = db.get(Transcription, transcription_id)
    if transcription is None:
        raise HTTPException(status_code=404, detail="Transcription not found")
    db.delete(transcription)
    db.commit()


@app.websocket("/ws/transcribe")
async def transcribe(websocket: WebSocket) -> None:
    await websocket.accept()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key.startswith("replace_with_"):
        await websocket.send_json({"error": "Set GEMINI_API_KEY in backend/.env"})
        await websocket.close(code=1011)
        return

    client = genai.Client(api_key=api_key)
    audio_queue: deque[bytes] = deque()
    queue_condition = asyncio.Condition()
    disconnected = asyncio.Event()
    resumption_handle: Optional[str] = None

    async def receive_audio() -> None:
        try:
            while True:
                audio = await websocket.receive_bytes()
                async with queue_condition:
                    audio_queue.append(audio)
                    queue_condition.notify_all()
        except WebSocketDisconnect:
            disconnected.set()
            async with queue_condition:
                queue_condition.notify_all()

    async def send_audio(session) -> None:
        while not disconnected.is_set():
            async with queue_condition:
                await queue_condition.wait_for(
                    lambda: bool(audio_queue) or disconnected.is_set()
                )
                if disconnected.is_set():
                    return
                audio = audio_queue[0]

            await session.send_realtime_input(
                audio=types.Blob(data=audio, mime_type="audio/pcm;rate=16000")
            )

            async with queue_condition:
                if audio_queue and audio_queue[0] is audio:
                    audio_queue.popleft()

    async def receive_transcription(session) -> None:
        nonlocal resumption_handle
        async for message in session.receive():
            update = message.session_resumption_update
            if update and update.new_handle:
                resumption_handle = update.new_handle

            if message.go_away:
                logger.info(
                    "Gemini Live requested reconnect; time left: %s",
                    message.go_away.time_left,
                )
                return

            content = message.server_content
            if (
                content
                and content.input_transcription
                and content.input_transcription.text
            ):
                await websocket.send_json(
                    {"text": content.input_transcription.text}
                )

    audio_task = asyncio.create_task(receive_audio())
    retry_delay = 1.0
    try:
        while not disconnected.is_set():
            config = types.LiveConnectConfig(
                response_modalities=["AUDIO"],
                input_audio_transcription=types.AudioTranscriptionConfig(),
                system_instruction=(
                    "Transcribe speech faithfully in whatever language or "
                    "languages the speaker uses. Automatically identify language "
                    "changes, preserve the original words and writing systems, "
                    "and do not translate, summarize, or reply."
                ),
                context_window_compression=types.ContextWindowCompressionConfig(
                    trigger_tokens=100_000,
                    sliding_window=types.SlidingWindow(target_tokens=80_000),
                ),
                session_resumption=types.SessionResumptionConfig(
                    handle=resumption_handle
                ),
            )

            try:
                async with client.aio.live.connect(
                    model=GEMINI_LIVE_MODEL, config=config
                ) as session:
                    retry_delay = 1.0
                    sender_task = asyncio.create_task(send_audio(session))
                    receiver_task = asyncio.create_task(
                        receive_transcription(session)
                    )
                    done, pending = await asyncio.wait(
                        (sender_task, receiver_task),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for task in done:
                        task.result()
            except asyncio.CancelledError:
                raise
            except WebSocketDisconnect:
                disconnected.set()
            except Exception as exc:
                if not disconnected.is_set():
                    error_text = str(exc).lower()
                    if (
                        "api key not valid" in error_text
                        or "invalid api key" in error_text
                        or "model not found" in error_text
                        or "is not found for api version" in error_text
                    ):
                        logger.error(
                            "Gemini Live rejected the API key or model configuration"
                        )
                        await websocket.send_json(
                            {
                                "error": (
                                    "Gemini rejected the API key or model. Check "
                                    "GEMINI_API_KEY and GEMINI_LIVE_MODEL in backend/.env."
                                )
                            }
                        )
                        disconnected.set()
                        break

                    logger.exception("Gemini Live connection ended; reconnecting")
                    await websocket.send_json(
                        {
                            "status": "reconnecting",
                            "error": "Gemini Live connection interrupted; reconnecting.",
                        }
                    )
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(retry_delay * 2, 15.0)
    except asyncio.CancelledError:
        raise
    finally:
        disconnected.set()
        audio_task.cancel()
        await asyncio.gather(audio_task, return_exceptions=True)
        await client.aio.aclose()
