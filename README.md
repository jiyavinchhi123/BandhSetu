# BandhSetu — Smarter Bandhej Artisan & Business Management

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18.3+-61DAFB.svg?logo=react&logoColor=black)](https://react.dev)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7+-3178C6.svg?logo=typescript&logoColor=white)](https://www.typescriptlang.org)
[![TailwindCSS](https://img.shields.io/badge/TailwindCSS-3.4+-38B2AC.svg?logo=tailwind-css&logoColor=white)](https://tailwindcss.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1.svg?logo=postgresql&logoColor=white)](https://supabase.com)
[![PWA](https://img.shields.io/badge/PWA-Installable-A20D38.svg)](https://bandhsetu.vercel.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**BandhSetu** is a production-ready, multi-tenant SaaS & Progressive Web App (PWA) engineered for Indian Bandhej (Bandhani) textile workshops managing 200–500 artisan women workers across Gujarat (Jamnagar, Bhuj, Mandvi, Anjar, Khambhalia, Patan, and Kutch craft clusters).

- **Live Web & PWA App:** [https://bandhsetu.vercel.app](https://bandhsetu.vercel.app)
- **Production API:** Deployed on Azure App Service (`bandhsetu-api`) with Supabase PostgreSQL

---

## Key Highlights

### 1. Multi-Tenant Security, 10-Digit Company ID & Persistent Sessions
- **Unique 10-Digit Company ID**: Every newly registered company receives a cryptographically random, unique **10-digit Company ID**. Both **Company Owners/Admins** and **Workshop Managers** sign in with their exact 10-digit Company ID, enforcing strict tenant isolation.
- **Email Verification System**: All accounts (`admin`, `manager`, `PLATFORM_OWNER`, `PLATFORM_DEVELOPER`) default to `is_email_verified = false` and must verify email ownership via a single-use, 24-hour SHA-256 hashed link (`/verify-email`) before signing in.
- **30-Day Persistent Login**: Sessions stay active across PWA/browser restarts with sliding expiration, requiring re-authentication only after **30 days (1 month) of inactivity** (`ACCESS_TOKEN_EXPIRE_MINUTES=43200`, `SESSION_INACTIVITY_TIMEOUT_MINUTES=43200`).

### 2. Role-Based Access Control (RBAC)
- **Company Owner / Primary Admin**: 24/7 unrestricted access to artisan directory, item catalogue & pricing, work distribution, returns, artisan payments & wage statements (CSV/PDF), manager approvals/timings/locks, company settings, and reports.
- **Workshop Manager**: Registers using the Company Owner's 10-digit Company ID; can manage artisans, **Give Work**, **Receive Return**, **record artisan payments/advances**, and view artisan Khata & payment ledgers within configurable IST operating hours (default `09:00 AM – 08:00 PM IST`). If locked or outside hours (`/access-locked`), displays the company's Primary Admin phone number with a clickable `tel:` link.
- **Platform Owner & Platform Developer (`/dev-console`)**: Isolated internal SaaS administration portal with mandatory email MFA, persistent telemetry, Alerts & Incidents, Alert Rules, Company Directory onboarding (`PENDING_REVIEW` / `ACTIVE` / `SUSPENDED` / `REJECTED`), Gmail SMTP notifications with deep links (`/dev-console/companies/:code`, `/dev-console/incidents/:id`), immutable audit logs, and strict isolation from company operational/manager PII.
- **Zero Login for Artisans**: Women artisans do not require logins; all custody and wages are tracked through double-entry ledgers.

### 3. Production Khata, Ledgers & Quality Control
- **Historical Price Protection**: Work consignments capture an immutable `rate_per_piece` snapshot. Later catalogue price updates never alter existing batches.
- **Strict Ledger Separation**:
  - **Material Ledger**: Worker-account perspective `DEBIT` (fabric issued) and `CREDIT` (fabric returned).
  - **Money Ledger**: Worker-account perspective `CREDIT` (accepted piece wages) and `DEBIT` (advances & wage payouts).
- **Partial Returns & Quality Rejections**: Supports multiple partial returns per batch; rejected pieces earn `₹0.00` wage.
- **Smart Numeric Artisan Search**: Searching 1–3 digit numbers (`1`, `2`, `4`, ...) strictly matches Artisan Serial IDs (`SB-4`, `PB-4`), while 4+ digits search phone numbers and text searches names, towns, and addresses.
- **Duplicate Payment & Idempotency Protection**: Guards against duplicate UTR/reference numbers and rapid double submissions.
- **10 KPI Cards & 10 Specialized Reports**: Live workshop metrics with Excel/CSV and print-optimized PDF exports.

### 4. Bilingual English & Gujarati + Mobile-First PWA
- **Bidirectional English ↔ Gujarati**: Full UI localization plus automatic phonetic transliteration for artisan names and addresses — English entries display in Gujarati in `ગુજરાતી` mode, and Gujarati entries display in English in `EN` mode.
- **Installable Android / Desktop PWA**: Includes `manifest.webmanifest`, square icons (`192×192`, `512×512`, `180×180`), `sw.js` network-first shell (never caches `/api/` responses), light cream (`#FFF9F6`) Android system bars, hamburger drawer, bottom mobile navigation, and clickable `tel:` / `mailto:` links.

---

## System Architecture

```mermaid
flowchart TD
    Client["Mobile PWA / Desktop Web (React 18 + Vite + Tailwind on Vercel)"] -->|HTTPS REST API| Backend["FastAPI Backend (Python 3.12 on Azure App Service)"]
    Backend -->|JWT + 10-Digit Company ID + IST Window| Auth["Access Control, RBAC & Email Verification"]
    Backend -->|SQLAlchemy 2.0 + Alembic| DB[("Supabase PostgreSQL Pooler (Prod) / SQLite (Dev)")]
    Backend -->|Gmail SMTP STARTTLS| Mail["Email Verification, OTPs, Company & Infra Alerts"]
    Backend -->|Encrypted Daily Backups| Backup["Automated DB Backup Service"]
```

---

## Technology Stack

| Layer | Technology | Key Libraries / Services |
|---|---|---|
| **Frontend & PWA** | React 18, Vite 6, TypeScript 5.7 | Tailwind CSS, React Router v6, Lucide React, Web App Manifest + Service Worker |
| **Backend** | Python 3.11–3.14, FastAPI 0.115 | Pydantic v2, SQLAlchemy 2.0, Alembic, Uvicorn, PyJWT, bcrypt, psycopg3 |
| **Database** | PostgreSQL 15+ (Prod) / SQLite (Dev) | Supabase Cloud (PgBouncer Transaction Pooler), Composite Indexes |
| **Hosting & CI/CD** | Vercel (Frontend) + Azure App Service (Backend) | GitHub Actions (`.github/workflows/azure-backend.yml`), Render blueprint (`render.yaml`) |
| **Notifications** | Google Gmail SMTP (`smtp.gmail.com:587`) | Verification links, Password Reset OTP, New Company Review, Infra Alerts |

---

## Project Structure

```text
Bandhani/
├── .github/workflows/
│   └── azure-backend.yml        # Automated CI/CD deployment to Azure App Service
├── backend/
│   ├── alembic/                 # Database migrations
│   ├── app/
│   │   ├── api/v1/endpoints/    # auth, workers, items, distributions, payments, analytics, company, managers, platform_*
│   │   ├── cli/                 # Platform Owner bootstrap CLI
│   │   ├── core/                # config, security, telemetry, idempotency
│   │   ├── database/            # session, atomic transactions, indexes
│   │   ├── models/              # SQLAlchemy models
│   │   ├── schemas/             # Pydantic request/response schemas
│   │   └── services/            # Business logic, access control, SMTP notifications, backups
│   ├── tests/                   # Pytest & E2E security/RBAC/telemetry test suites
│   └── requirements.txt
├── frontend/
│   ├── public/                  # manifest.webmanifest, sw.js, PWA icons, brand assets
│   ├── src/
│   │   ├── components/          # Layout, navigation, ledgers, UI primitives
│   │   ├── context/             # AuthContext, PlatformAuthContext, LanguageContext
│   │   ├── pages/               # Login, VerifyEmail, AccessLocked, Dashboard, Workers, WorkerProfile, Items, Reports, Settings, DevConsole
│   │   ├── services/api.ts      # Typed REST client
│   │   └── utils/               # translations (EN ↔ GU + transliteration), formatters
│   ├── index.html
│   └── vercel.json
└── docs & guides                # API_DOCUMENTATION.md, DATABASE_SCHEMA.md, DEPLOYMENT.md, LOCAL_SETUP.md, USER_GUIDE.md
```

---

## Quick Start (Localhost Development)

### 1. Backend (FastAPI)
```bash
cd backend
python -m venv venv
.\venv\Scripts\activate          # Windows PowerShell
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```
- Swagger Docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- Health Check: [http://localhost:8000/api/v1/health](http://localhost:8000/api/v1/health)

### 2. Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```
- Web App: [http://localhost:5173](http://localhost:5173)

---

## Key Environment Variables

### Backend (`backend/.env` / Azure App Settings)
- `APP_ENV=production` / `DEBUG=false`
- `DATABASE_URL` — SQLite for local dev or Supabase PostgreSQL pooler URI in production
- `JWT_SECRET_KEY` — Strong `>=32`-character random secret
- `ACCESS_TOKEN_EXPIRE_MINUTES=43200` & `SESSION_INACTIVITY_TIMEOUT_MINUTES=43200` (30-day session)
- `FRONTEND_URL` & `CORS_ORIGINS` — Public frontend URL(s) (e.g. `https://bandhsetu.vercel.app`)
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME` — Gmail SMTP (`smtp.gmail.com:587`)
- `REQUIRE_COMPANY_APPROVAL` — `true`/`false` toggle for manual company onboarding review

### Frontend (`frontend/.env` / Vercel Config)
- `VITE_API_BASE_URL` — Backend API base URL (e.g. `https://bandhsetu-api-ggbbhjfng2e2bff3.centralindia-01.azurewebsites.net/api/v1`)

### Platform Owner Bootstrap CLI
```powershell
python -m app.cli.bootstrap_platform_owner
python -m app.cli.bootstrap_platform_owner --verify-owner
```

---

## Verification & Build Commands

```powershell
# Frontend TypeScript check & production build
npm --prefix frontend run build

# Backend tests (Email Verification, Company Approval, Forgot Password OTP, Alerts)
$env:PYTHONPATH="backend"; $env:TESTING="1"; $env:DATABASE_URL="sqlite:///./backend/bandhej_dev.db"; .\backend\venv\Scripts\python.exe -m pytest backend\tests\test_email_verification.py backend\tests\test_company_approval.py backend\tests\test_forgot_password_otp.py backend\tests\test_alert_email_templates.py backend\tests\test_smtp_notifications.py -v
```

---

## Additional Documentation

- [API Documentation](API_DOCUMENTATION.md)
- [Database Schema](DATABASE_SCHEMA.md)
- [Deployment Guide](DEPLOYMENT.md)
- [Local Setup Guide](LOCAL_SETUP.md)
- [User Guide](USER_GUIDE.md)

---

## License

MIT License. Copyright &copy; 2026 BandhSetu Enterprise.
