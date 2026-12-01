# Recipe for the container image of the Chordazón site, used by Google Cloud Run.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# ffmpeg reads mp3 files; libsndfile1 reads wav/flac files
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only PyTorch (much lighter than the GPU build)
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Warm-up during the build: the librosa/numba compilations get saved inside the image
# (a failure here does not stop the build)
RUN python -c "import engine; engine.warm_up()" || true

# Cloud Run gives the port to listen on in the PORT variable
CMD exec python -m uvicorn server:app --host 0.0.0.0 --port ${PORT:-8080}
