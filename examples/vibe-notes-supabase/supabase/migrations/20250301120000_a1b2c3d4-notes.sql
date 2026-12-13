-- PLANTED HOLE 1: the notes table never had row-level security turned on, so anyone with
-- the public key can read and change every user's notes.
create table public.notes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  body text not null,
  created_at timestamptz not null default now()
);

create table public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  display_name text,
  email text,
  is_admin boolean not null default false
);
alter table public.profiles enable row level security;

create policy "Profiles are viewable by everyone" on public.profiles
  for select using (true);
-- PLANTED HOLE 2: "let users edit their profile" became a policy that lets anyone edit any
-- profile, including setting is_admin.
create policy "Users can update profiles" on public.profiles
  for update using (true);
