FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt ./
COPY wheels/ /wheels/
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt
COPY app/ ./app/
RUN useradd --create-home appuser && mkdir -p /data && chown appuser:appuser /data
USER appuser
EXPOSE 8080
CMD ["python", "-m", "app.main"]
