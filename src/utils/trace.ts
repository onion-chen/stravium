const TRACE_ID_RE = /^[A-Za-z0-9._-]{1,64}$/

export function generateTraceId(): string {
  const ts = Date.now().toString(36)
  const rand = Math.random().toString(36).slice(2, 10)
  const id = `web-${ts}-${rand}`
  return TRACE_ID_RE.test(id) ? id : id.replace(/[^A-Za-z0-9._-]/g, '').slice(0, 64)
}
