/**
 * Helpers for deep-linking directly to investigations via `/investigation/<INV######>`
 * and keeping browser History API state synchronized across views.
 */

export function parseLocationRoute(pathname = typeof window !== 'undefined' ? window.location.pathname : '/') {
  const path = String(pathname || '/');
  const invMatch = path.match(/^\/investigations?\/([^/]+)\/?$/i);
  if (invMatch) {
    let ref = invMatch[1];
    try {
      ref = decodeURIComponent(ref);
    } catch {
      // Keep raw segment if malformed percent-encoding
    }
    return { view: 'investigations', investigationRef: ref.trim() || null };
  }
  if (/^\/investigations\/?$/i.test(path)) {
    return { view: 'investigations', investigationRef: null };
  }
  if (/^\/users\/?$/i.test(path)) {
    return { view: 'users', investigationRef: null };
  }
  return { view: 'home', investigationRef: null };
}

export function getInvestigationCode(invOrRef) {
  if (invOrRef && typeof invOrRef === 'object') {
    if (invOrRef.investigation_id) {
      return String(invOrRef.investigation_id).trim();
    }
    if (invOrRef.id !== undefined && invOrRef.id !== null) {
      return `INV${String(invOrRef.id).padStart(6, '0')}`;
    }
    return '';
  }
  return String(invOrRef || '').trim();
}

export function buildInvestigationPath(invOrRef) {
  const code = getInvestigationCode(invOrRef);
  if (!code) return '/investigations';
  return `/investigation/${encodeURIComponent(code)}`;
}

export function buildInvestigationUrl(invOrRef) {
  const path = buildInvestigationPath(invOrRef);
  if (typeof window === 'undefined' || !window.location) return path;
  return `${window.location.origin}${path}`;
}

export function syncBrowserUrl(path, { replace = false } = {}) {
  if (typeof window === 'undefined' || !window.history) return;
  const targetPath = path || '/';
  if (window.location.pathname === targetPath && !window.location.search) {
    return;
  }
  if (replace) {
    window.history.replaceState(null, '', targetPath);
  } else {
    window.history.pushState(null, '', targetPath);
  }
}

export async function copyTextToClipboard(text) {
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof window !== 'undefined' && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return true;
  }
  if (typeof document === 'undefined') return false;
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.left = '-9999px';
  document.body.appendChild(textarea);
  textarea.select();
  try {
    return document.execCommand('copy');
  } finally {
    document.body.removeChild(textarea);
  }
}
