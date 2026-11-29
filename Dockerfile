# Disposable worker box. Build once, run as many as you like.
#   docker build -t tuckerfile .
#   docker run --rm -it -e ANTHROPIC_API_KEY -v $PWD/data:/app/data tuckerfile agent
FROM golang:1.23 AS gotools
RUN go install github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest \
 && go install github.com/owasp-amass/amass/v4/...@master || true

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      libimage-exiftool-perl ffmpeg git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=gotools /go/bin/ /usr/local/bin/
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m spacy download en_core_web_sm
COPY . .
ENTRYPOINT ["python", "harness.py"]
CMD ["tools"]
