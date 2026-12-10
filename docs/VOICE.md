# Voice

Voice-to-voice chat: the trader speaks, the assistant answers out loud,
while it keeps monitoring the chart. Voice is the primary interface
during live monitoring — the trader's eyes stay on the chart.

## Design

```text
Trader's microphone ──► WebRTC audio ──► speech-to-text ──► assistant
                                                              │
Assistant reply (text) ──► text-to-speech ──► WebRTC audio ──► trader's speakers
                                                              │
Monitoring loop events ──► spoken alerts ─────────────────────┘
```

- **Transport:** WebRTC. One peer connection carries the screen share
  (video) and the voice (audio) in the same session where possible, so
  monitoring and conversation stay in sync.
- **Speech-to-text (STT):** streaming, so the assistant hears the
  trader mid-sentence and can interrupt its own speech when the trader
  speaks.
- **Text-to-speech (TTS):** the assistant's instructions are spoken:
  verdicts, "wait" updates, management instructions (hold, move stop
  loss, take partial, exit). Spoken instructions are always mirrored
  as text on screen — voice is never the only record of an instruction.
- **Latency target:** the spoken reply should begin while the
  information is still fresh. If STT/TTS latency makes an instruction
  stale (e.g. price has moved through the level), the assistant says
  so and re-evaluates instead of repeating the stale instruction.

## Modes

| Mode | Behaviour |
| --- | --- |
| **Push-to-talk** (default) | The trader holds a key / button to speak. Best for noisy environments and for avoiding accidental commands. |
| **Continuous** | The microphone stays open; the assistant listens always and replies when spoken to. Requires voice-activity detection and barge-in (the trader can interrupt the assistant). |

The trader can switch modes mid-session. Continuous mode must be
explicitly enabled by the trader — never the default.

## What the trader can say

- "What are you seeing?" — spoken summary of bias, key levels, and
  loop state.
- "Why no trade?" — the current veto reason(s), in plain language.
- "What are you waiting for?" — the missing condition(s) for
  confirmation.
- "Explain the setup" — the per-rule checklist for the current setup.
- "Pause monitoring" / "Resume monitoring" — loop control.
- "Log this trade" / "Mark exit" — journal actions by voice.

The assistant must never accept a voice command that increases risk
(e.g. "widen my stop", "double my size", "enter now anyway"). It
refuses, names the rule, and offers the compliant alternative.

## Session recording

- **What is recorded:** the audio of the session and the transcript
  (trader + assistant turns), plus the loop events and verdicts that
  happened during the session.
- **Link to journal:** a voice session can be attached to one or more
  journal entries, so the trader can replay what the assistant said
  when a trade was entered or managed.
- **Opt-in only:** recording is off by default. The trader enables it
  per session or per account, and can stop it at any time.
- **Storage:** voice-session transcripts live in Postgres
  (`voice_sessions` table, see `backend/migrations/`); recorded
  audio files are local files under
  `backend/data/runtime/voice/<session_id>/`. Production object
  storage for audio is an open item.
- **Retention and deletion:** the trader can delete a recording and its
  transcript at any time. Deletion removes the audio file, the
  transcript, and the journal link.

## Privacy

- Recordings are the trader's own data. They are never used to train
  models, never shared, and never sold.
- Voice data is processed only to run the session (STT/TTS via the
  configured provider) and, if recording is enabled, stored in the
  trader's private bucket.
- The trader must be told, in the session UI, whether recording is on
  or off — a visible indicator, not a buried setting.
