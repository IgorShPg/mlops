FROM python:3.12.9-slim
WORKDIR /app
RUN pip install --no-cache-dir psycopg==3.2.6 psycopg-binary==3.2.6 typing-extensions==4.12.2
COPY *.py config.json ./
COPY data data
COPY tools tools
