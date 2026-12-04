import { useEffect, useRef } from "react";
import { ArrowUpRight, SlidersHorizontal, Trash2, X } from "lucide-react";
import { ACTIVE_FRANCHISES, ERAS, savedHref, usePrefs } from "../lib/prefs";
import { useMeta } from "./Filters";
import { Field, Segmented, inputCls } from "./ui";

export default function PreferencesDrawer({ onClose }: { onClose: () => void }) {
  const { favoriteTeam, defaultEra, tableDensity, savedQueries, setPrefs } = usePrefs();
  const meta = useMeta();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return <dialog ref={dialog} className="prefs-drawer" aria-labelledby="prefs-title" onCancel={onClose} onClick={e => { if (e.target === dialog.current && e.clientX < dialog.current.getBoundingClientRect().left) onClose(); }}>
    <div className="flex items-start justify-between border-b border-hair pb-5">
      <div><SlidersHorizontal size={22} className="mb-3 text-turf" /><h2 id="prefs-title" className="editorial-heading text-3xl">Customize CreaseCheck</h2></div>
      <button className="cc-action" aria-label="Close preferences" onClick={onClose}><X size={16} /></button>
    </div>
    <div className="space-y-6 py-6">
      <Field label="Favorite team"><select value={favoriteTeam} className={inputCls} onChange={e => setPrefs(p => ({ ...p, favoriteTeam: e.target.value }))}>
        <option value="">No favorite</option>
        <optgroup label="Active IPL franchises">{ACTIVE_FRANCHISES.map(team => <option key={team}>{team}</option>)}</optgroup>
        <optgroup label="Historical teams">{[...new Set([...(meta?.teams ?? []), favoriteTeam])].filter(team => team && !(ACTIVE_FRANCHISES as readonly string[]).includes(team)).map(team => <option key={team}>{team}</option>)}</optgroup>
      </select></Field>
      <Field label="Default era"><Segmented ariaLabel="Default era" value={defaultEra} options={ERAS} onChange={defaultEra => setPrefs(p => ({ ...p, defaultEra }))} /></Field>
      <Field label="Table density"><Segmented ariaLabel="Table density" value={tableDensity} options={[{ value: "comfortable", label: "Comfortable" }, { value: "compact", label: "Compact" }]} onChange={tableDensity => setPrefs(p => ({ ...p, tableDensity }))} /></Field>
    </div>
    <section className="border-t border-hair pt-5"><h3 className="font-editorial text-2xl">Saved queries</h3>
      {!savedQueries.length && <p className="mt-2 text-sm text-muted">Save a query in Statsguru or the Player Explorer to revisit it here.</p>}
      <ul className="mt-3 divide-y divide-hair">{savedQueries.map(q => <li key={q.id} className="flex items-center gap-2 py-3">
        <a className="min-w-0 flex-1 text-sm font-semibold text-turf" href={savedHref(q)} onClick={onClose}><span className="block text-xs font-normal text-muted">{q.route.startsWith("#/players") ? "Player Explorer" : "Statsguru"}</span>{q.name} <ArrowUpRight size={13} className="inline" /></a>
        <button className="cc-action" aria-label={`Delete ${q.name}`} onClick={() => setPrefs(p => ({ ...p, savedQueries: p.savedQueries.filter(item => item.id !== q.id) }))}><Trash2 size={14} /></button>
      </li>)}</ul>
    </section>
  </dialog>;
}
