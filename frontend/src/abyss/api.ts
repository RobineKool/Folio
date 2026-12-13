// Same endpoints and security header as the classic interface (main.tsx); the token comes from /bootstrap.
let token = '';

export function setToken(value: string) { token = value; }
export const csrfToken = () => token;

function message(detail: unknown): string {
  if (typeof detail === 'string' && detail) return detail;
  // FastAPI validation errors are a list of {msg}; never show "[object Object]".
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as {msg: unknown}).msg) : '')).filter(Boolean);
    if (parts.length) return '提交的内容不完整：' + parts.join('；');
  }
  return '操作失败，请稍后再试。';
}

export type Api = <T = any>(path: string, body?: unknown, method?: string) => Promise<T>;

export const api: Api = async (path, body, method) => {
  const multipart = body instanceof FormData;
  const response = await fetch('/api' + path, {
    method: method || (body === undefined ? 'GET' : 'POST'),
    headers: {...(multipart ? {} : {'Content-Type': 'application/json'}), 'X-Folio-Token': token},
    body: body === undefined ? undefined : multipart ? body : JSON.stringify(body),
  });
  let data: any = null;
  try { data = await response.json(); } catch { /* Some failures have no JSON body. */ }
  if (!response.ok) throw new Error(message(data?.detail));
  return data;
};

/** Binary download (backup export); errors still come back as JSON. */
export async function download(path: string, body: unknown): Promise<Blob> {
  const response = await fetch('/api' + path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Folio-Token': token}, body: JSON.stringify(body)});
  if (!response.ok) {
    let data: any = null;
    try { data = await response.json(); } catch { /* ignore */ }
    throw new Error(message(data?.detail));
  }
  return response.blob();
}
