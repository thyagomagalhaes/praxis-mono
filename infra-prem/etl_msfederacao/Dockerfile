FROM qgis/qgis:stable
ENV QT_QPA_PLATFORM=offscreen PYTHONUNBUFFERED=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends gdal-bin python3-pip python3-requests \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt
COPY . .
ENTRYPOINT ["python3", "/app/etl_paises.py"]
