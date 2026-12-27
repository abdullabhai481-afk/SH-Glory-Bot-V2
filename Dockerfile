FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1 \
    SH_API_HOST=0.0.0.0 \
    SH_API_PORT=8080

EXPOSE 8080

CMD ["python", "api_server.py"]
