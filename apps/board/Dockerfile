FROM python:3.9-slim

ARG DJANGO=3.2.4

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      default-libmysqlclient-dev gcc pkg-config curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "Django==${DJANGO}"

COPY . .

RUN mkdir -p posts/static/vendor \
 && curl -fsSL -o posts/static/vendor/bootstrap.min.css \
      https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css

RUN python manage.py collectstatic --noinput

RUN chmod +x entrypoint.sh

EXPOSE 8000
CMD ["./entrypoint.sh"]
