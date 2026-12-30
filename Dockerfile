FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/Kabelkrant/recorder" \
      org.opencontainers.image.title="Recorder" \
      org.opencontainers.image.description="Synchronisatie en videobibliotheek voor de Humax iHDR-5200C"
ENV TZ=Europe/Amsterdam PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LIBVA_DRIVER_NAME=iHD
RUN sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
         tzdata ffmpeg libmfx1 intel-media-va-driver-non-free \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -hide_banner -encoders | grep h264_qsv \
    && ffmpeg -hide_banner -encoders | grep libx264
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY humax.py library.py media.py server.py worker.py start.py ./
COPY static ./static
CMD ["python", "start.py"]
