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

## Free deployment with Vercel

Vercel can run this FastAPI app as a Python Function, so the frontend and API can share one origin.

1. Import this repository into Vercel and select the `codex/fix-frontend-backend-connection` branch until these changes are merged.
2. Select the free Hobby plan.
3. Add `GEMINI_API_KEY` as an environment variable in Vercel. Keep the key in Vercel settings; never commit it to GitHub.
4. Optionally add `JOOBLE_KEY` for live job search. Without it, the app uses fallback job data.
5. Deploy and open the Vercel URL.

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
