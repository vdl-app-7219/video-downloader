# محمّل الفيديوهات — نسخة السيرفر (yt-dlp + ffmpeg)
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    NO_BROWSER=1 \
    PORT=7860 \
    HOST=0.0.0.0 \
    MAX_CONCURRENT=2

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# curl_cffi <0.12 is what yt-dlp uses to impersonate a browser (TikTok/Instagram need it)
RUN pip install --no-cache-dir -U yt-dlp "curl_cffi<0.12"

# deno: yt-dlp uses it to solve YouTube's JS challenges
RUN curl -fsSL -o /tmp/deno.zip https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip \
 && python -c "import zipfile;zipfile.ZipFile('/tmp/deno.zip').extractall('/usr/local/bin')" \
 && chmod +x /usr/local/bin/deno && rm /tmp/deno.zip

WORKDIR /app
COPY server.py ./
COPY static ./static

EXPOSE 7860
CMD ["python", "server.py"]
