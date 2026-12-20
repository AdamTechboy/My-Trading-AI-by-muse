# Voice

Voice interaction in the cockpit Voice segment. Transport is
**HTTP, not WebRTC** — there is no peer-connection code in the
system. Two input paths:

- **Push-to-talk:** the browser records the mic
  (`getUserMedia`), posts the audio to the backend, which
  transcribes it (provider speech-to-text, `VOICE_STT_MODEL`),
  runs the grounded command handler, and returns text plus
  synthesised speech (`VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`).
- **Hands-free:** browser Web Speech recognition in the frontend,
  sending recognised text turns to the same backend handler.

The handler is grounded in the current session/plan state: it
answers from real session data, applies the same guards as every
other path, and says WAIT when the setup is unconfirmed. Voice
can never place, modify or cancel an order, and it cannot
override engine facts, the news guard or the kill switch.
Commands are limited to what the handler implements (status,
levels, management instructions, session control); anything else
gets an honest refusal, not an invented action. There is no
continuous streaming conversation and no barge-in; each turn is a
discrete request/response. Rate limit 60/min.

Voice needs the OpenAI key configured server-side for STT/TTS.
Production reality (20 Dec 2026): OpenAI credits are exhausted
(429), so live voice turns will fail at the provider until
credits are added; the failure is surfaced, never faked.

## Storage

Transcripts and session state are in Postgres
(`voice_sessions`). Recorded audio is local files under
`backend/data/runtime/voice/<session_id>/` (overridable via
`TRADING_AI_VOICE_DIR`), deleted with the session. On Render
free that filesystem is ephemeral — audio does not survive a
redeploy. Object storage is an open item; transcripts do
survive.

Session recording in the Live segment (screen + mic, `.webm`)
is separate: browser-local, never uploaded.
