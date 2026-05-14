FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src

ENV OCI_GENAI_AUTH_MODE=resource_principal
EXPOSE 8080

CMD ["uvicorn", "src.sample_langgraph_fastapi_agent:app", "--host", "0.0.0.0", "--port", "8080"]
