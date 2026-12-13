import {useCallback, useEffect, useRef, useState} from 'react';
import {api} from './api';

/** Read related page resources together; an old or unmounted request cannot replace newer data. */
export function useResources(paths: string[], active = true) {
  const key = JSON.stringify(paths);
  const [data, setData] = useState<any[] | null>(null), [error, setError] = useState('');
  const serial = useRef(0), pending = useRef(false);
  const reload = useCallback(async () => {
    const id = ++serial.current;
    pending.current = true;
    try {
      const values = await Promise.all((JSON.parse(key) as string[]).map((p) => api(p)));
      if (id === serial.current) { setData((old) => JSON.stringify(old) === JSON.stringify(values) ? old : values); setError(''); }
    } catch (e) { if (id === serial.current) setError((e as Error).message); }
    finally { if (id === serial.current) pending.current = false; }
  }, [key]);
  useEffect(() => {
    if (!active) return;
    void reload();
    const timer = window.setInterval(() => { if (!pending.current) void reload(); }, 5000);
    return () => { window.clearInterval(timer); serial.current++; pending.current = false; };
  }, [active, reload]);
  return {data, error, reload};
}
