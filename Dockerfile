FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000 \
    HOME=/home/appuser

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 appuser
WORKDIR /app

COPY scraper/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

RUN python -c "import os, shutil, rapidocr; m=os.path.join(os.path.dirname(rapidocr.__file__), 'models'); os.makedirs(m, exist_ok=True); shutil.chown(m, user='appuser', group='appuser')" && \
    (python -c "import os, shutil, rapidocr; from rapidocr import RapidOCR; RapidOCR(params={'Global.log_level': 'warning', 'Global.use_cls': False}); m=os.path.join(os.path.dirname(rapidocr.__file__), 'models'); [shutil.chown(os.path.join(r, n), user='appuser', group='appuser') for r, ds, fs in os.walk(m) for n in ds + fs]" || true)

COPY scraper ./scraper

RUN chown -R appuser:appuser /app
USER appuser

EXPOSE 10000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; p=os.environ.get('PORT', '10000'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health', timeout=4)" || exit 1

CMD ["sh", "-c", "exec uvicorn scraper.server:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers"]
