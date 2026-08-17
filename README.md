# LinkPlease Assignment

FastAPI backend for matching comment keywords to PseudoGram DMs.

## Run locally

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `.env` from `.env.example` and set the PseudoGram API key.

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## API

- `POST /rules`
- `POST /webhook`
- `GET /stats`
- `GET /`

Webhook requests must include `X-PseudoGram-Signature: sha256=<hex>`. The signature is HMAC-SHA256 of the raw request body using `PSEUDOGRAM_API_KEY`.

## Tests

```powershell
pytest -q
```

## Deployment

The `Procfile` starts Uvicorn using the platform-provided `PORT`. Set `PSEUDOGRAM_API_KEY` and `PSEUDOGRAM_BASE_URL` as deployment environment variables. The deployed HTTPS base URL must be used for the simulator webhook URL.
