"""Lambda entry point for the FastAPI web app.

Mangum adapts the ASGI app to the Lambda event/response shape. Wired to a
Lambda Function URL (payload format v2) in template.yaml.
"""
from mangum import Mangum

from ..main import app

handler = Mangum(app)
