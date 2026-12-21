FROM python:3.12-slim

# Install ffmpeg + nodejs (for yt-dlp YouTube player extraction on Linux cloud)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    nodejs \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY services ./services
COPY static ./static

# Create writable data & downloads directories (compatible with Hugging Face Spaces UID 1000 & Render)
RUN mkdir -p /app/data /app/downloads && chmod -R 777 /app/data /app/downloads

ENV PYTHONUNBUFFERED=1
ENV PORT=7860

EXPOSE 7860

CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-7860}"]
