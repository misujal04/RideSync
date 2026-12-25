# RideSync

### College Student Ride-Sharing Platform

RideSync is a college-focused ride-sharing platform designed to connect students travelling on similar routes at compatible times. The platform helps students coordinate shared rides, manage bookings, and share travel expenses conveniently.

The project aims to make daily college commuting more affordable, convenient, and efficient by making better use of available seats in private two-wheelers and cars.

## 🎯 Application Architecture

- **2 Role-Based Dashboards:** Student App (with integrated **Passenger** and **Host Mode**) and a separate **Campus Admin Dashboard** with six management sections.
- **7 Student Pages:** Login/Register with email and WhatsApp OTP, dual-channel password reset, Home Dashboard, Explore Rides, My Commutes, My Garage, Wallet & Campus Pass, and My Profile.
- **6 Admin Sections:** Overview, Student Verification, Vehicle Verification, Ride Management, Complaints & Transaction Records, and Email OTP (Gmail SMTP).
- **Native Modals (`<dialog>`):** Host a Ride, Booking Confirmation, Boarding PIN Pass, Cancel Ride Confirmation, Rate Ride, Safety Complaint Report, Emergency SOS, Add Money, Add Vehicle, and Admin Inspection dialogs.

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| HTML5 & Tailwind CSS | Web structure and responsive UI |
| JavaScript (ES Modules) | Client interactivity, native `<dialog>` & Popover API |
| Python & Django 6 | Full-stack web framework & ORM |
| MySQL 8 | Relational database (`ridesync_db`) |
| Git & GitHub | Version control and collaboration |

## 🚀 Local Setup & Run Instructions

### 1. Prerequisites
- Python 3.12+
- MySQL 8 server running locally (`127.0.0.1:3306`)
- Node.js 20+ for the optional WhatsApp OTP gateway

### 2. Configure Database & Environment
```bash
mysql -u root -e "CREATE DATABASE IF NOT EXISTS ridesync_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
cp .env.example .env
# Edit .env if your MySQL root user has a password
# For HTTPS proxies/tunnels, add each exact origin to DJANGO_CSRF_TRUSTED_ORIGINS; do not use a wildcard tunnel domain
```
To deliver OTPs to email inboxes, sign in as Campus Admin and open
`/admin-panel/?section=email`. Enable Google 2-Step Verification, create a
Google App Password, enter the Gmail address and App Password, save, then use
the test-email button. The App Password is encrypted in the database with
`DJANGO_SECRET_KEY`; keep that key stable and private. The development console
email backend prints OTP messages to the server output until Gmail SMTP is
enabled. WhatsApp OTP delivery uses the linked Baileys gateway. Configure
`BAILEYS_GATEWAY_TOKEN` in `.env` before starting it; the token must be shared
with the Django bridge.

### 3. Install Dependencies, Migrate & Seed Data
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
python manage.py migrate
python manage.py seed_ridesync
```
The development configuration keeps `DJANGO_DEBUG=True` so the demo wallet can
simulate top-ups. The top-up endpoint fails closed when `DJANGO_DEBUG=False`;
integrate and verify a real payment provider before enabling production
payments.

For production, set `DJANGO_DEBUG=False`, use a unique random
`DJANGO_SECRET_KEY` (at least 50 characters), configure explicit
`DJANGO_ALLOWED_HOSTS`, and serve the app through HTTPS. Set
`DJANGO_SECURE_SSL_REDIRECT=True` only after HTTPS and proxy handling are
configured. Generate a shared internal WhatsApp gateway token with
`python -c "import secrets; print(secrets.token_urlsafe(48))"` and set
`BAILEYS_GATEWAY_TOKEN` in `.env`. The Django bridge and Node gateway use the
same token; keep the gateway bound to loopback. Gateway control and OTP routes
reject unauthenticated requests.

Public login and OTP endpoints use database-backed request limits, and each
OTP challenge expires after five incorrect code attempts. OTP values are stored
as salted hashes.

### Mapbox maps setup

Ride maps use Mapbox GL JS, Search Box autocomplete, and the Directions API.
Create a Mapbox **public** access token and set `MAPBOX_PUBLIC_TOKEN` in `.env`.
The token is intentionally delivered to the browser: restrict it to the exact
development and production URLs and the required map, search, and directions
access. Do not allow all `*.trycloudflare.com` URLs; allow only the current
temporary tunnel hostname and remove it when that hostname changes. Review
Mapbox usage and billing limits in your account.

Search Box suggestions and selected coordinates are kept only in the browser
for autocomplete and route previews; RideSync stores the location text you
typed, not Mapbox's temporary search results or coordinates. Route previews use
Mapbox's `driving` profile, which is an automotive estimate and not
motorcycle-specific. Without a token, the dashboard retains its illustrative
corridor map and Mapbox search and routing remain disabled.

`requirements.txt` contains supported Python dependency ranges and
`requirements.lock` pins the tested runtime versions. The gateway's
`package-lock.json` pins its Node.js dependencies; install them with `npm ci`.

### 4. Run the Development Server
```bash
python manage.py runserver
```
Open http://127.0.0.1:8000/login/ in your browser.

**Demo Accounts (pre-seeded):**
- **Student 1 (Host & Rider):** `aarav.mehta@imcc.edu.in` / `ridepool2026`
- **Student 2 (Rider):** `neha.joshi@imcc.edu.in` / `ridepool2026`
- **Campus Admin:** `admin@ridesync.edu.in` / `admin2026`

### 5. Run Automated Tests
```bash
python manage.py test
```

### 6. Run Quality Checks
```bash
pip install -r requirements-dev.txt
ruff check .
cd whatsapp_gateway
npm ci
npm run check
```
Run `npm run format` from `whatsapp_gateway/` to apply the configured
JavaScript formatting.

GitHub Actions runs the Django test suite, Ruff, and gateway checks on every
push and pull request. See [CONTRIBUTING.md](CONTRIBUTING.md) for branch and
pull-request workflow.

## 🎓 Project Information

- **Project Name:** RideSync
- **Project Type:** MCA Capstone Team Project
- **Institution:** Institute of Management and Career Courses (IMCC), Pune
- **Team Name:** Team Ekta
- **Project Track:** Artificial Intelligence & Machine Learning
- **Project Category:** Capstone Team Project

---

*RideSync — Connecting students, sharing rides, simplifying college commutes.*
