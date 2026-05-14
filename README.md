# oci-langgraph-hosted-agent

A minimal LangGraph agent packaged as a FastAPI HTTP service for OCI Generative AI hosted applications. The project shows the deployable shape of an agentic Python application: health checks, readiness checks, an invocation endpoint, OCI IAM-based authentication, and a container image that listens on port `8080`.

The application provides three endpoints:

- `GET /health` for liveness
- `GET /ready` for runtime configuration readiness
- `POST /invoke` to run the LangGraph workflow

The container listens on `0.0.0.0:8080`.

## Files

- `src/sample_langgraph_fastapi_agent.py`: single-file FastAPI and LangGraph application
- `requirements.txt`: Python dependencies
- `Dockerfile`: container image definition for the hosted application

## Local offline run

Use `stub` mode to test the API shape without calling OCI.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

OCI_GENAI_AUTH_MODE=stub \
uvicorn src.sample_langgraph_fastapi_agent:app --host 0.0.0.0 --port 8080
```

In another terminal:

```bash
curl -s http://localhost:8080/health | jq .
curl -s http://localhost:8080/ready | jq .
curl -s -X POST http://localhost:8080/invoke \
  -H "Content-Type: application/json" \
  -d '{"customer_id":"demo-customer","ticket":"Our production service is down and users cannot log in."}' | jq .
```

## Local IAM run

Use `session` mode to sign OCI requests through an OCI CLI profile.

```bash
export OCI_GENAI_AUTH_MODE=session
export OCI_GENAI_REGION="<region>"
export OCI_GENAI_PROJECT_OCID="<project_ocid>"
export OCI_GENAI_MODEL="<supported_model_id>"
export OCI_CLI_PROFILE="DEFAULT"

uvicorn src.sample_langgraph_fastapi_agent:app --host 0.0.0.0 --port 8080
```

## Hosted runtime

For OCI Generative AI hosted applications, configure these environment variables on the hosted application:

```text
OCI_GENAI_AUTH_MODE=resource_principal
OCI_GENAI_REGION=<region>
OCI_GENAI_PROJECT_OCID=<project_ocid>
OCI_GENAI_MODEL=<supported_model_id>
```

The hosted application and deployment must match an OCI IAM dynamic group with policies that allow the runtime identity to pull the container image and call the required OCI services.

## Build the image

```bash
docker build -t oci-langgraph-hosted-agent:latest .
```

Tag and push the image to OCIR with the target tenancy namespace, region key, repository name, and tag:

```bash
docker tag oci-langgraph-hosted-agent:latest <region-key>.ocir.io/<namespace>/<repo-name>:<tag>
docker push <region-key>.ocir.io/<namespace>/<repo-name>:<tag>
```
