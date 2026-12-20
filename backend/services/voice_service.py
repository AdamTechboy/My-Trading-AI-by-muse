"""Voice service layer (Phase R2): voice-session loading, grounded
context, action application and one voice turn. Callable without
HTTP. Moved verbatim from main.py; no behaviour change.
"""

import base64
import monitoring
from datetime import (
    datetime,
    timezone,
)
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from models import (
    MonitoringSession,
    TradePlan,
    VoiceSession,
    VoiceTurn,
)
from performance import session_for_time
from services.session_service import _ai_notes_from_session
from store import (
    JournalStore,
    MonitoringSessionStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from voice import (
    VoiceProvider,
    VoiceProviderError,
)
from voice_commands import (
    CommandResult,
    VoiceContext,
    handle_command,
)


# ------------------------------------------------------------ voice
# Phase 5: voice + notifications. HTTP-based voice in this phase:
# the browser records audio (MediaRecorder, push-to-talk), the
# backend transcribes it (provider STT), the grounded command
# handler in voice_commands.py answers from live state, and the
# reply is synthesised (provider TTS) and returned as audio. Full
# WebRTC transport is a later phase and is not faked here. The
# transcript is always kept — voice is never the only record of an
# instruction — and audio files are stored only when recording is
# enabled (opt-in, off by default).

MAX_AUDIO_BYTES = 10 * 1024 * 1024
ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/ogg",
    "audio/mp4",
    "audio/x-m4a",
}

_AUDIO_EXTENSIONS = {
    "audio/webm": "webm",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/x-m4a": "m4a",
}


def _load_voice_session(
    session_id: str, voice_store: VoiceSessionStore
) -> VoiceSession:
    raw = voice_store.get(session_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="voice session not found")
    try:
        return VoiceSession(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored voice session is corrupt: {exc}"
        ) from exc


def _voice_context(
    voice_session: VoiceSession,
    store: StrategyStore,
    monitoring_store: MonitoringSessionStore,
    trade_plan_store: TradePlanStore,
    journal_store: JournalStore,
) -> VoiceContext:
    """Build the live state a voice command is answered from."""
    session: MonitoringSession | None = None
    plan = None
    trade_plan: TradePlan | None = None
    if voice_session.monitoring_session_id is not None:
        raw = monitoring_store.get(voice_session.monitoring_session_id)
        if raw is not None:
            try:
                session = MonitoringSession(**raw)
            except Exception:
                session = None
        if session is not None:
            plan = store.get(session.strategy_id)
            if session.trade_plan_id is not None:
                raw_tp = trade_plan_store.get(session.trade_plan_id)
                if raw_tp is not None:
                    try:
                        trade_plan = TradePlan(**raw_tp)
                    except Exception:
                        trade_plan = None
    open_entries = journal_store.open_entries(
        voice_session_id=voice_session.id
    )
    return VoiceContext(
        monitoring_session=session,
        plan=plan,
        trade_plan=trade_plan,
        open_journal_entries=open_entries,
    )


def _apply_voice_action(
    result: CommandResult,
    ctx: VoiceContext,
    voice_session: VoiceSession,
    monitoring_store: MonitoringSessionStore,
    journal_store: JournalStore,
) -> str | None:
    """Apply a voice command's side effect.

    Returns None when the action was applied (or there was none),
    or a full sentence explaining why it could not be performed —
    the caller speaks that sentence instead of the planned reply.
    """
    if result.action is None:
        return None

    if result.action in ("pause", "resume"):
        session = ctx.monitoring_session
        if session is None:
            return "There's no monitoring session linked, so there's nothing to pause or resume."
        if result.action == "pause":
            if session.paused:
                return "Monitoring is already paused."
            session.paused = True
            monitoring.log_instruction(
                session,
                "Monitoring paused by voice.",
                rule="trader paused monitoring",
            )
        else:
            if not session.paused:
                return "Monitoring isn't paused."
            session.paused = False
            monitoring.log_instruction(
                session,
                "Monitoring resumed by voice.",
                rule="trader resumed monitoring",
            )
        monitoring_store.update(session.model_dump(mode="json"))
        return None

    if result.action == "log_trade":
        detail = result.action_detail
        entry = journal_store.create(
            {
                "source": "voice_log",
                "strategy_name": (
                    ctx.plan.name if ctx.plan is not None else None
                ),
                "timeframe": (
                    ctx.monitoring_session.timeframe
                    if ctx.monitoring_session is not None
                    else None
                ),
                "voice_session_id": voice_session.id,
                "monitoring_session_id": voice_session.monitoring_session_id,
                "trade_plan_id": (
                    ctx.trade_plan.id if ctx.trade_plan is not None else None
                ),
                "instrument": detail["instrument"],
                "direction": detail["direction"],
                "entry": detail["entry"],
                "stop_loss": detail["stop_loss"],
                "take_profit": detail["take_profit"],
                "ai_notes": (
                    _ai_notes_from_session(ctx.monitoring_session)
                    if ctx.monitoring_session is not None
                    else ""
                ),
                "session": session_for_time(
                    datetime.now(timezone.utc).isoformat()
                ),
                "note": "Logged by voice.",
            }
        )
        voice_session.journal_entry_ids.append(entry["id"])
        return None

    if result.action == "mark_exit":
        entry_id = result.action_detail.get("journal_entry_id")
        entry = journal_store.get(entry_id) if entry_id else None
        if entry is None or entry.get("status") != "open":
            return (
                "There's no open journal entry to mark exited. Log a "
                "trade first with 'log this trade'."
            )
        entry["status"] = "closed"
        entry["outcome_r"] = result.action_detail.get("outcome_r")
        entry["closed_at"] = datetime.now(timezone.utc).isoformat()
        if not entry.get("ai_notes") and ctx.monitoring_session is not None:
            notes = _ai_notes_from_session(ctx.monitoring_session)
            if notes:
                entry["ai_notes"] = notes
        if not entry.get("session"):
            entry["session"] = session_for_time(entry.get("created_at"))
        journal_store.update(entry)
        return None

    return None


async def _process_voice_turn(
    *,
    voice_session: VoiceSession,
    transcript: str,
    provider: VoiceProvider,
    store: StrategyStore,
    monitoring_store: MonitoringSessionStore,
    trade_plan_store: TradePlanStore,
    journal_store: JournalStore,
    voice_store: VoiceSessionStore,
    trader_audio: tuple[bytes, str] | None = None,
) -> dict:
    """Run one voice turn: command → action → spoken reply.

    The reply text comes from the grounded command handler; the
    audio comes from the provider's TTS. The transcript and the
    reply text are always recorded on the session. Audio files are
    stored only when recording is enabled. If TTS fails, the turns
    are still recorded (the conversation happened) and the endpoint
    reports the failure.
    """
    ctx = _voice_context(
        voice_session, store, monitoring_store, trade_plan_store, journal_store
    )
    result = handle_command(transcript, ctx)
    error = _apply_voice_action(
        result, ctx, voice_session, monitoring_store, journal_store
    )
    reply = error if error is not None else result.reply

    # Synthesise the spoken reply. A TTS failure does not lose the
    # turns — they are recorded below before the error is raised.
    audio_bytes: bytes | None = None
    content_type = "audio/mpeg"
    tts_error: Exception | None = None
    try:
        audio_bytes, content_type = await run_in_threadpool(
            provider.synthesize, reply
        )
    except VoiceProviderError as exc:
        tts_error = exc

    now = datetime.now(timezone.utc).isoformat()
    turn_no = len(voice_session.turns) // 2 + 1
    trader_audio_file: str | None = None
    if trader_audio is not None and voice_session.recording_enabled:
        audio, ext = trader_audio
        trader_audio_file = voice_store.save_recording(
            voice_session.id, f"turn-{turn_no}-trader.{ext}", audio
        )
    reply_audio_file: str | None = None
    if audio_bytes is not None and voice_session.recording_enabled:
        reply_audio_file = voice_store.save_recording(
            voice_session.id, f"turn-{turn_no}-reply.mp3", audio_bytes
        )
    voice_session.turns.append(
        VoiceTurn(
            speaker="trader",
            text=transcript,
            at=now,
            audio_file=trader_audio_file,
        )
    )
    voice_session.turns.append(
        VoiceTurn(
            speaker="assistant",
            text=reply,
            at=now,
            audio_file=reply_audio_file,
        )
    )
    voice_session.updated_at = now
    voice_store.update(voice_session.model_dump(mode="json"))

    if tts_error is not None:
        raise HTTPException(
            status_code=502, detail=f"text-to-speech failed: {tts_error}"
        ) from tts_error
    assert audio_bytes is not None
    return {
        "transcript": transcript,
        "reply_text": reply,
        "reply_audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        "audio_content_type": content_type,
        "command": result.command,
        "action": result.action,
        "session": voice_session.model_dump(mode="json"),
    }
