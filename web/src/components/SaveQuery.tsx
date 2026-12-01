import { useEffect, useState } from "react";
import { Bookmark, X } from "lucide-react";
import { usePrefs } from "../lib/prefs";
import { inputCls } from "./ui";

export function SaveQuery({ route, params, label }: { route: string; params: Record<string, string>; label: string }) {
  const { setPrefs } = usePrefs();
  const [name, setName] = useState("");
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => setSaved(false), [route, JSON.stringify(params)]);
  if (!editing) return <button className="cc-action" onClick={() => { setEditing(true); setSaved(false); }}><Bookmark size={14} />{saved ? "Saved" : label}</button>;
  return <form className="flex flex-wrap items-center gap-1.5" onSubmit={e => {
    e.preventDefault();
    if (!name.trim()) return;
    const query = { id: Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, "0")).join(""), name: name.trim(), route, params, createdAt: Date.now() };
    setPrefs(p => ({ ...p, savedQueries: [query, ...p.savedQueries] }));
    setName(""); setEditing(false); setSaved(true);
  }}>
    <input autoFocus aria-label="Preset name" className={inputCls + " max-w-44"} placeholder="Preset name" maxLength={80} value={name} onChange={e => setName(e.target.value)} />
    <button className="cc-action" disabled={!name.trim()}>Save</button>
    <button type="button" className="cc-action" aria-label="Cancel save" onClick={() => setEditing(false)}><X size={14} /></button>
  </form>;
}
