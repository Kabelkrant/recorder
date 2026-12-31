FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/Kabelkrant/recorder" \
      org.opencontainers.image.title="Recorder" \
      org.opencontainers.image.description="Synchronisatie en videobibliotheek voor de Humax iHDR-5200C"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LIBVA_DRIVER_NAME=iHD
RUN set -eu; \
    intel=""; \
    if [ "$(dpkg --print-architecture)" = amd64 ]; then \
      sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources; \
      intel="libmfx1 intel-media-va-driver-non-free"; \
    fi; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata ffmpeg $intel; \
    rm -rf /var/lib/apt/lists/*; \
    if [ -n "$intel" ]; then \
      for codec in h264_qsv h264_vaapi mjpeg_vaapi; do ffmpeg -hide_banner -encoders | grep "$codec"; done; \
      for filter in vpp_qsv deinterlace_vaapi scale_vaapi; do ffmpeg -hide_banner -filters | grep "$filter"; done; \
    fi; \
    ffmpeg -hide_banner -encoders | grep libx264
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY humax.py hmt.py library.py media.py transcode.py preview.py exports.py incoming.py growing.py monitor.py remnants.py server.py worker.py start.py preferences.py sidecar.py legacy.py ./
COPY static ./static
CMD ["python", "start.py"]
