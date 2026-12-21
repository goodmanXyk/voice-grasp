"""SenseVoice ASR service for the Agent frontend."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

import torch
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess

ROOT = Path("/opt/offline-ai")
MODEL_PATH = ROOT / "models" / "SenseVoiceSmall"
VAD_PATH = ROOT / "models" / "FSMN-VAD"
MAX_AUDIO_BYTES = 20 * 1024 * 1024

app = FastAPI(title="Offline SenseVoice ASR")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
_model = None
_lock = threading.Lock()


def get_model():
    global _model
    with _lock:
        if _model is None:
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
            _model = AutoModel(
                model=str(MODEL_PATH),
                vad_model=str(VAD_PATH),
                vad_kwargs={"max_single_segment_time": 30000},
                device=device,
                disable_update=True,
            )
        return _model


@app.get("/health")
def health():
    return {"status": "ok", "service": "asr", "model_loaded": _model is not None}


@app.post("/api/asr/transcribe")
async def transcribe(file: UploadFile = File(...)):
    audio = await file.read(MAX_AUDIO_BYTES + 1)
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="音频为空或超过 20MB")
    suffix = Path(file.filename or "audio.wav").suffix or ".wav"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as stream:
            stream.write(audio)
            temporary = Path(stream.name)
        model = get_model()
        with _lock:
            result = model.generate(
                input=str(temporary), language="auto", use_itn=True, batch_size_s=60
            )
        text = rich_transcription_postprocess(result[0]["text"]) if result else ""
        return {"success": True, "text": text.strip()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ASR 识别失败: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8300)
