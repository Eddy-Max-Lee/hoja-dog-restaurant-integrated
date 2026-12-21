# Hoja Web App

The web app shares the recorder project's Python modules and environment configuration.
Set `RECORDER_SRC_DIR` to the recorder's `src` directory when it is not at
`/code/hoja-ai-restaurant-recorder/src`.

For local runs, copy the recorder repository's `.env.example` to its ignored
`.env` file and fill in the required values. Both services load that one file.
For systemd deployment, both services read `/etc/default/hoja_recorder`; the
recorder's `enable_tanchigou.sh` creates the service definitions and generates
`FLASK_SECRET_KEY` and `HOJA_DOC_API_SECRET` there when absent.

Never commit either environment file. `FLASK_SECRET_KEY` signs web sessions,
and `HOJA_DOC_API_SECRET` authenticates bot requests to the internal document
API. Restart both services after changing a shared secret.

Set `ADMIN_LINE_USER_ID` in the same environment file to grant web admin
access. PostgreSQL connections require `POSTGRES_PASSWORD`; there is no
password embedded in the application.

## Booking preview audio

The booking preview uses the separate `foodiedog-demo-audio` systemd service.
It runs Sherpa-ONNX on the CPU with the
[vits-icefall-zh-aishell3 model](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html#aishell3-chinese-multi-speaker-174-speakers).
Place the extracted model folder in `/opt/foodiedog-demo-audio/models`.
The virtual environment at `/opt/foodiedog-demo-audio/venv` uses Flask 3.1.3,
Gunicorn 27.0.1, NumPy 2.2.6, OpenCC 0.1.7
(`opencc-python-reimplemented`), and Sherpa-ONNX 2.0.4.

The preview requests server-generated Taiwan Mandarin audio first. Set
`VOAI_API` in the private shared `.env` and restart `hoja_webapp` to use VOAI
Sota+ (佑希) for the clerk. The agent uses Azure Speech directly. Both voices
play at their original speed, including replay. If VOAI fails, the clerk uses
Azure Speech. If server audio is unavailable, the browser can use a local
`zh-TW` voice where supported.
For Azure Speech, put `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` in the
private shared `.env` and restart `hoja_webapp`. The preview uses
`zh-TW-HsiaoChenNeural` for the agent and `zh-TW-YunJheNeural` for the clerk.
If Azure shows a resource-specific Endpoint, set `AZURE_SPEECH_ENDPOINT` to
that HTTPS base URL as well.
The server attenuates persistent low notes in VOAI clips before caching and playback. Azure audio bypasses this filter.
Public demo lines are cached in each web worker; lines containing custom
contact details are not cached. If neither VOAI nor Azure is configured, the
existing local audio endpoint remains the server fallback.
The server audio service on loopback port 8791 caches up to 192 clips by
normalized text, speaker and model version. Playback and replay in the same
page also reuse the browser's audio buffer. The booking preview requests
`locale: zh-TW`, so the server returns 424 when Taiwan Mandarin clips are not
configured; the page never falls back to a non-Taiwan Chinese voice.

For BlueMagpie V2, [request access to the official weights](https://huggingface.co/OpenFormosa/BlueMagpie-TTS-v2)
and download them in an isolated BlueMagpie environment. On a machine with
enough memory, use that environment's Python to run
`booking_demo_blue_magpie.py --checkout /path/to/BlueMagpie-TTS-v2 --lines lines.json --output clips`.
The manifest is an array of objects with `role` (`agent` or `clerk`) and `text`.
The renderer uses a deterministic voice description and seed per role. The
agent uses a Taiwan Mandarin female voice and the clerk uses a Taiwan Mandarin
male voice. Existing clips are reused across batches.

After generating and checking the clips, make the directory readable to the
audio service and set `BOOKING_DEMO_BLUE_MAGPIE_CLIPS` to its absolute path to
activate BlueMagpie playback. This mode returns 424 for an uncached line. Cover
the intended dates, outcomes and dialogue before enabling cache-only playback
on the public demo. Free-form notes and new dialogue need fresh synthesis.

To obtain the exact lines from the current one-click demo, run
`python web/scripts/export_booking_demo_lines.py --output lines.json` in a
Playwright environment with Chromium installed. Use `--date YYYY-MM-DD` to
export a particular Taipei demo date. Dates embedded in the dialogue change
when the demo date changes. The exporter records the dialogue with playback
muted and uses the preview's existing simulated call flow.
