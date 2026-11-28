# Basis: Python Slim
FROM python:3.12-slim

# System-Tools installieren
# openssl = für Zertifikats-Generierung
RUN apt-get update && apt-get install -y \
    openssl \
    && rm -rf /var/lib/apt/lists/*

# Python Libs
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Arbeitsverzeichnis
WORKDIR /app

# Dateien kopieren
COPY main.py /app/main.py
COPY entrypoint.sh /app/entrypoint.sh

# Skript ausführbar machen
RUN chmod +x /app/entrypoint.sh

# Starten
ENTRYPOINT ["/app/entrypoint.sh"]
