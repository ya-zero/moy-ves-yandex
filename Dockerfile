FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN groupadd --system weight \
    && useradd --system --gid weight weight \
    && install -d -m 0700 -o weight -g weight /app/instance

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt 'gunicorn>=23,<25' tzdata

COPY app.py db.py report.py yandex_login.py ./
COPY templates/ templates/
COPY static/ static/

USER weight
EXPOSE 5000
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--access-logfile", "-", "--access-logformat", "%(h)s %(m)s %(U)s %(s)s", "app:create_app()"]
