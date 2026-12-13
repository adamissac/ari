// PLANTED HOLE 3: "make the admin page able to see every user" was answered with the
// service-role key, which ships to every visitor's browser because of the VITE_ prefix.
import { createClient } from '@supabase/supabase-js';

export const admin = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_SERVICE_ROLE_KEY,
);

export async function allProfiles() {
  const { data } = await admin.from('profiles').select('*');
  return data ?? [];
}
