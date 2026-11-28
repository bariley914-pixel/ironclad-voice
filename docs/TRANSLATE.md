# Translate mode: how a turn works, what was measured, what was rejected

Translate is a hands-free English <-> Spanish interpreter. Ctrl+Space starts a session; it listens,
works out who is speaking which language, shows the words it heard and the translation, speaks the
translation, and listens again. Everything runs offline on the machine.

## How a turn works

1. **Listening** (`vad.py`): an energy-based endpointer learns the room's noise floor, starts a turn
   after a few loud frames, keeps 0.3 s of audio from before the start, and ends the turn after 0.8 s
   of quiet.
2. **Early work** (`conversation.py`): after 0.3 s of quiet the audio so far is handed over as a
   "pause" copy. In a background thread the words are recognised (whisper.cpp), translated (Argos
   packs through CTranslate2) and the first spoken sentence is synthesised (Piper). If the person
   keeps talking that work is discarded. If the quiet reaches 0.8 s, the final audio is byte-for-byte
   the same, so the finished result is used at once. At most one early job runs at a time.
3. **Language** (`stt.py`): whisper auto-detects English or Spanish. A clip that is short (under
   1.2 s) or that whisper is unsure about gets a second pass forced to the other language, and the
   better transcript wins: known short words first, then whisper's token confidence, then
   turn-taking. A clip whose transcript already has known words of its own language and none of the
   other is accepted without the second pass.
4. **Fixes** (`fixes.py`): a short list of whole-utterance Spanish mishearings is corrected before
   translating, and the screen shows what was heard next to the correction.
5. **Sanity check** (`translate.py`): an empty, looping or far-too-long translation is shown as "?"
   and the speaker is asked to repeat, instead of reading nonsense aloud.

## Measured

Benchmark: 82 phrases (42 baseline and 40 hard short phrases), synthesised with Piper voices and
given light hiss, fed in real time through the real session code (`stress/translate/session_e2e.py`).
Hardware: a 2-core / 4-thread i7-6600U with 32 GB RAM, CPU only, whisper `small` (the 32 GB default).

| Measure | Before this pass | After |
|---|---|---|
| End of speech to first spoken audio, median / p90 | 2.96 s / 3.88 s | 2.06 s / 3.03 s |
| Turns that needed a second whisper pass | 21 | 6 |
| Language correct, English / Spanish | 31/31, 47/49 | 31/31, 47/49 |
| Mean word error rate, English / Spanish | 0.011 / 0.178 | 0.011 / 0.178 |
| Missed or split phrases | 0 | 0 |

These are synthetic clips. They have not been checked with a real microphone, real speakers or real
speakers' accents; treat the numbers as the direction of the change, not as field accuracy.

Where the time goes: one whisper `small` pass is about 1.0 s, almost all of it the encoder, and it
costs the same for a 1-second clip and a 3-second clip. Translation takes about 0.1 s and the first
sentence of speech about 0.1 to 0.3 s. Whisper `base` is about four times faster per pass but makes
more Spanish mistakes on the same clips (word error rate 0.229 against 0.181 for `small`, 42 clips),
so `small` stays the default. To trade accuracy for speed, list `base` first in `whisper_models`.

## Tried and rejected

| Candidate | Result | Why |
|---|---|---|
| Quantised `small` (q5_1, q8_0) | q5_1 slower on this CPU; q8_0 about 10% faster per pass | not worth the change |
| Shorter encoder window (minimum 128 frames, 0.5 s margin) | about 22% faster per pass, Spanish WER 0.18 to 0.30 | the margin after the speech is needed |
| Normalised English/Spanish probability (whisper patch) | a lone "Sí" heard as English scored 0.996, so the second look would have been skipped | the global probability is the safety net |
| Lower re-check thresholds (0.5 to 0.6, or 0.85 for short clips) | second passes 17 to 13, same accuracy | the words rule removed far more of them with no threshold change |
| Early start without a limit on early jobs | median 1.95 s, but one long sentence took 8 s | a job queued behind a stale one made the finished turn wait |
| Prompt biasing of whisper | forced passes echo the prompt | dangerous; do not reintroduce without a new test |
| Beam search 3 (measured on `base`) | slower and less accurate | greedy decoding stays |

## Running the benchmarks

Both scripts need the clip sets they were written against: Piper-synthesised WAV files with a metadata
file (`audio_meta.json`), plus the hard short-phrase clips that `stress/translate/make_hard_clips.py`
writes into a folder of their own. The clips are not in this repository. The scripts never play audio:
they write WAV files only.

```bash
python stress/translate/stt_bench.py NAME '{"translate_min_lang_p": 0.8}' --server   # clip level, about 4 min
python stress/translate/session_e2e.py OUTDIR --hard                                  # end to end, about 7 min
```

## Open items

- Measure with a real microphone and speakers (fan or engine running, a Spanish speaker, a pause
  in the middle of a sentence).
- Spanish short words remain the weak spot with Piper clips (`Tiene agua`, `Ayúdeme`, `Llame al
  doctor`); add whole-utterance fixes only from real mishearings, each with a test.
- A second speech model for Translate only (small for accuracy, base for speed) would need its own
  loaded server; not built yet.
