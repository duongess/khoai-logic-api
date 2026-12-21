FROM python:3.12-slim

# Install only the service package and runtime dependencies.
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

EXPOSE 8000
CMD ["sh", "-c", "uvicorn khoai_logic_api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
