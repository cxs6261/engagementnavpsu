FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY . .

RUN pip install --no-cache-dir chromadb==1.5.9 -r requirements-dev.txt
RUN python vector_search.py index chunks.json

EXPOSE 8008

ENTRYPOINT ["python", "serve.py", "--host", "0.0.0.0"]
