# Local / legacy image for running the FastAPI web app under uvicorn.
# NOT used for the Lambda deploy (SAM packages the code directly from CodeUri).
# For local dev, point DYNAMODB_ENDPOINT_URL at a DynamoDB Local container.
FROM python:3.12-slim

WORKDIR /srv

# requirements-dev.txt includes uvicorn (the runtime requirements.txt does not,
# since the Lambda runtime serves the app without it).
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
