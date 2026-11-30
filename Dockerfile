FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY backend/app ./backend/app
COPY backend/migrations ./backend/migrations
COPY demo-app/main.py ./demo-app/main.py

RUN useradd --system --no-create-home pulseguard
USER pulseguard

CMD ["python", "-m", "uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
