// This file is generated the way an AI app builder writes it. The publishable (anon) key is
// meant to be public; row-level security is what protects the data.
import { createClient } from '@supabase/supabase-js';

export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
);
