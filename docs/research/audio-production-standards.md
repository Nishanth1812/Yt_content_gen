# Audio Production Standards for Automated Vertical Short-Form Video

Status: research complete, reference document.
Scope: 1080x1920 / 30 fps / 15-60 s vertical videos with synthesized narration, music bed and SFX.
Audience: whoever implements or tunes `pipeline/audio/*` and the final encode in `pipeline/encoding.py`.
Rule for this document: every number is either (a) quoted from a spec/vendor doc, or (b) labelled **heuristic** meaning "a starting point, tune by ear". Do not silently promote a heuristic to a hard gate.

---

## 0. TL;DR - the numbers that matter

| Thing | Value | Confidence |
|---|---|---|
| Program loudness target (final master) | **-14 LUFS integrated** | industry reference, see 1.1 |
| True peak ceiling | **-1.0 dBTP** | same |
| Loudness range target | 5-9 LU (short speech), default 7 | ffmpeg default, tune |
| Sample rate | **48000 Hz** everywhere from TTS onward | YouTube spec |
| Voice bus | -14 LUFS, mono | derived |
| Music bus (pre-duck) | -30 LUFS, TP -6 dBTP | heuristic |
| Music under voice | -20 to -24 dB below voice | heuristic |
| SFX peaks | -18 to -12 dBFS, never > -6 dBTP | heuristic |
| Video | 1080x1920, 30 fps, H.264 High, yuv420p, BT.709 | YouTube spec |
| GOP | closed, 15 frames (= fps/2), 2 B-frames, CABAC | YouTube spec |
| Audio codec | AAC-LC, 48 kHz, stereo, 192-256 kbps (YouTube asks 384) | YouTube spec |
| Container | MP4, `+faststart`, no edit lists | YouTube spec |
| Cut-on-word tolerance | 0 ms ideal, +/-2 frames (66 ms) max, fail at 100 ms | heuristic + BT.1359 |
| TTS strategy | **one call per video**, never one call per scene | this doc, section 2.6 |
| Alignment | Fish native word timestamps, else `stable-ts` align | this doc, section 2.8 |
| Intermediate audio | WAV / PCM only. Never concatenate MP3/AAC chunks. | section 2.7 |

---

## 1. Loudness normalisation and delivery specs

### 1.1 There is no official YouTube LUFS number - say so out loud

YouTube publishes encoding settings but **not** a loudness target. Two independent trackers of the subject confirm the gap:

- critcallisteninglab.com's YouTube loudness page states YouTube publishes no official LUFS figure and that the working number is -14 LUFS.
- apu.software's "YouTube audio loudness target" article reaches the same conclusion.

What YouTube actually does is *turn loud content down*. It does not reliably turn quiet content up. Consequences:

1. Mastering hotter than -14 LUFS buys you nothing except a squashed mix and a re-encode that sounds worse.
2. Mastering much quieter than -14 LUFS leaves you quieter than everyone else on the feed.
3. Therefore: **-14 LUFS integrated, -1.0 dBTP, and stop.**

This is a deliberate choice, not an oversight. Document it in code comments so the next person does not "fix" it to -16.

### 1.2 Platform targets

| Platform | Integrated | True peak | Notes |
|---|---|---|---|
| YouTube / Shorts | -14 LUFS | -1 dBTP | no official spec; normalises down |
| Instagram Reels | -14 to -15 LUFS | -1 to -1.5 dBTP | re-encodes aggressively |
| TikTok | -14 LUFS | -1 dBTP | heaviest re-encode; leave headroom |
| Facebook | -13 LUFS | -1 dBTP | loudest of the set |
| Spotify (reference) | -14 LUFS | -1 dBTP | -11 loud / -19 quiet modes |
| Apple Music (reference) | -16 LUFS | -1 dBTP | |
| EBU R128 broadcast | -23 LUFS +/-0.5 | -1 dBTP | not applicable to social |

Choosing -14 satisfies YouTube, Reels, TikTok and Spotify simultaneously. Facebook will be ~1 LU quiet, which is inaudible. Do not chase per-platform masters for a 20-second video.

### 1.3 How loudness is measured (so the gate is not arbitrary)

ITU-R BS.1770-4 defines the algorithm: K-weighting filter, 400 ms gating blocks with 75 % overlap, absolute gate at -70 LUFS, then a relative gate 10 LU below the ungated loudness. EBU R128 is the broadcast profile of the same measurement with -23 LUFS / -1 dBTP.

Practical consequences:

- A 15-30 s clip has few gating blocks. Measurement is noisier than for a 3-minute track. Expect +/-0.3 LU run-to-run on the same file, and do not fail a build for 0.4 LU.
- Silence at the head/tail drags the integrated value down. Trim first, measure second.
- A clip that is >50 % silence can measure ~-70 LUFS. Guard against normalising a near-empty file: if measured I < -50 LUFS, skip normalisation and fail the QA stage instead.

### 1.4 Two-pass loudnorm - the only version worth shipping

Single-pass `loudnorm` is a dynamic compressor with a limiter. It changes the *shape* of your dynamics every run and re-measures as it goes. Two-pass measures first, then applies a single linear gain, so the mix is untouched.

**Pass 1 - measure the processed signal.**

Critical detail: measure exactly what pass 2 will receive. If the voice chain (high-pass, EQ, de-esser, compressor) runs before `loudnorm`, it must run in pass 1 too, otherwise the measured values do not describe the signal being normalised.

```bash
ffmpeg -hide_banner -nostats -i voice_raw.wav \
  -af "highpass=f=85:poles=2,deesser=i=0.35:m=0.5:f=0.5,acompressor=threshold=0.063:ratio=3:attack=8:release=180:makeup=1.6:knee=2.8:detection=rms,loudnorm=I=-14:TP=-1.0:LRA=7:print_format=json" \
  -f null -
```

`loudnorm` writes a JSON blob to stderr:

```json
{
  "input_i" : "-19.42",
  "input_tp" : "-2.31",
  "input_lra" : "5.10",
  "input_thresh" : "-30.15",
  "output_i" : "-13.98",
  "output_tp" : "-1.02",
  "output_lra" : "5.10",
  "output_thresh" : "-24.72",
  "normalization_type" : "linear",
  "target_offset" : "0.12"
}
```

Parser that survives ffmpeg's other stderr chatter:

```python
import json, re, subprocess
from pathlib import Path

LOUDNORM_JSON = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)

def measure_loudness(path: Path, pre_filter: str,
                     target_i: float = -14.0, target_tp: float = -1.0,
                     target_lra: float = 7.0) -> dict[str, float]:
    af = (
        f"{pre_filter}," if pre_filter else ""
    ) + f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json"
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", af, "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    matches = LOUDNORM_JSON.findall(proc.stderr)
    if not matches:
        raise RuntimeError(f"loudnorm produced no stats for {path}")
    data = json.loads(matches[-1])
    return {
        "i": float(data["input_i"]),
        "tp": float(data["input_tp"]),
        "lra": float(data["input_lra"]),
        "thresh": float(data["input_thresh"]),
        "offset": float(data["target_offset"]),
    }
```

**Pass 2 - apply linear gain with the measured values.**

```bash
ffmpeg -y -hide_banner -nostats -i voice_raw.wav \
  -af "highpass=f=85:poles=2,deesser=i=0.35:m=0.5:f=0.5,acompressor=threshold=0.063:ratio=3:attack=8:release=180:makeup=1.6:knee=2.8:detection=rms,loudnorm=I=-14:TP=-1.0:LRA=7:measured_I=-19.42:measured_TP=-2.31:measured_LRA=5.10:measured_thresh=-30.15:offset=0.12:linear=true:print_format=summary,aresample=48000:resampler=soxr" \
  -ar 48000 -ac 1 -c:a pcm_s24le voice_master.wav
```

Filter string built in Python:

```python
def loudnorm_pass2(pre_filter: str, m: dict[str, float],
                   target_i: float = -14.0, target_tp: float = -1.0,
                   target_lra: float = 7.0) -> str:
    return (
        f"{pre_filter},"
        f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}"
        f":measured_I={m['i']}:measured_TP={m['tp']}:measured_LRA={m['lra']}"
        f":measured_thresh={m['thresh']}:offset={m['offset']}:linear=true"
        f":print_format=summary,aresample=48000:resampler=soxr"
    )
```

### 1.5 loudnorm pitfalls that will bite you

1. **`linear=true` silently falls back to dynamic mode** if (a) any `measured_*` value is missing, (b) target LRA < source LRA, or (c) the required gain would push true peak past `TP`. Always read `normalization_type` in the pass-1 JSON. If it says `dynamic`, your "linear" master is actually compressed. For short speech with LRA 5-9 this is usually fine, but log it.
2. **Dynamic mode upsamples to 192 kHz internally.** The ffmpeg docs say so explicitly. If you do not pin the output rate you can end up with a 192 kHz master that some muxers and platforms mishandle. Always append `aresample=48000` or pass `-ar 48000`.
3. **`TP` is not a hard limiter.** It is a target for the resampler-aware true-peak estimator. AAC encoding adds 0.3-1.0 dB of overshoot. If a platform gate is strict, add `alimiter` *after* loudnorm - but only for the single-pass path, because two-pass + limiter double-handles peaks.
4. **Mono files measure ~3 LU low** if played as dual-mono. `dual_mono=true` compensates. For a voice stem that will be duplicated to both channels, either normalise the mono stem with `dual_mono=true`, or normalise after the stereo mix. Do not do both.
5. **Do not normalise per-sentence** to the program target. Per-segment matching should use a gentler target (see 3.6).

### 1.6 Delivery encode - what YouTube actually asks for

From YouTube's official "Recommended upload encoding settings" (support.google.com/youtube/answer/1722171):

| Setting | YouTube requirement |
|---|---|
| Container | MP4 (no edit lists, `moov` atom at front) |
| Video codec | H.264, High Profile |
| Scan type | Progressive |
| B-frames | 2 consecutive |
| GOP | closed, half the frame rate |
| Entropy coding | CABAC |
| Bitrate | variable; 1080p SDR ~8 Mbps (12 Mbps at 48/50/60 fps) |
| Chroma | 4:2:0 |
| Colour | BT.709 for SDR |
| Audio codec | AAC-LC (also Opus, Eclipsa) |
| Sample rate | 48 kHz (or 96 kHz) |
| Channels | stereo (stereo + 5.1 allowed) |
| Audio bitrate | 384 kbps recommended, 128 kbps mono |

"Half the frame rate" at 30 fps means **GOP 15**. Closed GOP means `scenecut=0` and `keyint_min = keyint`, otherwise scene changes inject open-GOP keyframes and the platform's seek behaviour degrades.

### 1.7 The exact upload command

```bash
ffmpeg -y -hide_banner -nostats \
  -i render_master.mp4 \
  -i audio_master.wav \
  -map 0:v:0 -map 1:a:0 \
  -c:v libx264 -profile:v high -level:v 4.1 -preset slow -crf 18 \
  -pix_fmt yuv420p \
  -color_primaries bt709 -color_trc bt709 -colorspace bt709 \
  -g 15 -keyint_min 15 -sc_threshold 0 -bf 2 -refs 4 \
  -r 30 -fps_mode cfr \
  -c:a aac -profile:a aac_low -b:a 256k -ar 48000 -ac 2 \
  -movflags +faststart \
  -shortest \
  out_final.mp4
```

Notes:

- `-crf 18` at 1080x1920/30 fps lands near the 8 Mbps YouTube asks for on this kind of content (flat colour, slow motion). If the file comes out under 6 Mbps, drop to `-crf 16`; the platform's bitrate guidance is a floor for quality, not a cap.
- `-bf 2` and `-refs 4` are the "2 consecutive B-frames" and reasonable reference count. Do not use `-bf 3+`; some decoders on cheap phones stutter.
- `-fps_mode cfr` replaces the deprecated `-vsync cfr`. Constant frame rate matters because the whole sync strategy in section 4 assumes 1 frame = 33.333 ms exactly.
- `-shortest` prevents a 27.4 s audio track stretching a 27.3 s video (or vice versa) into a frozen last frame.
- Do **not** add `-af loudnorm` here. The master is already at target; normalising again re-compresses it.

### 1.8 Verification gates

Probe the container:

```bash
ffprobe -v error -show_entries \
  stream=index,codec_name,profile,width,height,r_frame_rate,avg_frame_rate,pix_fmt,sample_rate,channels,bit_rate,start_time,duration \
  -of json out_final.mp4
```

Measure the delivered file (not the master - AAC changes true peak):

```bash
ffmpeg -hide_banner -nostats -i out_final.mp4 -af "ebur128=peak=true" -f null -
```

The tail of stderr contains:

```
Integrated loudness:
  I:         -14.0 LUFS
Loudness range:
  LRA:         6.2 LU
True peak:
  Peak:       -1.1 dBFS
```

(`ebur128` prints `Peak:` in dBFS, not dBTP, even with `peak=true`. Treat it as the true-peak estimate; it already over-samples. Do not confuse it with the sample peak from `astats`.)

Gates to enforce:

| Gate | Pass | Warn | Fail |
|---|---|---|---|
| Integrated loudness | -14.5 .. -13.5 LUFS | +/-0.8 | outside +/-0.8 |
| True peak | <= -1.0 dBTP | -1.0 .. -0.5 | > -0.5 |
| Sample rate | 48000 | - | != 48000 |
| Channels | 2 | - | 1 or >2 |
| Duration delta vs audio master | <= 1 frame | <= 2 frames | > 2 frames |
| First video PTS / first audio PTS | both 0.000 | < 0.02 | >= 0.02 |

---

## 2. TTS voice consistency

### 2.1 The four ways a synthetic voice breaks

Voice consistency is not one property. Four independent failures, in order of how often they are audible:

1. **Timbre jump** - the speaker identity changes between clips (different formants, different "room"). Most audible, most reported.
2. **Prosody reset** - each clip starts at sentence-initial pitch and ends at sentence-final fall, so a paragraph of short clips sounds like a list of announcements rather than connected speech.
3. **Rate/pause drift** - clip N is 5 % faster than clip N-1. Over 10 clips the captions are visibly out of sync.
4. **Loudness/level jumps** - each independent render has its own normalisation. Audible as a "step" at every seam.

Segmented TTS causes 1-4 simultaneously. Single-call TTS eliminates 1-4 by construction. That is the whole argument in 2.6.

### 2.2 Provider matrix

| Provider | Determinism control | Cloning | Word timestamps | Notes |
|---|---|---|---|---|
| **Fish Audio S2.1 Pro** | `temperature`, `top_p`, `repetition_penalty`, fixed `reference_id`, `condition_on_previous_chunks` | persistent model (`reference_id`) or inline `references` | **native**, `/v1/tts/stream/with-timestamp` | best fit for this pipeline |
| Fish via OpenRouter | **none** (`supported_parameters: []`) | 1 reference, `supports_multiple_audio_references: false` | no | loses all consistency knobs |
| ElevenLabs | `seed` (best-effort, "determinism is not guaranteed"), `stability`, `similarity_boost` | voice ID / instant clone | character-level via `/with-timestamps` | strong but pricey |
| OpenAI `gpt-4o-mini-tts` | no seed; `instructions` prompt only | custom voice IDs, no seed | no | 13 built-in voices |
| edge-tts | none | none | **yes**, `--write-subtitles` (SRT) | free, robotic, no SSML |
| Google Cloud TTS | no seed | Chirp 3 Instant Custom Voice | SSML `<mark>` timepoints on some voices | Studio/Neural2/WaveNet/Chirp3 |
| Kokoro-82M | deterministic per (voice, style) - non-autoregressive | none | no | Apache-2.0, 24 kHz, local |
| Piper | deterministic (voice = the `.onnx` file) | none | no | local, fast, robotic |

### 2.3 Fish Audio S2.1 - the full request surface

`POST https://api.fish.audio/v1/tts`, `Content-Type: application/json` (or `application/msgpack`), `Authorization: Bearer <key>`, `model` header.

Model header values: `s1`, `s2-pro`, `s2.1-pro`, `s2.1-pro-free`, `drama-3`. Default and fallback is `s2.1-pro`. `s2.1-pro-free` is the free tier.

Request fields, with documented defaults:

| Field | Default | Range / notes |
|---|---|---|
| `text` | required | |
| `reference_id` | `null` | model id string, or array for multi-speaker |
| `references` | `null` | inline `[{audio, text}]`, **MessagePack only** |
| `temperature` | `0.7` | 0-1, lower = more consistent |
| `top_p` | `0.7` | 0-1 |
| `repetition_penalty` | `1.2` | >1 reduces looping |
| `chunk_length` | `300` | 100-300 chars |
| `min_chunk_length` | `50` | 0-100 |
| `condition_on_previous_chunks` | `true` | **the consistency switch** |
| `normalize` | `true` | numbers/dates/units to words |
| `language` | `null` | BCP-47, affects normalisation + timestamps only |
| `format` | `mp3` | `wav`, `pcm`, `mp3`, `opus` |
| `sample_rate` | `null` | format default |
| `mp3_bitrate` | `128` | 64 / 128 / 192 |
| `opus_bitrate` | `-1000` | auto, or 24000-64000 |
| `latency` | `normal` | `low`, `normal`, `balanced` |
| `prosody.speed` | `1.0` | 0.5-2.0 |
| `prosody.volume` | `0` | dB |
| `prosody.normalize_loudness` | `true` | S2 family only |
| `max_new_tokens` | `1024` | |
| `early_stop_threshold` | `1` | 0-1 |
| `features` | `[]` | `["quality-guard"]` |
| `pronunciation_dictionary` | `null` | up to 3 refs or inline `{key, value}` |

**Sample-rate trap:** WAV/PCM is documented at 8 / 16 / 24 / 32 / 44.1 kHz. **48 kHz is not in the WAV list.** Opus is 48 kHz. So request `format: "wav", sample_rate: 44100`, then resample to 48 kHz with `aresample=48000:resampler=soxr`. Asking for `sample_rate: 48000` with `format: "wav"` is outside the documented set.

Minimal consistency-first request:

```json
{
  "text": "One apple. One gym. One very confused pineapple.",
  "reference_id": "<voice-model-id>",
  "temperature": 0.6,
  "top_p": 0.7,
  "repetition_penalty": 1.2,
  "chunk_length": 300,
  "min_chunk_length": 50,
  "condition_on_previous_chunks": true,
  "normalize": true,
  "language": "en",
  "format": "wav",
  "sample_rate": 44100,
  "latency": "normal",
  "prosody": { "speed": 1.0, "volume": 0, "normalize_loudness": true },
  "features": ["quality-guard"]
}
```

Why these values: `temperature 0.6` is below the 0.7 default, which is the documented "lower = more consistent" direction. `chunk_length 300` is the maximum, so the server makes the fewest possible internal splits. `condition_on_previous_chunks: true` is the default but must be sent explicitly, because it is the single field that makes multi-chunk synthesis sound like one performance. `normalize_loudness` keeps perceived level steady across internal chunks.

### 2.4 The OpenRouter caveat (this repo currently routes through it)

`pipeline/audio/openrouter_tts.py` posts to `https://openrouter.ai/api/v1/audio/speech` with `model: fish-audio/s2.1-pro-free:free` and `input_references`.

OpenRouter's own model metadata for that endpoint says:

```json
"architecture": {"modality": "text->speech", "input_modalities": ["text"], "output_modalities": ["speech"]},
"supported_parameters": [],
"supports_voice_cloning": true,
"supports_multiple_audio_references": false
```

Read that carefully:

- `supported_parameters: []` means **no** `temperature`, `top_p`, `repetition_penalty`, `chunk_length`, `condition_on_previous_chunks`, `seed`. None of the consistency knobs survive the proxy.
- `supports_multiple_audio_references: false` means no multi-reference anchoring.
- There is no timestamp endpoint. Alignment has to be done offline.
- The free tier is explicitly "intended for testing, prototyping, and low-volume applications" without "production latency or availability" guarantees.

So the current path produces a different-sounding render nearly every call, and `pipeline/audio/timing.py` compensates by scaling every caption by `final_duration / planned_duration`. That scale is only correct if the speaking rate is constant across the whole script. Fish varies rate per sentence, so the middle of the video drifts even when the total duration matches.

If voice consistency matters (it does), call Fish directly. The direct API gives `reference_id`, the full parameter set, and word timestamps. OpenRouter is a convenience proxy, not a voice-locking layer.

### 2.5 Other providers - what to use them for

**ElevenLabs.** `POST /v1/text-to-speech/{voice_id}` with `model_id`, `voice_settings {stability, similarity_boost, use_speaker_boost, style, speed}`, `seed`, `previous_text` / `next_text`, `previous_request_ids` / `next_request_ids` (max 3, IDs must be <2 h old), `apply_text_normalization`, pronunciation dictionary locators (max 3). Default output `mp3_44100_128`. Request stitching is the correct fix for prosody reset when segmenting. `seed` is documented as best-effort: "determinism is not guaranteed". Request stitching is not available on `eleven_v3`.

**OpenAI.** `POST /v1/audio/speech`, models `gpt-4o-mini-tts` / `tts-1` / `tts-1-hd`, voices `alloy, ash, ballad, coral, echo, fable, nova, onyx, sage, shimmer, verse, marin, cedar` (the smaller set for `tts-1*`). Formats `mp3, opus, aac, flac, wav, pcm`; PCM is 24 kHz 16-bit mono. `instructions` accepts free-text delivery direction. There is no seed and no reference audio; consistency comes from the voice ID alone. Fine for a consistent read, bad for a specific brand voice.

**edge-tts.** `edge-tts --voice en-US-X-Neural --rate=-5% --volume=+0% --pitch=-2Hz --write-subtitles out.srt`. Negative values need `--rate=-50%` syntax or argparse eats the sign. Custom SSML is deliberately unsupported (one `<voice>`, one `<prosody>`). Emits word-boundary events, which is genuinely useful for free alignment. No seed, no cloning, and the voice is recognisably "the Windows voice" - fine as a fallback, not as a brand voice.

**Google Cloud TTS.** Voice tiers: Chirp 3 HD, Chirp 3 Instant Custom Voice, Gemini-TTS, Studio, Neural2, WaveNet, Standard. `AudioConfig.effectsProfileId` accepts `wearable-class-device`, `handset-class-device`, `headphone-class-device`, `small-bluetooth-speaker-class-device`, `medium-bluetooth-speaker-class-device`, `large-home-entertainment-class-device`, `large-automotive-class-device`, `telephony-class-application`. For vertical video, `handset-class-device` is the honest choice - the audience is on a phone speaker. Chirp 3 HD does not support SSML or rate/pitch parameters.

**Kokoro-82M.** `pip install kokoro>=0.9.2 soundfile`, plus `espeak-ng` on PATH. `KPipeline(lang_code='a')`, `pipeline(text, voice='af_heart')`. 54 voices, 8 languages, 24 kHz output, Apache-2.0. StyleTTS2 + ISTFTNet, non-autoregressive, so the same (text, voice, style) is reproducible - which makes it the best *free local* option for consistency. Quality is below Fish but the determinism is real.

**Piper.** Development moved to `OHF-Voice/piper1-gpl`. The voice *is* the `.onnx` file, so output is deterministic for a given model. Fast on CPU. Robotic prosody; acceptable for UI/notification audio, weak for narrative shorts.

### 2.6 RECOMMENDATION: single-call TTS, not segmented TTS

**Use exactly one Fish Audio call per video.**

The reasoning is arithmetic, not taste:

- This pipeline renders 15-30 s videos (`core/config.py`: `min_duration_seconds=15`, `max_duration_seconds=30`).
- At the configured 2.2 words/s, that is **33-66 words**, roughly **200-420 characters**.
- Fish's `chunk_length` range is 100-300 characters, and `chunk_length=300` is the max. A 420-character script becomes 2 internal chunks, handled by the server with `condition_on_previous_chunks=true`.
- So the entire narration fits in a single HTTP request with room to spare. There is no technical reason to split it.

What single-call buys you:

1. **Zero timbre jumps.** One conditioning pass, one speaker embedding, one decode context.
2. **Zero prosody resets.** The model sees the whole arc; sentence 4 knows sentence 3 happened.
3. **Zero seam artefacts.** No concatenation, no encoder delay, no crossfade, no click.
4. **One loudness decision** instead of N.
5. **Native word timestamps** from the same call, already in the same timebase as the audio.

What segmented TTS costs, concretely:

- Every independently encoded MP3/AAC chunk carries encoder delay (MP3 decoder delay is ~529 samples, AAC priming is 1024 or 2112 samples depending on encoder). Concatenating compressed chunks shifts every seam by 10-45 ms, cumulatively. This alone can exceed the 33 ms frame budget.
- Each chunk re-normalises independently, producing level steps.
- Each chunk re-conditions from scratch, producing the "list of announcements" cadence.

**Do not segment for latency reasons either.** A 30 s script renders in a few seconds on `s2.1-pro`; the pipeline is not latency-bound, it is quality-bound.

**When segmentation is unavoidable** (>1500 characters, i.e. a >2 minute video): split at paragraph boundaries only, never mid-sentence, and follow 2.7.

### 2.7 If you must segment - the rules that keep it listenable

1. Split on `\n\n` or sentence-ending punctuation followed by a paragraph break. Never split inside a sentence.
2. Send the **same** `reference_id`, `temperature`, `top_p`, `repetition_penalty`, `prosody`, `language` for every chunk. Persist the whole config object, not just the voice id.
3. Set `condition_on_previous_chunks: true` and keep `chunk_length` at 300 so the server does the minimum internal splitting.
4. Request **WAV**, not MP3. Concatenate PCM. Only encode to AAC once, at the very end.
5. Normalise each chunk to a **common** target (-18 LUFS, not -14) with `loudnorm` linear mode, then concatenate, then normalise the whole to -14. Normalising each chunk to -14 and then again to -14 double-compresses.
6. Join with a 20-30 ms equal-power crossfade (`acrossfade=d=0.025:c1=tri:c2=tri`). 100 ms - pydub's default - is an audible hole in speech.
7. If the provider supports it (ElevenLabs), also pass `previous_text` / `next_text` and `previous_request_ids`. Fish has no equivalent; this is another reason to prefer single-call.
8. After concatenation, run the timbre check in 2.9 before rendering. A 30 s video is cheap to re-render; a published one is not.

### 2.8 Word-level alignment

Ranked by fit for this pipeline.

**(a) Fish native timestamps - preferred.**

`POST /v1/tts/stream/with-timestamp` returns Server-Sent Events. Each `message` event:

```json
{
  "audio_base64": "<chunk>",
  "content": "<text covered by this chunk>",
  "alignment": {
    "audio_duration": 16.24,
    "segments": [{"text": "I", "start": 0.0, "end": 0.16}]
  },
  "chunk_seq": 0,
  "chunk_audio_offset_sec": 0.0
}
```

Three rules from the spec that are easy to get wrong:

1. `alignment` is a **cumulative snapshot per `chunk_seq`**. Replace the previous snapshot for that chunk; do not append its segments.
2. Segment times are **relative to the chunk**. Add `chunk_audio_offset_sec` to get absolute times in the full file.
3. Word text is normalised: `"can't"` → `"can't"`, `"it's"` → `"its"`, `"I've"` → `"Ive"`. Apostrophes are stripped. Naive string matching against your script will fail. Normalise both sides: lowercase, strip everything that is not `[a-z0-9]`, then match.

Consumer:

```python
def absolute_words(events: list[dict]) -> list[dict]:
    """events: parsed SSE payloads, in arrival order."""
    latest: dict[int, dict] = {}
    for ev in events:
        latest[ev["chunk_seq"]] = ev          # replace, do not append
    words: list[dict] = []
    for seq in sorted(latest):
        ev = latest[seq]
        offset = float(ev["chunk_audio_offset_sec"])
        alignment = ev.get("alignment") or {}
        for seg in alignment.get("segments", []):
            words.append({
                "text": seg["text"],
                "start": offset + float(seg["start"]),
                "end": offset + float(seg["end"]),
            })
    return words
```

**(b) `stable-ts` - preferred offline fallback.**

`pip install -U stable-ts`. The project's development is paused, but it has the one API that matters here: aligning a **known** transcript, not transcribing.

```python
import stable_whisper
model = stable_whisper.load_model("base")           # or "small", "medium"
result = model.align("voice_master.wav", script_text, language="en")
for word in result.all_words():
    print(word.word, word.start, word.end)
```

Because the text is given, the aligner only has to place known words on the audio - far more accurate than free transcription, and it cannot hallucinate words. `align_words()` is available when you already have segment objects. Useful flags: `word_timestamps=True`, `regroup()`, `suppress_silence`, `vad=True`.

**(c) WhisperX - best accuracy, heaviest.**

`pip install whisperx` (`pip install "whisperx[fast]"` for the Numba path). faster-whisper backend plus wav2vec2 phoneme alignment, ~70x realtime with large-v2. Needs <8 GB VRAM for large-v2; CPU works with `--compute_type int8 --device cpu` but is slow. Requires one wav2vec2 model per language. Overkill for 30 s of known text, but the word boundaries are the tightest available.

**(d) whisper-timestamped.**

`pip install whisper-timestamped`. DTW on cross-attention, multilingual, CPU-first install documented, per-word confidence, `--accurate`, `vad=True`. Good middle ground; no separate phoneme model needed.

**(e) aeneas - do not use for new work.**

Version 1.7.3, last released 2017, AGPLv3, MFCC + DTW, requires eSpeak, officially supports only Debian with Python 2.7/3.5. Word-level output is materially worse than any ASR-based aligner. It appears in every "forced alignment" list and should be skipped.

**Recommendation:** native Fish timestamps for the happy path; `stable-ts align()` when timestamps are missing (OpenRouter path, edge-tts without subtitles, or a provider outage). Never estimate by uniform scaling.

### 2.9 Detecting and fixing a timbre jump

Run this before the render, not after.

**Cheap signals (no model download):**

```python
import numpy as np, librosa

def timbre_report(path: str, win: float = 1.5) -> dict:
    y, sr = librosa.load(path, sr=24000, mono=True)
    hop = 480
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20, hop_length=hop)
    frames_per_win = max(1, int(win * sr / hop))
    # window means
    n = mfcc.shape[1] // frames_per_win
    windows = [mfcc[:, i * frames_per_win:(i + 1) * frames_per_win].mean(axis=1)
               for i in range(n)]
    global_mean = mfcc.mean(axis=1)
    dists = [1 - np.dot(w, global_mean) /
             (np.linalg.norm(w) * np.linalg.norm(global_mean) + 1e-9)
             for w in windows]
    f0, _, _ = librosa.pyin(y, fmin=60, fmax=400, sr=sr, hop_length=hop)
    return {
        "mfcc_max_dist": float(np.max(dists)) if dists else 0.0,
        "mfcc_median_dist": float(np.median(dists)) if dists else 0.0,
        "f0_median_hz": float(np.nanmedian(f0)),
    }
```

**Better signal (speaker embedding):** `resemblyzer` or `speechbrain/spkrec-ecapa-voxceleb`. Embed each 1.5 s window, cosine-compare to the whole-file embedding. ECAPA is trained for exactly this; MFCC distance confuses "different emotion" with "different person".

**Thresholds (heuristic - calibrate on your own voice):**

| Signal | OK | Investigate | Likely jump |
|---|---|---|---|
| MFCC max cosine distance vs global mean | < 0.08 | 0.08-0.15 | > 0.15 |
| MFCC window-to-window delta | < 2x median | 2-3x median | > 3x median |
| Speaker-embedding cosine similarity | > 0.85 | 0.75-0.85 | < 0.75 |
| Median F0 shift between halves | < 8 % | 8-15 % | > 15 % |
| Spectral centroid shift | < 10 % | 10-20 % | > 20 % |
| Per-chunk LUFS delta | < 1.0 LU | 1.0-2.0 | > 2.0 |

**Repair ladder - stop at the first rung that works:**

1. Re-render only the offending chunk with the same `reference_id` and `temperature` lowered to 0.5.
2. Re-render the chunk **plus one preceding sentence**, then discard the preceding sentence's audio. This restores prosody context; it is the cheapest fix for prosody reset.
3. Re-render the whole sentence group that contains the seam.
4. Match levels (loudnorm linear to the global target), apply a 30 ms equal-power crossfade, and listen again.
5. Re-render the entire script.
6. Switch provider for the **whole video**. Never mix two providers inside one video - a consistent B-quality voice beats an inconsistent A-quality one.

---

## 3. Mixing and tuning

### 3.1 Bus architecture and gain budget

```
TTS -> voice chain -> loudnorm(-14) ------------------+
                                                      |
music bed -> loudnorm(-30) -> sidechain duck --------+--> amix -> master limiter -> -14 LUFS
                                                      |
SFX -> trim -> loudnorm(-20) -> peak limit ----------+
```

Why duck the music instead of just turning it down: a static -30 LUFS bed is inaudible in quiet passages and still fights the voice in loud ones. Ducking follows the speech envelope, so the bed stays present without masking consonants.

### 3.2 Voice chain - exact filter string

```text
highpass=f=85:poles=2,
equalizer=f=220:t=q:w=1.0:g=-1.5,
equalizer=f=3200:t=q:w=1.0:g=1.5,
deesser=i=0.35:m=0.5:f=0.5,
acompressor=threshold=0.063:ratio=3:attack=8:release=180:makeup=1.6:knee=2.8:detection=rms,
loudnorm=I=-14:TP=-1.0:LRA=7:...
```

Rationale, stage by stage:

| Stage | Setting | Why |
|---|---|---|
| `highpass` | 85 Hz, 2 poles (12 dB/oct) | removes rumble, plosive energy and DC. 85 Hz keeps a male fundamental intact; use 100 Hz for female voices. |
| `equalizer` 220 Hz | -1.5 dB, Q 1.0 | mud/proximity build-up on synthetic voices |
| `equalizer` 3200 Hz | +1.5 dB, Q 1.0 | presence/intelligibility on phone speakers |
| `deesser` | `i=0.35`, `m=0.5`, `f=0.5` | tames the 5-8 kHz sibilance TTS exaggerates. `i` is intensity 0-1; 0.35 is audible but not lisping. |
| `acompressor` | threshold `0.063` (-24 dBFS), ratio 3:1, attack 8 ms, release 180 ms, makeup `1.6`, knee 2.8 | evens syllable level before loudnorm. See the units warning below. |
| `loudnorm` | -14 / -1.0 / 7 | program target |

**`acompressor` unit trap:** `threshold` is a **linear amplitude**, not dB. Default 0.125 = -18 dBFS. Range 0.00097563 to 1. `makeup` is also a **linear multiplier** from 1 to 64, so `makeup=1` is no gain and `makeup=2` is +6 dB. Writing `threshold=-18dB` does not parse; compute the linear value:

```python
def db_to_lin(db: float) -> float:
    return 10 ** (db / 20.0)

# -24 dBFS -> 0.0631
threshold = db_to_lin(-24)
# +4.1 dB -> 1.6
makeup = db_to_lin(4.1)
```

`sidechaincompress` uses the same linear convention for `threshold` and `makeup`.

### 3.3 Music bed and sidechain ducking

Bed preparation:

```bash
ffmpeg -y -i music_source.wav \
  -af "highpass=f=120,lowpass=f=9000,loudnorm=I=-30:TP=-6:LRA=8" \
  -ar 48000 -ac 2 -c:a pcm_s24le music_bed.wav
```

`lowpass=f=9000` carves a pocket for consonants; `highpass=f=120` removes the sub content that only muddies a phone speaker.

Full mix graph. Note the `asplit` - `sidechaincompress` consumes its sidechain input, so the voice needs a second copy for the final `amix`:

```bash
ffmpeg -y -hide_banner -nostats \
  -i voice_master.wav -i music_bed.wav -i sfx.wav \
  -filter_complex "\
[0:a]highpass=f=85:poles=2,deesser=i=0.35:m=0.5:f=0.5,acompressor=threshold=0.063:ratio=3:attack=8:release=180:makeup=1.6:knee=2.8:detection=rms[voice0];\
[voice0]asplit=2[voice][sc];\
[1:a]highpass=f=120,lowpass=f=9000,volume=-2dB[music];\
[music][sc]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=300:knee=2.8:detection=rms:link=average:level_sc=1[ducked];\
[2:a]volume=-6dB,alimiter=limit=0.5:attack=5:release=50:level=disabled[sfx];\
[ducked][voice][sfx]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0[mix];\
[mix]alimiter=limit=0.891:attack=5:release=50:level=disabled[out]" \
  -map "[out]" -ar 48000 -ac 2 -c:a pcm_s24le mix_master.wav
```

**`amix` trap:** `amix` defaults to `normalize=1`, which divides the sum by the number of inputs. Three inputs at full level come out 9.5 dB quieter than expected, and the loudnorm stage then boosts the noise floor to compensate. Always pass `normalize=0` and manage levels explicitly.

Ducking settings, with the reasoning:

| Parameter | Value | Why |
|---|---|---|
| `threshold` | `0.05` (-26 dBFS) | voice RMS sits around -18 dBFS, so this triggers on actual speech, not room tone |
| `ratio` | 6 | ~7 dB of duck on a -18 dBFS voice; audible space without pumping |
| `attack` | 20 ms | fast enough to open before the first consonant |
| `release` | 300 ms | slow enough not to chatter between words |
| `knee` | 2.8 | soft onset, avoids a "gate" feel |
| `detection` | `rms` | smoother than peak for speech |
| `level_sc` | 1 | sidechain unity |

`alimiter=limit=0.891` is -1.0 dBFS linear (`10 ** (-1/20) = 0.891`). `level=disabled` keeps the limiter from auto-normalising, which would undo the loudnorm target.

### 3.4 Ducking in pydub (when ffmpeg is not in the path)

pydub has no sidechain compressor. Implement the envelope directly - this is more controllable than `overlay(gain_during_overlay=...)`, which only ducks for the duration of the overlaid segment:

```python
import numpy as np
from pydub import AudioSegment

def duck_music(music: AudioSegment, voice: AudioSegment,
               depth_db: float = -9.0,
               attack_ms: float = 120.0,
               release_ms: float = 280.0,
               thresh_dbfs: float = -34.0) -> AudioSegment:
    sr = music.frame_rate
    # mono float envelope of the voice
    v = np.array(voice.set_channels(1).get_array_of_samples(), dtype=np.float32)
    v /= max(1, np.iinfo(voice.array_type).max)
    block = max(1, int(sr * 0.02))                     # 20 ms
    n = len(v) // block
    rms = np.sqrt(np.mean(v[:n * block].reshape(n, block) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-12)

    target_gain = np.where(db > thresh_dbfs, depth_db, 0.0)
    # one-pole smoothing, asymmetric attack/release
    a_att = np.exp(-1.0 / (sr * attack_ms / 1000.0 / block))
    a_rel = np.exp(-1.0 / (sr * release_ms / 1000.0 / block))
    g = np.zeros_like(target_gain)
    for i in range(1, len(target_gain)):
        coef = a_att if target_gain[i] < g[i - 1] else a_rel
        g[i] = coef * g[i - 1] + (1 - coef) * target_gain[i]

    # upsample the gain curve from blocks back to samples
    music_frames = len(music.get_array_of_samples()) // music.channels
    gain = np.repeat(g, block)
    if len(gain) < music_frames:
        gain = np.pad(gain, (0, music_frames - len(gain)), mode="edge")
    lin = 10 ** (gain[:music_frames] / 20.0)
    per_sample = np.repeat(lin, music.channels)

    samples = np.array(music.get_array_of_samples(), dtype=np.float32)
    per_sample = per_sample[:len(samples)]
    ducked = (samples * per_sample).astype(np.int16)
    return music._spawn(ducked.tobytes())
```

Note `depth_db=-9.0` means "9 dB down while speaking", on top of the bed's static -30 LUFS. Final bed under voice ≈ -39 LUFS, which is roughly 25 dB below the voice - audible as texture, never as competition.

### 3.5 EQ, de-essing and compression reference

| Tool | ffmpeg | Typical value | Notes |
|---|---|---|---|
| High-pass | `highpass=f=85:poles=2` | 85 Hz male, 100 Hz female | 2 poles = 12 dB/oct; 4 poles for rumble-heavy sources |
| Low-pass (music) | `lowpass=f=9000` | 8-10 kHz | leaves the 10-16 kHz band for sibilance |
| De-esser | `deesser=i=0.35:m=0.5:f=0.5` | `i` 0.2-0.5 | `m` = amount, `f` = frequency ratio 0-1, `s` = output sibilance |
| Compressor | `acompressor=threshold=0.063:ratio=3:attack=8:release=180:makeup=1.6` | 3:1, 8 ms, 180 ms | speech; 4:1-6:1 if the platform is phone-only |
| Dialogue enhance | `dialoguenhance` | `original` / `enhance` | one-shot alternative to EQ+compression, less controllable; tune by ear |
| Limiter | `alimiter=limit=0.891:attack=5:release=50:level=disabled` | -1.0 dBFS | linear, not dB |

Compression ratios for social: 3:1 is transparent, 4:1-6:1 survives phone speakers and platform re-encoding. Above 8:1 speech starts to sound fatiguing over 30 s.

### 3.6 Per-segment normalisation (when you must)

If you concatenate chunks, normalise each to **-18 LUFS**, not -14:

```bash
# per chunk
ffmpeg -y -i chunk.wav -af "loudnorm=I=-18:TP=-3:LRA=6:print_format=json" -f null -
# then linear pass 2 at -18, then concatenate, then one final -14 pass on the joined file
```

Two-stage is correct; single-stage per chunk to -14 then a second global pass to -14 is not. The -18 intermediate leaves 4 LU of headroom for the join and the final pass.

**Do not per-segment normalise a single-call render.** It has no segments, and running loudnorm on 2 s windows destroys its internal dynamics.

### 3.7 Silence, fades and crossfades

Trim head/tail only - keep internal pauses, they are performance:

```bash
ffmpeg -y -i voice_raw.wav \
  -af "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05:start_duration=0.02:detection=rms,\
silenceremove=stop_periods=1:stop_threshold=-45dB:stop_silence=0.10:detection=rms" \
  voice_trimmed.wav
```

`stop_periods=-1` removes *all* internal silence - never use it on narration, it deletes the pauses that make speech intelligible.

| Join | Duration | Curve |
|---|---|---|
| TTS chunk -> TTS chunk | 20-30 ms | `tri` (equal power) |
| Sentence -> sentence (kept pause) | 120-250 ms of real silence | none |
| SFX -> bed | 20 ms fade out | `exp` |
| Music in | 300-500 ms | `exp` |
| Music out | 500-800 ms | `exp` |
| Video end | 200 ms audio fade | `tri` |

pydub's `append()` defaults to a **100 ms** crossfade. For speech that is an audible dip. Always pass `crossfade=25`.

ffmpeg equivalent:

```bash
ffmpeg -i a.wav -i b.wav -filter_complex "acrossfade=d=0.025:c1=tri:c2=tri" out.wav
```

`acrossfade` defaults to `nb_samples=44100` if neither `d` nor `nb_samples` is given - at 44.1 kHz that is a **1 second** crossfade. Always pass `d`.

---

## 4. Audio/visual sync

### 4.1 Sync budget

At 30 fps, 1 frame = 33.333 ms. Everything below is expressed in both.

| Relationship | Target | Warn | Fail |
|---|---|---|---|
| Visual cut vs narration word onset | 0 ms | > 1 frame (33 ms) | > 2 frames (66 ms) |
| Caption word highlight vs word onset | 0 ms | > 1 frame | > 2 frames |
| Caption end vs word end | 0 ms | > 2 frames | > 4 frames (133 ms) |
| Music hit vs visual cut | 0 ms | > 1 frame | > 2 frames |
| Audio stream start vs video stream start | 0 samples | > 1 ms | > 20 ms |
| Cumulative drift over 30 s | 0 ms | > 1 frame | > 2 frames |
| Lip sync (talking head, if ever added) | 0 ms | +45 / -125 ms | +90 / -185 ms |

The lip-sync row is ITU-R BT.1359: audio *leading* picture by 45 ms is detectable, audio *lagging* by 125 ms is detectable; the acceptability limits are +90 / -185 ms. Those are broadcast tolerances - far looser than what a viewer tolerates on a 20 s short, where a cut that lands one frame late reads as sloppy. Hence the 2-frame failure gate for cuts.

### 4.2 Word-to-shot mapping

The rule that matters: **a cut must never be late.** A visual that arrives 1 frame early is invisible; one that arrives 1 frame late is noticeable. So floor start times and ceil end times.

```python
import math

def cut_in(word_start: float, fps: int = 30, preroll_frames: int = 2) -> float:
    """Visual should already be on screen when the word is heard."""
    f = math.floor(word_start * fps) - preroll_frames
    return max(0.0, f / fps)

def cut_out(word_end: float, fps: int = 30) -> float:
    """Hold the shot until the word is definitely over."""
    return math.ceil(word_end * fps) / fps
```

Algorithm:

1. Take `words[]` from 2.8, sorted by `start`.
2. Group words into shots: 1-5 words per shot (`caption_max_words=5` in `core/config.py`), breaking at punctuation and at clause boundaries.
3. `shot.start = cut_in(first_word.start)`, `shot.end = cut_out(last_word.end)`.
4. Clamp duration to `[0.6 s, 3.5 s]` (`min_scene_seconds=1.0` and `max_shot_seconds=3.5` in config - 0.6 s is the hard floor for legibility, config's 1.0 s is the planning target).
5. If clamping breaks the word mapping, split the shot rather than stretching it.
6. Enforce monotonic, non-overlapping: `shot[i].start = max(shot[i].start, shot[i-1].end)`.
7. Re-quantise to frames *after* all adjustments, using floor for starts and ceil for ends.
8. Caption text for a shot = the words it contains, joined. Never the planned sentence - the plan and the render disagree by design.

`preroll_frames=2` (66 ms) means the picture lands 2 frames before the word. That is deliberate: it accounts for decode/render latency on the player and for the fact that perception binds the *onset* of a sound to the *nearest* visual event, biased toward the earlier one.

### 4.3 Onset detection with librosa

`librosa.onset.onset_detect` signature and defaults (current docs):

```text
librosa.onset.onset_detect(
    *, y=None, sr=22050, onset_envelope=None, hop_length=512,
    backtrack=False, energy=None, units="frames",
    normalize=True, sparse=True, **kwargs,
)
```

Default peak-picking parameters, computed from `sr` and `hop_length`: `pre_max=30 ms`, `post_max=0 ms`, `pre_avg=100 ms`, `post_avg=100 ms + 1 frame`, `wait=30 ms`, `delta=0.07`. `backtrack=True` rolls each onset back to the nearest preceding local minimum of the energy function - which is what you want when using onsets as slice points.

At 48 kHz with `hop_length=480`, one frame is exactly 10 ms, which is 3x finer than a video frame:

```python
import librosa
import numpy as np

def onsets(path: str, hop: int = 480) -> np.ndarray:
    y, sr = librosa.load(path, sr=48000, mono=True)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, n_fft=2048)
    return librosa.onset.onset_detect(
        onset_envelope=env, sr=sr, hop_length=hop,
        units="time", backtrack=True, delta=0.07,
    )
```

**What this is good for, and what it is not.** Speech onset detection fires on plosive bursts and vowel onsets, not on word boundaries. It is reliable for:
- refining a known word timestamp when the word begins with a plosive (/p t k b d g/),
- placing SFX hits,
- finding the exact end of trailing silence.

It is **not** reliable for discovering words, and it will miss word-initial vowels that follow a continuant (e.g. "so I" - the /s/ masks the /aɪ/ onset). Use it as a +/-40 ms refinement of a word timestamp, never as the source of truth.

Refinement rule:

```python
def snap_to_onset(t: float, onsets_arr: np.ndarray, tol: float = 0.040) -> float:
    if len(onsets_arr) == 0:
        return t
    nearest = onsets_arr[np.argmin(np.abs(onsets_arr - t))]
    return float(nearest) if abs(nearest - t) <= tol else t
```

madmom was evaluated and rejected: its onset docs page is effectively empty and the project has no maintained release path for current Python. librosa + a forced aligner covers everything needed here.

### 4.4 Verifying sync after the render

Three checks, cheapest first.

**(1) Stream start times and duration parity.**

```bash
ffprobe -v error -show_entries stream=index,codec_type,start_time,duration -of csv=p=0 out_final.mp4
```

Both streams must report `start_time=0.000000`, and `|video_duration - audio_duration| <= 0.0333`.

**(2) Cut-vs-word audit.** Extract the frame at each shot boundary and confirm the expected visual is present:

```bash
ffmpeg -v error -ss 3.233 -i out_final.mp4 -frames:v 1 -y shot_003.png
```

Then compare against the planned shot list. Automate the numeric half: assert `abs(shot.start - word.start) <= 0.066`.

**(3) Drift check.** Compare the first and last word timestamps in the delivered file against the alignment:

```python
assert abs(words[0]["start"] - 0.0) < 0.100
assert abs(words[-1]["end"] - audio_duration) < 0.150
mid = len(words) // 2
assert abs(words[mid]["start"] - expected_mid) < 0.100   # catches compression, not just endpoints
```

A pass on the endpoints with a fail at the midpoint means the audio was time-stretched somewhere (usually `atempo`, `aresample=async`, or a variable-rate TTS chunk). That is the failure mode uniform scaling in `pipeline/audio/timing.py` cannot detect, because it only reconciles totals.

### 4.5 Sync failure modes and their causes

| Symptom | Cause | Fix |
|---|---|---|
| Progressive drift, worse at the end | uniform duration scaling of per-sentence timings | word-level alignment (2.8) |
| Every cut ~30 ms late | cut placed at `word.start` instead of 2 frames before | `cut_in()` preroll |
| Cuts land on the wrong word | alignment matched on raw text with apostrophes | normalise both sides |
| Audio starts ~20 ms after video | AAC priming not compensated | trim/`-shortest`, verify start_time |
| Growing offset after concatenating chunks | MP3/AAC encoder delay per chunk | concatenate WAV, encode once |
| Captions end early on the last word | `ceil` missing on `end` | `cut_out()` |
| Whole track drifts after a speed change | `atempo` applied to audio only | apply the same factor to all timings, or do not speed-change |

---

## 5. Reference implementation blueprint

Proposed module layout (does not exist yet - current code is `pipeline/audio/{processor,openrouter_tts,timing,scribe,timeline,qa}.py`):

```
pipeline/audio/
  tts.py        # provider abstraction; single-call Fish; returns (wav, raw_events)
  align.py      # native timestamps -> words[]; stable-ts fallback; text normalisation
  mix.py        # voice chain, music bed, sidechain duck, SFX, amix
  master.py     # two-pass loudnorm, gates
  verify.py     # ebur128, ffprobe, drift, timbre
```

Stage order, with the artefact each stage owns:

1. **script** -> text + planned sentence/word split (planning only; the render will disagree).
2. **tts** -> `voice_raw.wav` (44.1 kHz mono PCM) + `events.json` (SSE payloads, unmodified).
3. **align** -> `timing.json` (words with absolute times). Never scale; always measure.
4. **mix** -> `mix_master.wav` (48 kHz stereo PCM).
5. **master** -> `audio_master.wav` at -14 LUFS / -1.0 dBTP.
6. **render** -> `render_master.mp4` (video only, CFR 30).
7. **encode** -> `out_final.mp4` (1.7 command).
8. **verify** -> gates in 1.8, 4.4, 2.9.

### 5.1 Timing contract

The single source of truth between audio and video. Everything downstream reads this and nothing else:

```json
{
  "audio": "voice_master.wav",
  "sample_rate": 48000,
  "duration": 27.412,
  "loudness": { "i": -14.02, "tp": -1.08, "lra": 6.3 },
  "words": [
    { "text": "One", "start": 0.412, "end": 0.671, "confidence": 0.98 },
    { "text": "apple", "start": 0.671, "end": 1.043, "confidence": 0.97 }
  ],
  "sentences": [
    { "text": "One apple.", "start": 0.412, "end": 1.043, "word_range": [0, 2] }
  ],
  "shots": [
    { "index": 0, "start": 0.345, "end": 1.077, "word_range": [0, 2], "caption": "One apple" }
  ]
}
```

Invariants a validator should assert:

- `words` sorted, non-overlapping, `end > start`.
- `words[0].start >= 0`, `words[-1].end <= duration + 0.05`.
- `shots` sorted, non-overlapping, `word_range` contiguous and covering all words exactly once.
- every `shot.start <= words[word_range[0]].start` (cut never late).
- every `shot.end >= words[word_range[1] - 1].end`.
- `abs(shot.end - shot.start) <= 3.5 + 1/30`.

### 5.2 QA gates (make these fail the build, not warn)

| Gate | Threshold | Stage |
|---|---|---|
| Integrated loudness | -14.5 .. -13.5 LUFS | verify |
| True peak | <= -0.8 dBTP (allow AAC overshoot) | verify |
| Duration vs plan | +/-1.5 s | verify |
| Audio/video duration delta | <= 1 frame | verify |
| Stream start times | both 0.000 | verify |
| Word coverage of script | >= 98 % of tokens matched | align |
| Timbre max MFCC distance | < 0.15 | align |
| Cut lateness | no shot starts after its first word | timing |
| Silence at head | <= 120 ms | mix |
| Clipped samples | 0 at -1 dBFS | master |

### 5.3 Repo findings (read-only observations, no files changed)

These are inconsistencies the research surfaced. They are listed here so the implementer does not have to rediscover them.

1. **Four different loudness targets in the codebase.**
   - `core/config.py:228` -> `loudnorm=I=-16:TP=-2.0:LRA=11,alimiter=limit=0.794` (-16 LUFS, -2 dBTP)
   - `pipeline/audio_generator.py:134` -> `loudnorm=I=-14:LRA=7:TP=-2` (-14 LUFS, -2 dBTP)
   - `pipeline/background_music_mixer.py:175` (music) -> `loudnorm=I=-29:LRA=10:TP=-3`
   - `pipeline/background_music_mixer.py:336` (final) -> `loudnorm=I=-13:LRA=6:TP=-1`
   - `pipeline/chatterbox_audio_generator.py:350` -> `loudnorm=I=-13:LRA=5:TP=-1.5`
   
   A file that passes through more than one of these is normalised 2-3 times, and the last stage wins. Pick one final target (-14 / -1.0 / LRA 7) and apply it exactly once, at the end of the mix.

2. **`core/config.py` applies `alimiter` after a single-pass `loudnorm`.** That is defensible for the single-pass path (see 1.5.3), but if the two-pass path is adopted, the limiter becomes redundant and should be dropped so true peak is controlled by `TP` alone.

3. **`pipeline/audio/timing.py` scales all caption intervals by `final_duration / planned_duration`.** This is only exact when the speaking rate is constant. Fish varies rate per sentence. Replace with word-level timings (2.8); keep the scaling only as a last-resort fallback when alignment fails entirely.

4. **`pipeline/audio/openrouter_tts.py` routes through OpenRouter**, whose model metadata for `fish-audio/s2.1-pro-free:free` reports `supported_parameters: []`, `supports_multiple_audio_references: false`. That means no `temperature`, no `condition_on_previous_chunks`, no timestamps. Direct `api.fish.audio` with `reference_id` is the only way to get voice locking.

5. **`core/config.py` sets `words_per_second: 2.2`**, described as calibrated on documentary-delivery Fish output. That is consistent with 2.2 wps at `prosody.speed=1.0`; do not change it without re-measuring, because it drives the 30 s duration gate.

6. **`min_duration_seconds=15` / `max_duration_seconds=30`** is exactly the regime where single-call TTS is free of trade-offs (33-66 words). Any future change to longer videos needs the segmentation rules in 2.7.

---

## 6. One-page cheat sheet

```text
MASTER TARGET      -14 LUFS integrated, -1.0 dBTP, LRA 7, 48 kHz, stereo

VOICE CHAIN        highpass 85Hz(2p) -> EQ 220Hz -1.5 -> EQ 3.2kHz +1.5
                   -> deesser i=0.35 -> acompressor 3:1/8ms/180ms makeup 1.6
                   -> loudnorm two-pass -14/-1.0/7 -> aresample 48k soxr

MUSIC              loudnorm -30 LUFS / TP -6 / LRA 8, lowpass 9k, highpass 120
DUCK               sidechaincompress thr=0.05 ratio=6 attack=20 release=300 knee=2.8
LEVELS             voice -14 | music -30 (-> -39 under speech) | sfx -20 peak
MIX                amix normalize=0  (never leave the default)
LIMITER            alimiter=limit=0.891:level=disabled   (only if single-pass)

TTS                ONE Fish call, s2.1-pro, reference_id, temperature 0.6,
                   top_p 0.7, repetition_penalty 1.2, chunk_length 300,
                   condition_on_previous_chunks true, format wav 44100
ALIGN              /v1/tts/stream/with-timestamp  (add chunk_audio_offset_sec,
                   replace snapshots per chunk_seq, normalise apostrophes)
FALLBACK           stable-ts model.align(audio, known_text, language="en")

CUT                floor(word.start*30) - 2 frames   (never late)
CAPTION END        ceil(word.end*30)
TOLERANCE          +/-1 frame ok, +/-2 warn, >2 fail

ENCODE             H.264 High 4.1, yuv420p, bt709, -g 15 -keyint_min 15
                   -sc_threshold 0 -bf 2, CFR 30, AAC-LC 256k 48k stereo,
                   -movflags +faststart, -shortest
VERIFY             ebur128=peak=true on the DELIVERED file, not the master
```

---

## Source URLs

Official specs and standards

- YouTube recommended upload encoding settings - https://support.google.com/youtube/answer/1722171?hl=en
- EBU R 128 (loudness) - https://tech.ebu.ch/docs/r/r128.pdf
- ITU-R BS.1770 (loudness measurement algorithm) - https://www.itu.int/rec/R-REC-BS.1770/en
- ITU-R BT.1359 (audio/video sync tolerances) - https://www.itu.int/rec/R-REC-BT.1359/en

ffmpeg

- Filter reference (loudnorm 8.97, deesser 8.82, dialoguenhance 8.83, acompressor 8.2, acrossfade 8.5, sidechaincompress 8.105, silenceremove 8.108) - https://ffmpeg.org/ffmpeg-filters.html
- loudnorm / EBU R128 normalisation wiki - https://trac.ffmpeg.org/wiki/AudioVolume

Fish Audio

- API index - https://docs.fish.audio/llms.txt
- TTS endpoint reference - https://docs.fish.audio/api-reference/endpoint/openapi-v1/text-to-speech
- OpenAPI schema (timestamp stream, alignment segments) - https://api.fish.audio/openapi.json
- TTS features (chunking, latency, conditioning, prosody) - https://docs.fish.audio/features/text-to-speech
- Voice cloning - https://docs.fish.audio/features/voice-cloning
- Emotion / control tags - https://docs.fish.audio/developer-guide/core-features/emotions

Other TTS providers

- ElevenLabs TTS API - https://elevenlabs.io/docs/api-reference/text-to-speech/convert
- ElevenLabs request stitching - https://elevenlabs.io/docs/eleven-api/guides/how-to/text-to-speech/request-stitching
- OpenAI text-to-speech guide - https://platform.openai.com/docs/guides/text-to-speech
- edge-tts - https://github.com/rany2/edge-tts
- Google Cloud TTS voices - https://cloud.google.com/text-to-speech/docs/list-voices-and-types
- Google Cloud TTS audio profiles - https://cloud.google.com/text-to-speech/docs/audio-profiles
- Kokoro-82M - https://huggingface.co/hexgrad/Kokoro-82M
- Piper (maintained fork) - https://github.com/OHF-Voice/piper1-gpl
- OpenRouter model metadata for Fish s2.1-pro-free - https://openrouter.ai/api/v1/models/fish-audio/s2.1-pro-free:free/endpoints
- OpenRouter audio guide - https://openrouter.ai/docs/guides/overview/multimodal/audio

Alignment and analysis

- WhisperX - https://github.com/m-bain/whisperX
- stable-ts - https://github.com/jianfch/stable-ts
- whisper-timestamped - https://github.com/linto-ai/whisper-timestamped
- aeneas (legacy, not recommended) - https://github.com/readbeyond/aeneas
- librosa `onset_detect` - https://librosa.org/doc/main/generated/librosa.onset.onset_detect.html
- librosa source (`onset.py`, default peak-picking constants) - https://github.com/librosa/librosa/blob/main/librosa/onset.py
- pydub API - https://github.com/jiaaro/pydub/blob/master/API.markdown
- pydub effects source (`compress_dynamic_range`, filters) - https://github.com/jiaaro/pydub/blob/master/pydub/effects.py

Platform loudness references (community-measured, since no official YouTube spec exists)

- Critical Listening Lab, YouTube loudness - https://www.criticallisteninglab.com/en/learn/loudness/youtube
- APU Software, YouTube audio loudness target - https://apu.software/youtube-audio-loudness-target/
- Critical Listening Lab, social media loudness - https://www.criticallisteninglab.com/en/learn/loudness/social-media
- LUFS Optimizer, Instagram Reels audio settings - https://lufsoptimizer.com/best-audio-settings-for-instagram-reels
- RSWaver, YouTube loudness standards - https://audio.rswaver.com/blog/youtube-loudness-standards.html
