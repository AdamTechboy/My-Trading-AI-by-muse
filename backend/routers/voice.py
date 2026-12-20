"""Voice router (Phase R2). Turn processing lives in
services/voice_service.py. Moved verbatim from main.py.
"""

import base64
import uuid
from auth import require_auth
from datetime import (
    datetime,
    timezone,
)
from deps import (
    get_journal_store,
    get_monitoring_store,
    get_store,
    get_trade_plan_store,
    get_voice_provider_dep,
    get_voice_store,
)
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from hardening import voice_rate_limit
from models import (
    SpeakRequest,
    VoiceCommandRequest,
    VoiceSession,
    VoiceSessionCreate,
)
from services.session_service import _load_session
from services.voice_service import (
    ALLOWED_AUDIO_TYPES,
    MAX_AUDIO_BYTES,
    _AUDIO_EXTENSIONS,
    _load_voice_session,
    _process_voice_turn,
)
from store import (
    JournalStore,
    MonitoringSessionStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from voice import (
    VOICE_NOT_CONFIGURED_MESSAGE,
    VoiceProvider,
    VoiceProviderError,
)


router = APIRouter()

@router.post("/voice/sessions", status_code=201, dependencies=[Depends(require_auth)])
def create_voice_session(
    req: VoiceSessionCreate,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """Start a voice session.

    Recording is off by default (opt-in). The mode is push-to-talk
    by default; continuous must be explicitly enabled. Linking a
    monitoring session lets the voice commands answer from its live
    state.
    """
    if req.monitoring_session_id is not None:
        _load_session(req.monitoring_session_id, monitoring_store)
    now = datetime.now(timezone.utc).isoformat()
    session = VoiceSession(
        id=uuid.uuid4().hex[:12],
        created_at=now,
        updated_at=now,
        monitoring_session_id=req.monitoring_session_id,
        recording_enabled=req.recording_enabled,
        mode=req.mode,
    )
    voice_store.create(session.model_dump(mode="json"))
    return {"created": True, "session": session.model_dump(mode="json")}


@router.get("/voice/sessions", dependencies=[Depends(require_auth)])
def list_voice_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """Most recent voice sessions first."""
    return {"sessions": voice_store.list(limit=limit)}


@router.get("/voice/sessions/{session_id}", dependencies=[Depends(require_auth)])
def get_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """One voice session, with its transcript."""
    return _load_voice_session(session_id, voice_store).model_dump(mode="json")


@router.post("/voice/sessions/{session_id}/turns", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def voice_turn(
    session_id: str,
    file: UploadFile = File(...),
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """One spoken turn: record, transcribe, answer out loud.

    Multipart audio upload (webm, mp3, wav, ogg, m4a — max 10 MB).
    The audio is transcribed by the provider, the transcript is
    answered by the grounded command handler, and the reply is
    synthesised and returned as base64 audio alongside the reply
    text. Without a configured provider this is an honest 503 —
    never a fabricated transcript.
    """
    session = _load_voice_session(session_id, voice_store)
    if session.status != "active":
        raise HTTPException(
            status_code=409, detail="voice session has ended"
        )
    if file.content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Only audio uploads are accepted "
                f"(got {file.content_type or 'unknown type'})."
            ),
        )
    audio_bytes = await file.read()
    if len(audio_bytes) == 0:
        raise HTTPException(status_code=422, detail="Uploaded audio is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Audio is too large ({len(audio_bytes)} bytes). "
                "Maximum is 10 MB."
            ),
        )
    if provider is None:
        # No provider configured: honest 503, never a fabricated
        # transcript. Checked after upload validation so a bad upload
        # is still a 422.
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    try:
        transcript = await run_in_threadpool(
            provider.transcribe, audio_bytes, file.content_type
        )
    except VoiceProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"speech-to-text failed: {exc}"
        ) from exc
    return await _process_voice_turn(
        voice_session=session,
        transcript=transcript,
        provider=provider,
        store=store,
        monitoring_store=monitoring_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
        voice_store=voice_store,
        trader_audio=(
            audio_bytes,
            _AUDIO_EXTENSIONS.get(file.content_type, "webm"),
        ),
    )


@router.post("/voice/sessions/{session_id}/commands", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def voice_text_command(
    session_id: str,
    req: VoiceCommandRequest,
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """Send a voice command as text (quick-command buttons).

    The same path as a spoken turn — the text is the transcript —
    without recording audio. The reply is still synthesised, so the
    trader hears it. Without a configured provider this is a 503.
    """
    session = _load_voice_session(session_id, voice_store)
    if session.status != "active":
        raise HTTPException(
            status_code=409, detail="voice session has ended"
        )
    if provider is None:
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    return await _process_voice_turn(
        voice_session=session,
        transcript=req.text,
        provider=provider,
        store=store,
        monitoring_store=monitoring_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
        voice_store=voice_store,
    )


@router.post("/voice/sessions/{session_id}/end", dependencies=[Depends(require_auth)])
def end_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """End a voice session. Idempotent — ending an ended session
    returns it unchanged. Recording stops with the session."""
    session = _load_voice_session(session_id, voice_store)
    if session.status == "ended":
        return session.model_dump(mode="json")
    now = datetime.now(timezone.utc).isoformat()
    session.status = "ended"
    session.ended_at = now
    session.updated_at = now
    voice_store.update(session.model_dump(mode="json"))
    return session.model_dump(mode="json")


@router.delete("/voice/sessions/{session_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    journal_store: JournalStore = Depends(get_journal_store),
) -> None:
    """Delete a voice session: transcript, recordings, and the
    journal link. The journal entries themselves survive — only the
    link to this voice session is cleared."""
    if voice_store.get(session_id) is None:
        raise HTTPException(status_code=404, detail="voice session not found")
    voice_store.delete(session_id)
    journal_store.clear_voice_link(session_id)


@router.post("/voice/speak", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def speak_instruction(
    req: SpeakRequest,
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """Speak one instruction out loud (spoken alerts).

    Returns the text and the synthesised audio as base64. Without a
    configured provider this is an honest 503 — never fake audio.
    """
    if provider is None:
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    try:
        audio_bytes, content_type = await run_in_threadpool(
            provider.synthesize, req.text
        )
    except VoiceProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"text-to-speech failed: {exc}"
        ) from exc
    return {
        "text": req.text,
        "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        "audio_content_type": content_type,
    }
