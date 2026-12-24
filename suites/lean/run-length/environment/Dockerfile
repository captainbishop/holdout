FROM python:3.13-slim AS lean
RUN pip install --no-cache-dir zstandard==0.26.0
COPY install.py lean.lock /build/
RUN python3 /build/install.py /build/lean.lock /opt/lean

FROM python:3.13-slim
COPY --from=lean /opt/lean /opt/lean
ENV PATH="/opt/lean/bin:${PATH}"
WORKDIR /app
