# PsyCortex — Frontend

A decoupled SPA (React + TypeScript + Vite) for the PsyCortex backend (`psycortex/interface/api/*`).
Replaces/complements the server-rendered Jinja2 dashboard with an interactive UI: live pipeline
timelines, an interactive knowledge-graph view (instead of static Mermaid), and a proper cost/
metrics dashboard for the AI-cost-orchestration work (ADR-0017–0021).

This app talks to the backend **only** through its JSON API (`/api/*`) — it never renders or
scrapes the HTML dashboard. The HTML dashboard (`psycortex/interface/web/`) keeps working
unmodified; nothing here removes it.

## Stack

- **React 19 + TypeScript + Vite** — no meta-framework; this is a pure SPA talking to an
  already-existing API, not a server-rendering concern.
- **React Router v6** (`createBrowserRouter`) — `/p/:slug/...` routes, one segment per feature area.
- **TanStack Query** — all server state. Every backend route has exactly one hook in
  `src/lib/api/queries.ts`; pages never call `fetch`/`api.get` directly.
- **Tailwind CSS v4** (`@tailwindcss/vite`) — utility classes + a small set of CSS custom
  properties (`src/index.css`) for the light/dark palette, so components never hardcode a color.
- **recharts** (cost/metrics charts) and **react-force-graph-2d** (knowledge graph) — both
  route-level code-split (`React.lazy` in `src/routes/routes.tsx`) since they're the two heaviest
  dependencies and most sessions won't open both pages.
- **lucide-react** for icons.

## Running it

```bash
# Terminal 1 — backend (from the repo root)
.venv/Scripts/python.exe -m uvicorn psycortex.main:app --reload

# Terminal 2 — frontend
cd frontend
npm install   # first time only
npm run dev
```

Open `http://localhost:5173`. The Vite dev server proxies `/api/*` and `/projects/*` (document
download links only — see below) to `http://127.0.0.1:8000`, so the app never needs CORS and
never hardcodes a backend origin — see `vite.config.ts`.

**Production build**: `npm run build` emits static files to `frontend/dist/`. These are meant to
be served by the same FastAPI process (mount `dist/` via `StaticFiles`, or a reverse proxy in
front of both) — `/api` is then already same-origin, no proxy needed. Wiring that mount is not
done yet (see "Known gaps" below) — this app has only been run against the Vite dev server so far.

## Directory structure

```
frontend/src/
├── lib/
│   ├── api/
│   │   ├── types.ts       # mirrors psycortex/domain/entities.py + enums.py + ports.py byte-for-byte
│   │   ├── client.ts      # fetch wrapper: base path, Basic Auth header, typed ApiError
│   │   └── queries.ts     # one react-query hook per backend route — the only file that knows URLs
│   ├── auth/               # Basic Auth session (psycortex/interface/auth.py's shared credential)
│   ├── project/            # active-project state, synced with the :slug URL segment
│   ├── theme/              # light/dark toggle (data-theme attribute + localStorage)
│   └── utils.ts             # cn(), currency/duration/date formatters
├── components/
│   ├── ui/                  # design-system primitives: Button, Card, Badge, DataTable, Dialog, ...
│   ├── layout/               # AppShell, Sidebar, Topbar, ProjectLayout (URL ⇄ active-project sync)
│   └── domain/                # PsyCortex-specific visual pieces: StageTimeline, KnowledgeGraphView
├── pages/                     # one file per route, no nested component trees beyond what's above
└── routes/routes.tsx           # the whole route tree in one place
```

## Page → backend endpoint map

| Page | Backend route |
|---|---|
| Demandas (list) | `GET /api/demands?project_slug=` |
| Nova demanda | `POST /api/demands` |
| Detalhe da demanda | `GET /api/projects/{slug}/demands/{id}/trace` |
| Auditorias (list) | `GET`/`POST /api/projects/{slug}/audits` |
| Detalhe da auditoria | `GET /api/projects/{slug}/audits/{run_id}` (includes `cost_summary`) |
| Especialistas | `GET /api/projects/{slug}/specialists` |
| Trilha de decisão | `GET /api/projects/{slug}/decisions` |
| Grafo de conhecimento | `GET /api/projects/{slug}/knowledge-graph` |
| Aprendizado | `GET /api/projects/{slug}/learning` |
| Inteligência evolutiva | `GET /api/projects/{slug}/evolution`, `POST .../analyze`, `POST .../{id}/review` |
| Custo & métricas | `GET /api/projects/{slug}/metrics` |
| Modo Mentor (quiz) | `GET`/`POST /api/projects/{slug}/demands/{id}/mentor-review` |
| Modo Mentor (pendentes) | `GET /api/projects/{slug}/mentor-reviews` |
| Seletor de projeto | `GET /api/projects` |

All of these routes except the demands/audits/specialists ones **did not exist as JSON before this
frontend was scaffolded** — they were HTML-only (`psycortex/interface/web/routes_dashboard.py`).
Adding them was a prerequisite for this app to have anything real to render; see the git history
around this commit for the new `psycortex/interface/api/routes_{metrics,decisions,knowledge,
evolution,mentor_review}.py` files and `ProjectRepository.list_all`. The document-download link
(`GET /projects/{slug}/documents/{id}/download?format=`) is the one non-JSON exception — it's a
plain file link, proxied by Vite but otherwise untouched.

## Auth

`psycortex/interface/auth.py`'s `BasicAuthMiddleware` gates the whole backend with one shared
username/password, off by default (empty `AUTH_PASSWORD`). A SPA can't rely on the browser's
native Basic Auth prompt (no per-request control, persists awkwardly), so `AuthProvider`
(`src/lib/auth/`) shows its own login form, stores the `Authorization: Basic ...` header in
`sessionStorage` (cleared when the tab closes), and attaches it to every API call. With
`AUTH_PASSWORD` unset (the local-dev default), the login screen never appears.

## Known gaps / next steps

- **No production static-file mount yet.** `psycortex/main.py` doesn't serve `frontend/dist/` —
  only tested against the Vite dev server. Wiring a `StaticFiles` mount (or a reverse-proxy config)
  is the next real step before this replaces the dashboard for anyone but a local developer.
- **Polling, not push.** Live pipeline/audit progress uses `refetchInterval` (3s) while a demand/run
  is `pending`/`running` — matches the backend's own per-stage-commit design (ADR-0001), but a
  websocket/SSE endpoint would remove the poll delay. Not built on the backend, so not consumed here.
- **No test coverage on the frontend itself** (no Vitest/Playwright yet) — the backend routes this
  app depends on do have integration tests (`tests/integration/test_api_dashboard_data.py`).
- **Bundle size**: `react-force-graph-2d` and `recharts` are lazy-loaded per-route; the main
  chunk is ~420KB gzipped ~130KB as of this scaffold. Fine for local/internal use; revisit if this
  ships to a low-bandwidth audience.
- Real click-through in an actual browser has **not** been done as part of this scaffold (no
  browser automation was available in the environment it was built in) — `npm run build`
  (type-checks + bundles cleanly) and the dev-server ⇄ backend proxy were verified, but visually
  exercising every page is still worth doing before treating this as done.
