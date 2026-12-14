FROM python:3.14

WORKDIR /app

COPY ./bot/requirements.txt /app/
ARG INSTALL_NODE=false
RUN if [ "$INSTALL_NODE" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends nodejs npm \
        && rm -rf /var/lib/apt/lists/*; \
    fi

RUN --mount=type=secret,id=pip_ca if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; pip install --no-cache-dir -r requirements.txt

COPY ./bot /app
CMD ["python3", "./main.py"]
