# CNG Mix Fuel Log — Dual-Fuel Mileage Mobile App

An open-source Python mobile app (built with **Flet**) modeled after a real pump-side fuel logbook for **any dual-fuel CNG + Petrol car** — keeping **petrol distance strictly separate from CNG `km/kg` mileage**.

## Why Mix Mode?
If you fill **9 kg CNG at ₹95/kg** (₹855) and drive **300 km on CNG + 100 km on Petrol** (400 km total):
- **Wrong (standard fuel apps):** `400 km ÷ 9 kg = 44.44 km/kg`
- **This app (Mix / CNG+Petrol):**
  - **Pure CNG Mileage:** `300 km ÷ 9 kg = 33.33 km/kg` (₹2.85/km)
  - **Petrol Portion:** Calculated from exact litres or estimated from your baseline petrol `km/L` (`5.56 L`, `₹583.33`)
  - **Blended Mix Cost/km:** `₹1,438.33 ÷ 400 km = ₹3.60/km`
  - **Savings vs Pure Petrol:** `₹895.00 saved (38.4%)`

## Screens & Flow
1. **Fuel Logs Dashboard (Home):**
   - Vehicle header (custom car model & registration number).
   - **Monthly** summary by default (`Spent in Month` + `Average Mileage` + current odometer) with **Weekly** and **All (Lifetime)** toggles.
   - **Area / Line Graph** switching between **Spent ₹** (cumulative monthly spend) and **Mileage** (`CNG km/kg` + `Petrol km/L`).
   - **Recently Visited** fuel stations for 1-tap logging.
   - **Recent Transactions** list — tap any log to open **Fuel Log Details** with **Edit Log** and **Delete Log**.
2. **`+ Log Fuel` 4-Step Pump Flow (`CNG` | `PETROL` | `MIX`):**
   - **Step 1:** Total Amount (`₹`) + Fuel Station + Payment Method (`UPI`, `Cash`, `Card`).
   - **Step 2:** Fuel Price (`₹/kg` or `₹/L`) with quick default chip or **Enter quantity instead** toggle.
   - **Step 3:** Odometer Reading showing **`LAST READING`** chip (`Skip Odo →` supported) + optional **Mix Petrol Distance (`km`)** so petrol km is excluded from CNG mileage.
   - **Step 4:** Billing & Odometer review with **Full Tank** switch (`Full` vs `Partial` fill) and **Save Fuel Log**.
3. **Mix Calc Tab:** Quick calculator to test `CNG km + Petrol km` runs and auto-save directly to Fuel Logs.
4. **Vehicle Tab:** Configure your car model, registration number, default CNG/Petrol prices, baseline petrol `km/L`, CNG tank reference, and starting/current odometer.

## Run Locally
```bash
.venv/bin/flet run main.py
```

## Preview on Your Phone (Android / iOS)
Install the **Flet** app from Google Play / App Store, then run on the same Wi-Fi network:
```bash
.venv/bin/flet run --android main.py
```

## Build Standalone Android APK
```bash
.venv/bin/flet build apk
```
*(Requires Flutter / Android SDK configured on your machine.)*

## Run Tests
```bash
.venv/bin/python -m unittest discover -s tests -v
```
