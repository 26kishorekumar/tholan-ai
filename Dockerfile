FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV THOLAN_HOST=0.0.0.0 THOLAN_PORT=5000 THOLAN_DATA_DIR=/data
VOLUME /data
EXPOSE 5000
CMD ["python", "run.py"]
