# CNG Mix Fuel Log — Multi-Car Dual-Fuel Mobile App

An open-source Python mobile app (built with **Flet** + **Supabase**) for **CNG, Petrol, Diesel, and Mix (CNG + Petrol / Diesel)** car owners — keeping **liquid-fuel distance strictly separate from CNG `km/kg` mileage**.

## Key Features
1. **Supabase Auth & Cloud Sync:**
   - **Email + Password** Sign-In and Sign-Up (captures **Full Name**, **Email ID**, **Car Model** from presets or custom entry, **Fuel Type**, and optional Registration No.).
   - **Google Sign-In** (Supabase OAuth PKCE flow).
   - **Guest Mode (Local Only):** Works offline with **no cloud access**; as soon as a guest signs in or creates an account, all local cars and fuel logs **auto-upload and sync** to Supabase.
2. **Multi-Car Support:**
   - Pick from built-in popular cars or choose **`Other (Enter car name)`** to enter any custom car.
   - Switch between multiple cars from the top header or **Vehicle** tab; every car keeps its own odometer, rates, charts, and fuel logs.
3. **All Fuel Types (`CNG` | `PETROL` | `DIESEL` | `MIX`):**
   - Log pure **CNG**, **Petrol**, **Diesel**, or **Mix (`CNG + Petrol` / `CNG + Diesel`)** runs.
   - In Mix mode, liquid-fuel distance (`100 km`) is excluded from CNG `km/kg` (`300 km ÷ 9 kg = 33.33 km/kg`) while tracking blended `₹/km` and savings.
4. **Fuel Logs Dashboard & 4-Step Pump Flow:**
   - **Monthly** (default), **Weekly**, and **All (Lifetime)** views with **Spent ₹** and **Mileage** area/line charts.
   - Tap any log for full billing/odometer details, **Edit Log**, and **Delete Log**.

## Supabase Setup
1. Create a free project at [supabase.com](https://supabase.com).
2. Open **SQL Editor** and run [`supabase/schema.sql`](supabase/schema.sql) (creates `profiles`, `vehicles`, `fuel_logs` with Row-Level Security).
3. *(Optional for Google Sign-In)* In **Authentication → Providers → Google**, enable Google OAuth and add `http://127.0.0.1:*` to **Authentication → URL Configuration → Redirect URLs**.
4. Copy `.env.example` to `.env` (gitignored) and add your project URL and publishable/anon key, or export environment variables before running/building:
   ```bash
   cp .env.example .env
   # or:
   export SUPABASE_URL="https://YOUR_PROJECT.supabase.co"
   export SUPABASE_ANON_KEY="YOUR_PUBLIC_PUBLISHABLE_KEY"
   ```

## Run Locally
```bash
.venv/bin/flet run main.py
```

## Build Standalone Android APK
```bash
.venv/bin/flet build apk
```

## Run Tests
```bash
.venv/bin/python -m unittest discover -s tests -v
```
