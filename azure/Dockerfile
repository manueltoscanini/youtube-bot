# Build ONLY the directory produced by azure/prepare_context.py.
FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fontconfig fonts-liberation2 fonts-dejavu-core libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 pilot && mkdir /work && chown pilot /work
COPY autopilot_renderer.py ./auto_director_pro.py
COPY autopilot_daily.py .
COPY autopilot ./autopilot
COPY viral_intel ./viral_intel
COPY hook-formulas-1.0.0 ./hook-formulas-1.0.0
COPY channels ./channels
RUN chown -R pilot /app/viral_intel
ENV AUTOPILOT_WORK_DIR=/work AUTOPILOT_ENABLED=false
USER pilot
CMD ["python", "-u", "autopilot_daily.py", "run"]
