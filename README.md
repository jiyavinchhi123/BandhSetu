# BandhSetu — Smarter Bandhej Artisan & Business Management

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18.3+-61DAFB.svg?logo=react&logoColor=black)](https://react.dev)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.5+-3178C6.svg?logo=typescript&logoColor=white)](https://www.typescriptlang.org)
[![TailwindCSS](https://img.shields.io/badge/TailwindCSS-3.4+-38B2AC.svg?logo=tailwind-css&logoColor=white)](https://tailwindcss.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15+-4169E1.svg?logo=postgresql&logoColor=white)](https://www.postgresql.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**BandhSetu** is a production-ready enterprise management web application engineered specifically for Indian Bandhej (Bandhani) textile manufacturing businesses managing 200–500 artisan women workers in Gujarat (Jamnagar, Bhuj, Mandvi, Anjar, and Kutch craft clusters).

---

## Key Highlights

- **Multi-Tenant Security & 10-Digit Company ID**:
  - Every newly registered company receives a cryptographically random, unique **10-digit Company ID**.
  - Both **Company Owners/Admins** and **Workshop Managers** must sign in using their exact 10-digit Company ID, enforcing strict tenant isolation.
- **Email Verification System**:
  - All accounts (Company Owners, Workshop Managers, Platform Owners, and Platform Developers) default to `is_email_verified = false` and must verify email ownership via a single-use, 24-hour SHA-256 hashed link (`/verify-email`) before signing in.
  - Changing an account email invalidates active sessions and requires re-verification.
- **Role-Based Access Control (RBAC)**:
  - **Company Owner / Administrator**: 24/7 unrestricted access, catalogue pricing, manager approval/lock controls, company operating rules, audit trails, and financial reporting.
  - **Workshop Manager**: Requires the Company Owner's 10-digit Company ID to register and sign in; permitted between configurable workshop operating hours (default **09:00 AM – 08:00 PM IST**) with automatic session revocation outside permitted hours.
  - **Platform Owner & Platform Developer (`/dev-console`)**: Isolated internal platform administration with mandatory email MFA, persistent telemetry, Alerts & Incidents, Company Directory onboarding approval/rejection, Gmail SMTP notifications with deep links (`/dev-console/companies/:code`, `/dev-console/incidents/:id`), and strict isolation from company operational/manager PII.
  - **Zero Login for Artisans**: Women artisans do not have logins; their accounts are tracked through double-entry ledgers.
- **Bilingual English & Gujarati Localization**:
  - Full native Gujarati (ગુજરાતી) support across the entire interface (Khata, work distributions, payments, artisan directory, and settings).
- **Historical Price Protection**:
  - Consignments store an immutable unit rate snapshot (`rate_per_piece`). Subsequent catalogue price modifications never alter past batch contracts.
- **Strict Separation of Ledgers**:
  - **Material Ledger**: Worker-account perspective DEBIT (fabric given) and CREDIT (fabric returned).
  - **Money Ledger**: Worker-account perspective CREDIT (earned wages) and DEBIT (advances & wage payouts).
- **Quality Inspection & Partial Returns**:
  - Supports multiple partial returns against a single consignment.
  - Quality rejections (broken knots, torn fabric, dye bleed) earn **₹0.00** wage. Wages accrue **only** on accepted pieces.
- **Duplicate Payment Prevention**:
  - Prevents reusing payment reference numbers (UPI UTR / Bank Ref) and guards against rapid double-clicks.
- **10 Real-Time Dashboard KPI Cards & 10 Specialized Reports**:
  - Instant aggregation of registered artisans, pieces in custody, wages earned, advances, payouts, and net outstanding balances.
  - Multi-format export: Native Excel/CSV and print-optimized PDF view.
- **Mobile-First & Responsive Design**:
  - Mobile navigation drawer with accessible hamburger menu, bottom tab bar, scrollable Khata tables, keyboard-safe modals, and clickable `tel:` / `mailto:` contact links across 360px+ mobile screens, tablets, and desktops.
  - Touch targets $\ge 44\text{px}$ with `touch-manipulation`.

---

## System Architecture

```mermaid
flowchart TD
    Client["Mobile / Desktop Web Client (React + Vite + Tailwind)"] -->|HTTPS REST API| Backend["FastAPI Backend Server (Python 3.11-3.14)"]
    Backend -->|JWT Bearer + IST Window Check| Auth["Access Control & Security Service"]
    Backend -->|Alembic / SQLAlchemy ORM| DB[("Database: SQLite in Dev / Supabase PostgreSQL in Prod")]
    Backend -->|Atomic Online Backup| Backup["Automated DB Backup Utility (30-day Retention)"]
```

---

## Technology Stack

| Layer | Technology | Key Libraries / Frameworks |
|---|---|---|
| **Frontend** | React 18, Vite 6, TypeScript 5.5 | Tailwind CSS, React Router v6, Lucide React, KaTeX |
| **Backend** | Python 3.11–3.14, FastAPI 0.115 | Pydantic v2, SQLAlchemy 2.0, Alembic, Uvicorn, PyJWT, bcrypt |
| **Database** | SQLite (Dev) / PostgreSQL 15+ (Prod) | Supabase Cloud, Connection Pooling, Row Level Security |
| **Deployment** | Vercel (Frontend) + Render (Backend) | Automatic HTTPS, Health Checks, Environment Isolation |

---

## Quick Start (Localhost Development)

### 1. Backend (FastAPI)
```bash
# Navigate to backend
cd backend

# Create and activate virtual environment (Windows PowerShell)
python -m venv venv
.\venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run migrations (creates SQLite database bandhej_dev.db)
alembic upgrade head

# Start API server
uvicorn app.main:app --reload --port 8000
```
- API Documentation: [http://localhost:8000/docs](http://localhost:8000/docs)
- Health Check: [http://localhost:8000/api/v1/health](http://localhost:8000/api/v1/health)

### 2. Frontend (React + Vite)
```bash
# In a new terminal tab, navigate to frontend
cd frontend

# Install dependencies
npm install

# Start development server
npm run dev
```
- Web Application: [http://localhost:5173](http://localhost:5173)

---

## Environment Variables (`backend/.env`)

Configure these key environment variables for local or production deployment (never commit `.env` files):

- `DATABASE_URL` — SQLite for local tests or Supabase PostgreSQL pooler URI in production
- `FRONTEND_URL` — Public frontend base URL (used in verification, company review, and incident alert email links)
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_TLS` — Google Gmail SMTP (`smtp.gmail.com:587` STARTTLS) for email verification, MFA, OTPs, and incident alerts
- `REQUIRE_COMPANY_APPROVAL` — `True`/`False` toggle for manual `PENDING_REVIEW` company onboarding

### Platform Owner Bootstrap & Migration CLI
```powershell
# Bootstrap initial PLATFORM_OWNER
python -m app.cli.bootstrap_platform_owner

# Verify an existing bootstrapped PLATFORM_OWNER account email
python -m app.cli.bootstrap_platform_owner --verify-owner
```

---

## Verification & Test Suites

```powershell
# Run Email Verification, 10-Digit Company ID & Manager Isolation Tests
$env:PYTHONPATH="backend"; $env:DATABASE_URL="sqlite:///./backend/bandhej_dev.db"; .\backend\venv\Scripts\python.exe -m pytest backend\tests\test_email_verification.py backend\tests\test_company_approval.py backend\tests\test_forgot_password_otp.py -v

# Run Infrastructure Alert Email & Dev Console Deep-Link Tests
$env:PYTHONPATH="backend"; $env:DATABASE_URL="sqlite:///./backend/bandhej_dev.db"; .\backend\venv\Scripts\python.exe -m pytest backend\tests\test_alert_email_templates.py backend\tests\test_smtp_notifications.py backend\tests\test_company_registration_email_and_deeplink.py -v

# Run Master E2E & Security Test Suite
$env:PYTHONPATH="backend"; .\backend\venv\Scripts\python.exe -u backend\tests\test_master_e2e_verification.py

# Run Frontend Production Build & TypeScript Typecheck
npm --prefix frontend run build
```

---

## License

MIT License. Copyright &copy; 2026 BandhSetu Enterprise.
