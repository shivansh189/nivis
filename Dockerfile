FROM python:3.12-slim

LABEL org.opencontainers.image.title="NIVIS" \
      org.opencontainers.image.description="Offline Mobile Visibility-Bounded Safe Speed (OHI) & CoERS Sanjaya Rural Night-Audit Platform" \
      org.opencontainers.image.source="https://github.com/shivansh189/nivis" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    NIVIS_LOG_FORMAT=json

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py pyproject.toml LICENSE README.md ATTRIBUTION.md ./
COPY engine/ ./engine/
COPY static/ ./static/
COPY hardware/ ./hardware/
COPY sample_data/ ./sample_data/
COPY results/ ./results/
COPY scripts/ ./scripts/

RUN useradd --create-home --shell /usr/sbin/nologin nivis && chown -R nivis:nivis /app
USER nivis

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).read()" || exit 1

CMD ["python", "app.py"]
