FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY projects/researchpilot /app/projects/researchpilot
RUN pip install --no-cache-dir fastapi 'uvicorn[standard]'
RUN useradd --create-home --uid 10001 appuser && mkdir -p /data/runs && chown -R appuser:appuser /data
USER appuser
ENV RESEARCHPILOT_RUNS_DIR=/data/runs
EXPOSE 8000
CMD ["uvicorn", "projects.researchpilot.service:app", "--host", "0.0.0.0", "--port", "8000"]
