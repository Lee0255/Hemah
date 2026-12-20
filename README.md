# Hemah

Hemah is a Saudi career platform with a single-page frontend and a FastAPI backend. The backend serves the frontend and provides the job search, CV analysis, AI chat, salary, promotion, roadmap, and mock interview APIs.

## Project files

- `hemah.html` — browser frontend
- `main.py` — FastAPI application and API routes
- `requirements.txt` — Python dependencies
- `Procfile`, `railway.toml` — Railway process configuration

## Run locally

Use Python 3.10 or later.

1. Create and activate a virtual environment.
2. Install dependencies:

   ```sh
   pip install -r requirements.txt
   ```

3. Optionally create a `.env` file in the project root:

   ```dotenv
   GEMINI_API_KEY=your_gemini_api_key
   JOOBLE_KEY=your_jooble_api_key
   ALLOWED_ORIGINS=http://localhost:8000
   ```

   The AI model defaults to `gemini-3.8-flash`; override `GEMINI_MODEL` only with a model currently supported by Google. The AI and live job search features need their respective API keys. Without them, the app can still start, but those integrations will report as unavailable or use fallback data.

4. Start the server:

   ```sh
   uvicorn main:app --reload --host 127.0.0.1 --port 8000
   ```

5. Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The root route redirects to `/app`; the frontend uses the same origin for API requests.

## Free deployment with Render

This repository includes `render.yaml` for a single Render web service. It serves both the frontend and API from one origin.

1. Open Render's Blueprint deployment page and connect this repository.
2. Select the `codex/fix-frontend-backend-connection` branch until these changes are merged.
3. Enter your Gemini API key when Render requests the `GEMINI_API_KEY` value. Keep it in Render's environment settings; do not commit it to GitHub.
4. You can leave `JOOBLE_KEY` blank if you do not have one. Job search uses fallback data without it.
5. Deploy the Blueprint. After the service is live, open its Render URL.

Render's free web service sleeps after 15 minutes without traffic and may take about a minute to wake. AI features also require a valid Gemini API key.

## API

- `GET /api/health` — service and integration status
- `POST /api/jobs/search`
- `POST /api/ai/jobs`
- `POST /api/cv/analyze`
- `POST /api/cv/rewrite`
- `POST /api/ai/chat`
- `GET /api/salaries`
- `GET /api/promotions`
- `POST /api/roadmap`
- `POST /api/interview/start`
- `POST /api/interview/answer`
- `POST /api/interview/result`

Interactive API documentation is available at `/docs` while the server is running.
