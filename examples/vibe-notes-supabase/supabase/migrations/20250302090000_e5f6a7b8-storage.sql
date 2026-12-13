-- PLANTED HOLE 4: invoices are uploaded to a public bucket, so anyone with a file's URL can
-- download it without signing in.
insert into storage.buckets (id, name, public) values ('invoices', 'invoices', true);
create policy "Anyone can view invoices" on storage.objects
  for select using (bucket_id = 'invoices');
create policy "Users upload their own invoices" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'invoices' and auth.uid()::text = (storage.foldername(name))[1]);
