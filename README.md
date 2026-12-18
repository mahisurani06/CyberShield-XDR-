
# CyberShield-XDR

**A full-stack Extended Detection and Response (XDR) platform that simulates a modern Security Operations Center (SOC).**

CyberShield-XDR brings security monitoring, threat intelligence, detection engineering, incident management, and response workflows together in one web application. It is designed as a learning and demonstration platform for exploring how modern SOC workflows can be organized.

> **Project status:** The backend test suite completed with **109 passing tests**, and the frontend production build completed successfully in the development environment. These checks do not, by themselves, represent a production security certification or end-to-end validation of every integration.

## Overview

CyberShield-XDR combines capabilities commonly found across SIEM and XDR workflows:

- Security event and alert monitoring.
- Rule-based detection with Sigma-oriented detection logic.
- Threat intelligence and Indicator of Compromise (IOC) workflows.
- MITRE ATT&CK-oriented context for detections.
- Incident tracking and resolution workflows.
- Response actions and playbook-oriented automation.
- Role-based access control (RBAC).
- Dashboard and analytics views.
- Real-time updates through WebSockets.
- A mock response provider for safe development and testing.
- An optional Microsoft Defender for Endpoint (MDE) response-provider integration.

## Technology stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite |
| UI and charts | Recharts, React Toastify |
| Backend API | Python, FastAPI, Uvicorn |
| Data and validation | SQLAlchemy, Pydantic |
| Authentication and security libraries | python-jose, bcrypt, passlib, cryptography |
| Database connectivity | psycopg2-binary (PostgreSQL driver) |
| Configuration | python-dotenv |
| Testing | pytest |

The frontend dependencies and backend Python dependencies are listed in `frontend/package.json` and `backend/requirements.txt`.

## Repository structure

```text
CyberShield-XDR/
├── architecture/       # Architecture-related material
├── assets/             # Project assets
├── backend/
│   ├── app/
│   │   ├── auth/       # Authentication helpers
│   │   ├── core/       # Application configuration
│   │   ├── database/   # Database setup and access
│   │   ├── models/     # Data models
│   │   ├── routes/     # API routes
│   │   ├── schemas/    # Request/response schemas
│   │   ├── services/   # Detection, intelligence and response services
│   │   └── utils/      # Shared utilities
│   ├── tests/          # Backend tests
│   ├── .env.example    # Safe configuration template
│   └── requirements.txt
├── database/           # Database-related resources
├── docker/             # Container-related resources
├── docs/               # Project documentation
├── frontend/
│   ├── src/            # React application source
│   ├── package.json
│   └── ...
├── scripts/            # Utility scripts
└── README.md
```

## Prerequisites

Install the following before running the application:

- Python 3.10 or later (use a version supported by the pinned dependencies).
- Node.js and npm (use an active LTS release compatible with Vite 8).
- Git.
- A database configured for the backend. Check the backend database configuration and your local environment before starting the API.

## Getting started

### 1. Clone the repository

```bash
git clone https://github.com/mahisurani06/CyberShield-XDR-.git
cd CyberShield-XDR-
```

### 2. Configure the backend

Open a terminal in the repository root, then:

```bash
cd backend
```

Create and activate a virtual environment.

**Windows PowerShell**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the backend dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Create your local environment file from the example.

**Windows PowerShell**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux**
```bash
cp .env.example .env
```

Review `.env` and update values required by your local setup. In particular:

- Replace the development-only `JWT_SECRET_KEY` with a strong, private secret.
- Configure the database using the settings expected by `backend/app/core/config.py` and `backend/app/database/database.py`.
- Keep provider credentials and other secrets out of source control.

The checked-in `.env.example` intentionally uses placeholder values and has MDE integration disabled.

### 3. Start the backend API

From the `backend` directory, with the virtual environment activated:

```bash
uvicorn app.main:app --reload
```

The API should be available at:

- API base: `http://127.0.0.1:8000`
- Interactive Swagger documentation: `http://127.0.0.1:8000/docs`
- ReDoc documentation: `http://127.0.0.1:8000/redoc`

If your local configuration uses a different host or port, use the address shown by Uvicorn.

### 4. Configure and start the frontend

Open a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open the local URL printed by Vite (commonly `http://localhost:5173`).

If the frontend API base URL needs configuration in your checkout, follow the variable name and default defined in the frontend source/configuration. Do not put secrets in frontend environment variables: values exposed to a browser bundle are public.

### 5. Create a production frontend build

From the `frontend` directory:

```bash
npm run build
```

To preview the generated production build locally:

```bash
npm run preview
```

## Response execution and Microsoft Defender integration

Response execution is safety-sensitive. The repository's example configuration is intentionally conservative:

```dotenv
RESPONSE_EXECUTION_DRY_RUN_DEFAULT=true
RESPONSE_ENABLED_PROVIDERS=mock
MDE_PROVIDER_ENABLED=false
RESPONSE_WORKER_ENABLED=false
```

This means the example setup defaults to dry-run behavior, enables the mock provider, keeps the MDE provider disabled, and leaves the response worker disabled.

- Use the mock provider for local development and demonstrations.
- Do not enable live response actions unless you have the required authorization, credentials, tenant configuration, and a tested change-control process.
- Never commit real tokens, passwords, private keys, or `.env` files.
- Review the provider implementation and applicable Microsoft documentation before configuring a real MDE environment.

This project should be treated as a development/demo platform unless it has been independently reviewed, hardened, and validated for your intended operational environment.

## Running tests

From the repository root, activate the backend virtual environment and run:

```bash
cd backend
python -m pytest tests -v
```

**Latest reported local result:** 109 tests passed.

## API documentation

When the backend is running, use the automatically generated FastAPI documentation:

- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`

These pages expose the routes registered by the running backend. Refer to the API schemas and route modules for the current request and response formats.

## Security notes

- Keep `.env` files and all credentials private.
- Use a unique, strong JWT signing secret outside local development.
- Keep dry-run mode enabled while developing and testing response workflows.
- Keep live MDE actions disabled unless explicitly configured and authorized.
- Restrict allowed WebSocket origins to trusted frontend origins.
- Use least-privilege database and service accounts.
- Review logs and audit records before deploying to a shared environment.

## Current verification

The following checks were completed in the development workspace:

| Check | Result |
|---|---|
| Backend automated tests | 109 passed |
| Frontend TypeScript/Vite production build | Successful |
| Frontend bundle | Build completed; Vite/Rolldown reported a chunk larger than 500 kB |
| Live MDE provider | Disabled in the example configuration |

The large frontend bundle is a performance optimization opportunity; it did not cause the production build to fail.

## Roadmap

Potential areas for continued development:

- Split large frontend bundles and lazy-load feature areas.
- Add end-to-end tests covering complete user workflows.
- Add reproducible local database setup and migration instructions.
- Add deployment and container orchestration guidance.
- Add screenshots, architecture diagrams, and a short product demo.
- Perform security review and operational testing before any production use.

## Contributing

Contributions and suggestions are welcome. For substantial changes:

1. Create a feature branch.
2. Keep changes focused and add or update tests.
3. Run the backend test suite and frontend build.
4. Never include secrets or local environment files in commits.
5. Open a pull request describing the change and its validation.

## License

No license is currently specified. Unless a license is added to this repository, the code is not automatically granted an open-source license. Contact the repository owner for permission before redistributing or reusing it.
