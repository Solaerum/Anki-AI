# Alternative to Termux: run on any always-on host (Fly.io, Render, a home server...).
# Needs a volume at /data so the collection copy and login survive restarts.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
ENV DATA_DIR=/data PORT=8765
EXPOSE 8765
CMD ["python", "server.py"]
