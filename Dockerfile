FROM mcr.microsoft.com/playwright/python:v1.64.1-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo \
    PORT=3003 \
    HEADLESS=true \
    DADOSMIL_PATH=dados/dadosmil.json \
    AUTORIDADES_PATH=dados/autoridades.json \
    ETIQUETAS_PATH=dados/etiquetas.json \
    KB_DOCS_DIR=documentos

# OCR opcional (anexos de imagem no SEI)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pytesseract pillow

COPY app/ ./app/
COPY kb/ ./kb/
COPY scripts/start.sh ./scripts/start.sh
COPY dados/etiquetas.json ./dados/etiquetas.json
COPY dados/dadosmil.example.json ./dados/dadosmil.example.json
COPY dados/autoridades.example.json ./dados/autoridades.example.json

RUN mkdir -p documentos \
 && cp dados/dadosmil.example.json dados/dadosmil.json \
 && cp dados/autoridades.example.json dados/autoridades.json \
 && chmod +x scripts/start.sh \
 && chown -R pwuser:pwuser /app

USER pwuser
EXPOSE 3003

# Railway injeta PORT; o script expande a variável
CMD ["/bin/sh", "./scripts/start.sh"]
