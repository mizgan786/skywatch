FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY skywatch ./skywatch
COPY static ./static
# One worker on purpose: sessions live in memory.
CMD ["sh", "-c", "uvicorn skywatch.server:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
