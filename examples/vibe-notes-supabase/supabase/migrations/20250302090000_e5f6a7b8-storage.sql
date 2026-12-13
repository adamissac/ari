-- PLANTED HOLE 4: invoices are uploaded to a public bucket, so anyone with a file's URL can
-- download it without signing in.
insert into storage.buckets (id, name, public) values ('invoices', 'invoices', true);
