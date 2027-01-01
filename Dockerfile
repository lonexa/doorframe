FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src src
RUN pip install --no-cache-dir . && useradd --uid 1000 doorframe
USER doorframe
ENV DOORFRAME_CONFIG=/config/doorframe.toml DOORFRAME_LISTEN=0.0.0.0 PYTHONUNBUFFERED=1
EXPOSE 8099
HEALTHCHECK --interval=60s --timeout=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8099/healthz', timeout=4)"]
CMD ["doorframe"]
