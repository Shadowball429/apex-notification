FROM python:3.12-slim

WORKDIR /srv
RUN pip install --no-cache-dir fastapi==0.115.6 "uvicorn[standard]==0.34.0" pydantic==2.10.4

# The specific mock app is copied in by build context / bind mount.
COPY . /srv

# SERVICE is set per compose service (steam / discord).
ENV SERVICE=steam
CMD ["sh", "-c", "uvicorn ${SERVICE}.app:app --host 0.0.0.0 --port 8000"]
