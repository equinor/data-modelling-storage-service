FROM --platform=linux/amd64 python:3.14-slim AS base
WORKDIR /code
ENTRYPOINT ["/code/src/init.sh"]
CMD ["api"]
EXPOSE 5000

ENV PATH="/code/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/code/src

# gettext-base provides the envsubst command used in init.sh
RUN apt-get update -y && apt-get upgrade -y && \
    apt-get install -y --no-install-recommends gettext-base && \
    rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 dmss && chown 1000:1000 /code

# Poetry and the compiler are only needed to install dependencies. They stay in this stage so that
# their vulnerabilities (gcc pulls in the Linux kernel headers) are not shipped in the prod image.
FROM base AS builder
RUN apt-get update -y && \
    apt-get install -y --no-install-recommends gcc python3-dev && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --upgrade pip && \
    pip install poetry

COPY --chown=1000:1000 pyproject.toml poetry.lock ./
USER 1000
RUN poetry config virtualenvs.in-project true && \
    poetry install --no-root --without dev

FROM builder AS development
RUN poetry install --no-root
COPY /src/.behaverc ./src/.behaverc
COPY src ./src

FROM base AS prod
COPY --from=builder --chown=1000:1000 /code/.venv /code/.venv
USER 1000
COPY src ./src
