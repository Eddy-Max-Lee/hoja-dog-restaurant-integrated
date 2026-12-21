FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m app && mkdir /data && chown app:app /data
COPY foodcall.py foodcall_oauth.py .
USER app
EXPOSE 8790
CMD ["uvicorn", "foodcall:app", "--host", "0.0.0.0", "--port", "8790", "--workers", "1", "--no-access-log"]
