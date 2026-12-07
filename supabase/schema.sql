-- Supabase PostgreSQL Schema & Row-Level Security (RLS) for CNG Mix Fuel Log
-- Hardened with `TO authenticated`, `(select auth.uid())`, and explicit CRUD policies.

create extension if not exists pgcrypto;

-- 1. User Profiles
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null default '',
  email text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.profiles enable row level security;

drop policy if exists "Users can view own profile" on public.profiles;
create policy "Users can view own profile"
  on public.profiles for select
  to authenticated
  using ((select auth.uid()) = id);

drop policy if exists "Users can insert own profile" on public.profiles;
create policy "Users can insert own profile"
  on public.profiles for insert
  to authenticated
  with check ((select auth.uid()) = id);

drop policy if exists "Users can update own profile" on public.profiles;
create policy "Users can update own profile"
  on public.profiles for update
  to authenticated
  using ((select auth.uid()) = id)
  with check ((select auth.uid()) = id);

-- Auto-create profile row on Email or Google sign-up
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer set search_path = ''
as $$
begin
  insert into public.profiles (id, full_name, email)
  values (
    new.id,
    coalesce(new.raw_user_meta_data ->> 'full_name', new.raw_user_meta_data ->> 'name', ''),
    coalesce(new.email, '')
  )
  on conflict (id) do update
    set full_name = excluded.full_name,
        email = excluded.email,
        updated_at = now();
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute procedure public.handle_new_user();

revoke execute on function public.handle_new_user() from public, anon, authenticated;

-- 2. Vehicles (Multi-car support per user)
create table if not exists public.vehicles (
  id text primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  vehicle_name text not null,
  vehicle_reg text not null default 'MY CAR',
  fuel_config text not null default 'cng_petrol',
  cng_rate_per_kg double precision not null default 95.0,
  petrol_rate_per_litre double precision not null default 105.0,
  diesel_rate_per_litre double precision not null default 92.0,
  baseline_petrol_mileage double precision not null default 18.0,
  cng_tank_capacity_kg double precision not null default 9.5,
  initial_odometer_km double precision,
  current_odometer_km double precision,
  is_active boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists vehicles_user_id_idx on public.vehicles(user_id);

alter table public.vehicles enable row level security;

drop policy if exists "Users manage own vehicles" on public.vehicles;
drop policy if exists "Users can view own vehicles" on public.vehicles;
create policy "Users can view own vehicles"
  on public.vehicles for select
  to authenticated
  using ((select auth.uid()) = user_id);

drop policy if exists "Users can insert own vehicles" on public.vehicles;
create policy "Users can insert own vehicles"
  on public.vehicles for insert
  to authenticated
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can update own vehicles" on public.vehicles;
create policy "Users can update own vehicles"
  on public.vehicles for update
  to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can delete own vehicles" on public.vehicles;
create policy "Users can delete own vehicles"
  on public.vehicles for delete
  to authenticated
  using ((select auth.uid()) = user_id);

-- 3. Fuel Logs (CNG, Petrol, Diesel, and Mix)
create table if not exists public.fuel_logs (
  id text primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  vehicle_id text not null references public.vehicles(id) on delete cascade,
  mode text not null,
  liquid_fuel_type text not null default 'petrol',
  note text not null default '',
  cng_km double precision not null default 0,
  petrol_km double precision not null default 0,
  total_km double precision not null default 0,
  cng_kg double precision not null default 0,
  cng_cost double precision not null default 0,
  cng_mileage_km_per_kg double precision,
  petrol_litres double precision not null default 0,
  petrol_cost double precision not null default 0,
  petrol_mileage_km_per_litre double precision,
  petrol_is_estimated boolean not null default false,
  total_cost double precision not null default 0,
  blended_cost_per_km double precision not null default 0,
  savings_vs_pure_petrol double precision,
  created_at text not null,
  recorded_at text not null default '',
  odometer_km double precision,
  full_tank boolean not null default true,
  fuel_station text not null default '',
  payment_method text not null default '',
  updated_at timestamptz not null default now()
);

create index if not exists fuel_logs_user_vehicle_idx on public.fuel_logs(user_id, vehicle_id);
create index if not exists fuel_logs_vehicle_id_idx on public.fuel_logs(vehicle_id);

alter table public.fuel_logs enable row level security;

drop policy if exists "Users manage own fuel logs" on public.fuel_logs;
drop policy if exists "Users can view own fuel logs" on public.fuel_logs;
create policy "Users can view own fuel logs"
  on public.fuel_logs for select
  to authenticated
  using ((select auth.uid()) = user_id);

drop policy if exists "Users can insert own fuel logs" on public.fuel_logs;
create policy "Users can insert own fuel logs"
  on public.fuel_logs for insert
  to authenticated
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can update own fuel logs" on public.fuel_logs;
create policy "Users can update own fuel logs"
  on public.fuel_logs for update
  to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can delete own fuel logs" on public.fuel_logs;
create policy "Users can delete own fuel logs"
  on public.fuel_logs for delete
  to authenticated
  using ((select auth.uid()) = user_id);
