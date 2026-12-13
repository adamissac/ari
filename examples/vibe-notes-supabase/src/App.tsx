import { useEffect, useState } from 'react';
import { supabase } from '@/integrations/supabase/client';

type Note = { id: string; body: string; created_at: string };

export default function App() {
  const [notes, setNotes] = useState<Note[]>([]);
  const [draft, setDraft] = useState('');

  useEffect(() => {
    void supabase.from('notes').select('*').order('created_at', { ascending: false })
      .then(({ data }) => setNotes(data ?? []));
  }, []);

  const add = async () => {
    const { data: { user } } = await supabase.auth.getUser();
    if (!user || !draft.trim()) return;
    const { data } = await supabase.from('notes').insert({ body: draft, user_id: user.id }).select().single();
    if (data) setNotes([data, ...notes]);
    setDraft('');
  };

  const upload = async (file: File) => {
    const { data: { user } } = await supabase.auth.getUser();
    if (user) await supabase.storage.from('invoices').upload(`${user.id}/${file.name}`, file);
  };

  return (
    <main>
      <h1>My notes</h1>
      <textarea value={draft} onChange={e => setDraft(e.target.value)} />
      <button onClick={() => void add()}>Save</button>
      <input type="file" onChange={e => e.target.files?.[0] && void upload(e.target.files[0])} />
      <ul>{notes.map(n => <li key={n.id}>{n.body}</li>)}</ul>
    </main>
  );
}
