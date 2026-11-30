import { useEffect, useRef, useState } from 'react';
import { presetsApi } from '../api';
import { toast } from '../lib/toast';
import type { PresetProjectChoice } from '../types/presets';

interface Props {
  kind: 'proxy' | 'model';
  preset: { id: string; name: string };
  onClose: () => void;
  onApplied: () => void;
}

export function ApplyPresetDialog({ kind, preset, onClose, onApplied }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const all = useRef<HTMLInputElement>(null);
  const saving = useRef(false);
  const [rows, setRows] = useState<PresetProjectChoice[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const label = kind === 'proxy' ? '代理' : '模型';
  const eligible = kind === 'proxy' ? 'Claude 和 Codex 官方账号项目' : '与此模型接口兼容的自定义 API 项目';
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  useEffect(() => {
    let live = true;
    setLoading(true);
    setError('');
    presetsApi.previewProjects(kind, preset.id).then(data => {
      if (!live) return;
      setRows(data);
      setSelected(previous => new Set(data.filter(row => !revision || previous.has(row.id)).map(row => row.id)));
    }).catch(reason => { if (live) setError(String(reason)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [kind, preset.id, revision]);
  useEffect(() => {
    if (all.current) all.current.indeterminate = selected.size > 0 && selected.size < rows.length;
  }, [selected, rows]);
  const choices = rows.filter(row => selected.has(row.id));
  const changes = choices.filter(row => row.current_id !== preset.id).length;
  const apply = async () => {
    if (saving.current || !changes) return;
    saving.current = true;
    setBusy(true);
    try {
      const count = await presetsApi.applyProjects(kind, preset.id, choices);
      toast.success(`已更新 ${count} 个项目的${label}`);
      onApplied();
      onClose();
    } catch (reason) {
      setError(String(reason));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  };
  return (
    <dialog ref={dialog} className="preset-apply-dialog" aria-labelledby="apply-title"
      onCancel={event => { event.preventDefault(); if (!saving.current) onClose(); }}
      onClick={event => { event.stopPropagation(); if (event.target === dialog.current && !saving.current) onClose(); }}>
      <div className="modal-panel max-h-[min(78vh,620px)] w-full overflow-hidden">
        <header className="border-b border-line px-5 py-4">
          <h2 id="apply-title" className="text-[15px] font-semibold text-text-primary">应用{label}到项目</h2>
          <p className="mt-1 text-[12px] text-text-secondary break-words">将使用 <strong className="text-text-primary">{preset.name}</strong></p>
        </header>
        <div className="px-5 pt-3 text-[12px] text-text-secondary">{eligible}，下次启动时生效。</div>
        {!!rows.length && !loading && <div className="mx-5 flex items-center justify-between border-b border-line py-2.5">
          <label className="flex cursor-pointer items-center gap-2 text-[12px]">
            <input ref={all} type="checkbox" checked={selected.size === rows.length} disabled={busy}
              onChange={e => setSelected(e.target.checked ? new Set(rows.map(r => r.id)) : new Set())} />全选
          </label>
          <span className="text-[11px] text-text-secondary">已选 {selected.size} / {rows.length}</span>
        </div>}
        <div className="min-h-0 overflow-y-auto px-5">
          {loading ? <p className="py-7 text-center text-text-secondary">正在读取项目…</p> :
            !rows.length && !error ? <p className="py-7 text-center text-text-secondary">暂无符合条件的项目</p> :
            rows.map(row => <label key={row.id} className="flex cursor-pointer items-center gap-3 border-b border-line py-2.5 last:border-0 hover:bg-surface-2">
              <input type="checkbox" disabled={busy} checked={selected.has(row.id)} aria-label={row.name}
                onChange={e => { const next = new Set(selected); if (e.target.checked) next.add(row.id); else next.delete(row.id); setSelected(next); }} />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2"><strong className="truncate text-[12.5px] font-medium">{row.name}</strong>
                  <span className="shrink-0 rounded border border-line-strong px-1.5 text-[10px] text-text-secondary">{row.cli === 'codex' ? 'Codex' : 'Claude'} · {kind === 'proxy' ? '官方账号' : '自定义 API'}</span></div>
                <div title={row.directory} className="truncate text-[10.5px] text-text-tertiary">{row.directory}</div>
                <div className="mt-0.5 break-words text-[11px] text-text-secondary">当前{label} · {row.current_name}</div>
              </div>
              {row.current_id === preset.id && <span className="text-[11px] text-ok">已应用</span>}
            </label>)}
        </div>
        {error && <div role="alert" className="mx-5 my-2 text-[12px] text-error">{error} <button type="button" className="btn btn-ghost btn-sm" onClick={() => setRevision(n => n + 1)}>刷新列表</button></div>}
        <footer className="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!changes || loading || busy || !!error} onClick={apply}>
            {busy ? '应用中…' : changes ? `应用到 ${changes} 个项目` : choices.length ? '所选项目已应用' : '应用到项目'}
          </button>
        </footer>
      </div>
    </dialog>
  );
}
