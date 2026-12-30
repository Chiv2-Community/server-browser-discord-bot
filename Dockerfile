FROM python:3.10-slim-bookworm

ARG ENV

ENV ENV=${ENV} \
  PYTHONFAULTHANDLER=1 \
  PYTHONUNBUFFERED=1 \
  PYTHONHASHSEED=random \
  PIP_NO_CACHE_DIR=off \
  PIP_DISABLE_PIP_VERSION_CHECK=on \
  PIP_DEFAULT_TIMEOUT=100 \
  POETRY_VIRTUALENVS_IN_PROJECT=true

RUN pip install poetry==2.2.1

WORKDIR /code
COPY poetry.lock pyproject.toml /code/

RUN poetry install --only main --no-root --no-interaction --no-ansi

COPY src /code/src

ENTRYPOINT ["/code/.venv/bin/python", "src/server_browser_discord_bot/main.py"]
