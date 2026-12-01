import React, { useEffect, useMemo, useState } from 'react';

const FB_MSG = {
  EMAIL_EXISTS: 'An account with this e-mail already exists. Try signing in.', INVALID_LOGIN_CREDENTIALS: 'Incorrect e-mail or password.',
  INVALID_PASSWORD: 'Incorrect e-mail or password.', EMAIL_NOT_FOUND: 'Incorrect e-mail or password.', WEAK_PASSWORD: 'Password is too weak.',
  INVALID_EMAIL: 'That e-mail address is not valid.', USER_DISABLED: 'This account has been disabled.',
  TOO_MANY_ATTEMPTS_TRY_LATER: 'Too many attempts. Please wait a few minutes.', OPERATION_NOT_ALLOWED: 'E-mail/password sign-in is not enabled in the Firebase console.',
};
const fbMessage = (m = '') => FB_MSG[m.split(' ')[0]] || `Sign-in failed (${m.split(' ')[0] || 'unknown'}).`;

const api = {
  token: localStorage.getItem('cc_token'), // local (password) JWT
  fb: JSON.parse(localStorage.getItem('cc_fb') || 'null'), // {refreshToken, idToken, expiresAt}
  config: { local_enabled: true, firebase_enabled: false },
  onUnauthorized: null,
  async loadConfig() { try { const r = await fetch('/auth/config'); if (r.ok) this.config = await r.json(); } catch { /* server down: shown on first call */ } return this.config; },
  async fbCall(url, body, form) {
    let r;
    try { r = await fetch(`${url}?key=${encodeURIComponent(this.config.firebase.api_key)}`, { method: 'POST', headers: { 'Content-Type': form ? 'application/x-www-form-urlencoded' : 'application/json' }, body: form ? body : JSON.stringify(body) }); }
    catch { throw new Error('Could not reach Firebase. Check your internet connection.'); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(fbMessage(d?.error?.message));
    return d;
  },
  saveFb(d) { this.fb = { idToken: d.idToken || d.id_token, refreshToken: d.refreshToken || d.refresh_token, expiresAt: Date.now() + 1000 * Number(d.expiresIn || d.expires_in || 3600) }; this.token = null; localStorage.removeItem('cc_token'); localStorage.setItem('cc_fb', JSON.stringify(this.fb)); },
  async fbSignIn(email, password, signUp) { const d = await this.fbCall(`https://identitytoolkit.googleapis.com/v1/accounts:${signUp ? 'signUp' : 'signInWithPassword'}`, { email, password, returnSecureToken: true }); this.saveFb(d); },
  async fbReset(email) { await this.fbCall('https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode', { requestType: 'PASSWORD_RESET', email }); },
  async bearer() {
    if (this.fb) {
      if (Date.now() > this.fb.expiresAt - 120000) {
        const d = await this.fbCall('https://securetoken.googleapis.com/v1/token', `grant_type=refresh_token&refresh_token=${encodeURIComponent(this.fb.refreshToken)}`, true);
        this.saveFb(d);
      }
      return this.fb.idToken;
    }
    return this.token;
  },
  signOut() { this.token = null; this.fb = null; localStorage.removeItem('cc_token'); localStorage.removeItem('cc_fb'); },
  async req(method, path, body) {
    let tok = null;
    try { tok = await this.bearer(); } catch (e) { this.signOut(); this.onUnauthorized && this.onUnauthorized(); throw e; }
    let r;
    try { r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', ...(tok ? { Authorization: 'Bearer ' + tok } : {}) }, body: body ? JSON.stringify(body) : undefined }); }
    catch { throw new Error('Cannot reach the CareChain server. Is the backend running?'); }
    if (r.status === 204) return null;
    const d = await r.json().catch(() => ({}));
    if (r.status === 401 && tok) { this.signOut(); this.onUnauthorized && this.onUnauthorized(); }
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail || d));
    return d;
  },
  get(p) { return this.req('GET', p); }, post(p, b) { return this.req('POST', p, b || {}); }, patch(p, b) { return this.req('PATCH', p, b); },
  async blobUrl(path) { const tok = await this.bearer(); const r = await fetch(path, { headers: { Authorization: 'Bearer ' + tok } }); if (!r.ok) return null; return URL.createObjectURL(await r.blob()); },
};

const Badge = ({ s }) => <span className={'badge ' + (s || 'UNKNOWN')}>{s || 'UNKNOWN'}</span>;
const Err = ({ e }) => (e ? <div className="err">{String(e)}</div> : null);

function Login({ onLogin }) {
  const [mode, setMode] = useState('login');
  const [cfg, setCfg] = useState(api.config);
  const [usePassword, setUsePassword] = useState(false);
  const [f, setF] = useState({ email: '', password: '', full_name: '' });
  const [err, setErr] = useState(null); const [info, setInfo] = useState(null); const [busy, setBusy] = useState(false);
  useEffect(() => { api.loadConfig().then(setCfg); }, []);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const fbMode = cfg.firebase_enabled && (!usePassword || !cfg.local_enabled);
  const go = async () => {
    setErr(null); setInfo(null); setBusy(true);
    try {
      if (fbMode) {
        if (mode === 'register' && f.password.length < 10) throw new Error('Password must be at least 10 characters.');
        await api.fbSignIn(f.email.trim(), f.password, mode === 'register');
        if (mode === 'register') await api.post('/auth/firebase/register', { full_name: f.full_name.trim(), role: 'provider' });
        try { onLogin(await api.get('/auth/me')); }
        catch (e) {
          if (e.message === 'profile_missing') { // Firebase account exists without a CareChain profile: create it as provider
            if (f.full_name.trim().length < 2) throw new Error('Please switch to "Register" and enter your full name to finish creating your provider profile.');
            await api.post('/auth/firebase/register', { full_name: f.full_name.trim(), role: 'provider' }); onLogin(await api.get('/auth/me'));
          } else throw e;
        }
      } else {
        const d = mode === 'login' ? await api.post('/auth/login', { email: f.email, password: f.password }) : await api.post('/auth/register', { ...f, role: 'provider' });
        api.fb = null; localStorage.removeItem('cc_fb'); api.token = d.token; localStorage.setItem('cc_token', d.token); onLogin(d.user);
      }
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const reset = async () => { setErr(null); try { await api.fbReset(f.email.trim()); setInfo('If that e-mail has an account, a reset link was sent.'); } catch (e) { setErr(e.message); } };
  return (
    <main><div className="card" style={{ maxWidth: 440, margin: '60px auto' }}>
      <h2>CareChain AI – {mode === 'login' ? 'Provider / Admin sign in' : 'Register as provider'}</h2>
      <div className="row" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        {mode === 'register' && <input placeholder="Full name" value={f.full_name} onChange={set('full_name')} />}
        <input placeholder="Email" value={f.email} onChange={set('email')} />
        <input placeholder="Password" type="password" value={f.password} onChange={set('password')} onKeyDown={(e) => e.key === 'Enter' && go()} />
        <button className="primary" onClick={go} disabled={busy}>{busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}</button>
        <button className="link" onClick={() => setMode(mode === 'login' ? 'register' : 'login')}>{mode === 'login' ? 'New provider? Register' : 'Have an account? Sign in'}</button>
        {fbMode && mode === 'login' && <button className="link" onClick={reset}>Forgot password?</button>}
        {cfg.firebase_enabled && cfg.local_enabled && <button className="link" onClick={() => setUsePassword(!usePassword)}>{usePassword ? 'Use Firebase sign-in' : 'Use server password sign-in'}</button>}
        <Err e={err} />{info && <div className="warn">{info}</div>}
        <div className="small">{fbMode ? 'Firebase sign-in' : 'Server password sign-in'}. Provider accounts must be verified by an administrator before they can request patient access. Patients use the mobile app.</div>
      </div>
    </div></main>
  );
}

function ago(iso) {
  const m = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  return m < 1 ? 'just now' : m < 60 ? `${m} min` : m < 1440 ? `${Math.floor(m / 60)} h` : `${Math.floor(m / 1440)} d`;
}

/** Notification bell: unread badge (polled every 30 s) + dropdown list. Delivery is polling, no push service. */
function Bell({ onNavigate }) {
  const [unread, setUnread] = useState(0); const [open, setOpen] = useState(false); const [items, setItems] = useState([]); const [err, setErr] = useState(null);
  const poll = () => api.get('/notifications/unread-count').then((d) => setUnread(d.unread)).catch(() => {});
  useEffect(() => { poll(); const t = setInterval(poll, 30000); return () => clearInterval(t); }, []);
  const load = () => api.get('/notifications').then((d) => { setItems(d.items); setUnread(d.unread); setErr(null); }).catch((e) => setErr(e.message));
  const toggle = () => { const next = !open; setOpen(next); if (next) load(); };
  const openItem = async (n) => {
    try { if (!n.read) { const r = await api.post(`/notifications/${n.id}/read`); setUnread(r.unread); setItems(items.map((x) => (x.id === n.id ? { ...x, read: true } : x))); } } catch (e) { setErr(e.message); }
    setOpen(false); onNavigate && onNavigate(n);
  };
  const readAll = () => api.post('/notifications/read-all').then(() => { setUnread(0); setItems(items.map((x) => ({ ...x, read: true }))); }).catch((e) => setErr(e.message));
  const remove = (n) => api.req('DELETE', `/notifications/${n.id}`).then(() => { setItems(items.filter((x) => x.id !== n.id)); poll(); }).catch((e) => setErr(e.message));
  return (
    <span style={{ position: 'relative' }}>
      <button aria-label="Notifications" onClick={toggle}>🔔{unread > 0 && <span data-testid="badge" className="badge" style={{ background: '#c62828', color: '#fff', marginLeft: 4 }}>{unread}</span>}</button>
      {open && (
        <div className="card" role="dialog" aria-label="Notification list" style={{ position: 'absolute', right: 0, top: 36, width: 360, maxHeight: 420, overflow: 'auto', zIndex: 10, color: '#1d2b2b' }}>
          <div className="row"><b className="grow">Notifications</b><button className="link" onClick={readAll} disabled={unread === 0}>Mark all as read</button></div>
          <Err e={err} />
          {items.length === 0 && !err && <div className="small">No notifications yet</div>}
          {items.map((n) => (
            <div key={n.id} style={{ borderTop: '1px solid #eadfdf', padding: '6px 0', background: n.read ? 'transparent' : '#fdeeee' }}>
              <div className="row"><button className="link" style={{ fontWeight: n.read ? 400 : 700, textAlign: 'left' }} onClick={() => openItem(n)}>{n.title}</button>
                <span className="small grow" style={{ textAlign: 'right' }}>{ago(n.created_at)}</span><button className="link" aria-label={'Delete ' + n.title} onClick={() => remove(n)}>✕</button></div>
              <div className="small">{n.body}</div>
            </div>))}
        </div>)}
    </span>
  );
}

function Requests({ onOpen }) {
  const [rows, setRows] = useState([]); const [code, setCode] = useState(''); const [msg, setMsg] = useState(''); const [err, setErr] = useState(null); const [info, setInfo] = useState(null);
  const load = () => api.get('/provider/access-requests').then(setRows).catch((e) => setErr(e.message));
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, []);
  const send = async () => { setErr(null); setInfo(null); try { const r = await api.post('/provider/access-requests', { patient_code: code, message: msg }); setInfo(r.note); setCode(''); setMsg(''); load(); } catch (e) { setErr(e.message); } };
  return (
    <>
      <div className="card"><h2>Request access to a patient</h2>
        <div className="row"><input placeholder="Patient ID (CC-XXXXXXXX)" value={code} onChange={(e) => setCode(e.target.value)} />
          <input className="grow" placeholder="Reason (shown to patient)" value={msg} onChange={(e) => setMsg(e.target.value)} />
          <button className="primary" onClick={send} disabled={code.length < 5}>Send request</button></div>
        <Err e={err} />{info && <div className="warn">{info}</div>}
      </div>
      <div className="card"><h2>My requests</h2>
        <table><thead><tr><th>Patient ID</th><th>Status</th><th>Requested</th><th>Session</th><th /></tr></thead><tbody>
          {rows.map((r) => (<tr key={r.id}><td>{r.patient_code}</td><td>{r.status}</td><td>{r.requested_at}</td>
            <td>{r.session_active ? 'active until ' + r.session_expires_at : r.session_expires_at ? 'expired/revoked' : '-'}</td>
            <td>{r.session_active && <button className="link" onClick={() => onOpen(r.patient_code)}>Open records</button>}</td></tr>))}
        </tbody></table>
      </div>
    </>
  );
}

function Patient({ code, onDoc, onBack }) {
  const [d, setD] = useState(null); const [err, setErr] = useState(null); const [q, setQ] = useState(''); const [ans, setAns] = useState(null);
  useEffect(() => { api.get(`/provider/patients/${code}/overview`).then(setD).catch((e) => setErr(e.message)); }, [code]);
  if (err) return <div className="card"><Err e={err} /><button className="link" onClick={onBack}>Back</button></div>;
  if (!d) return <div className="card">Loading…</div>;
  const s = d.summary;
  return (
    <>
      <div className="card"><button className="link" onClick={onBack}>← Requests</button>
        <h2>{d.patient.name} <span className="small">({d.patient.patient_id}, {d.patient.age ?? '?'} y, {d.patient.sex ?? 'sex n/a'})</span></h2>
        <div className="warn">Consent session ends {d.session_expires_at} (UTC). All views are audited. {s.basis}</div>
      </div>
      {d.findings.length > 0 && <div className="card"><h3>Possible record issues (potential – verify)</h3>{d.findings.map((f) => <div className="warn" key={f.id}>{f.message}</div>)}</div>}
      <div className="split">
        <div className="card"><h3>Handoff summary (verified records only)</h3>
          {s.latest_consultation && <p><b>Consultation</b> {s.latest_consultation.date}: {s.latest_consultation.title}</p>}
          <b>Abnormal latest results</b><ul>{s.abnormal_latest_results.map((a, i) => <li key={i}>{a.test}: {a.value} {a.unit} <Badge s={a.status} /> ({a.date}){a.previous != null && ` prev ${a.previous}`}</li>)}</ul>
          <b>Medications</b><ul>{s.current_medications.map((m, i) => <li key={i}>{m.name} {m.strength} {m.frequency} {m.duration}</li>)}</ul>
          {s.follow_up && <p><b>Follow-up:</b> {s.follow_up.text}</p>}
        </div>
        <div className="card"><h3>Timeline</h3><table><tbody>{d.timeline.map((e) => <tr key={e.id}><td>{e.date || 'undated'}</td><td>{e.type}</td><td>{e.title}</td></tr>)}</tbody></table></div>
      </div>
      <div className="card"><h3>Documents</h3><table><thead><tr><th>File</th><th>Type</th><th>Status</th><th>Pages</th><th /></tr></thead><tbody>
        {d.documents.map((x) => <tr key={x.id}><td>{x.filename}</td><td>{x.doc_type}</td><td>{x.status}</td><td>{x.page_count}</td><td><button className="link" onClick={() => onDoc(x.id)}>Open analysis</button></td></tr>)}</tbody></table></div>
      <div className="card"><h3>Lab trends (numerical)</h3><table><thead><tr><th>Test</th><th>Latest</th><th>Previous</th><th>Change</th></tr></thead><tbody>
        {d.labs.map((l) => <tr key={l.name}><td>{l.name}</td><td>{l.latest.value} {l.latest.unit} <Badge s={l.latest.status} /> <span className="small">{l.latest.date}</span></td>
          <td>{l.previous ? `${l.previous.value} (${l.previous.date})` : '-'}</td><td>{l.change?.absolute != null ? `${l.change.direction} ${Math.abs(l.change.absolute)}` : l.change?.error || ''}</td></tr>)}</tbody></table></div>
      <div className="card"><h3>Ask this patient's records</h3><div className="row"><input className="grow" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. What was the latest hemoglobin?" />
        <button className="primary" onClick={() => api.post(`/provider/patients/${code}/ask`, { question: q }).then(setAns).catch((e) => setAns({ answer: e.message, sources: [] }))}>Ask</button></div>
        {ans && <div className="warn"><div style={{ whiteSpace: 'pre-wrap' }}>{ans.answer}</div>{ans.sources.map((s, i) => <div className="small" key={i}>doc {s.document_id}: {s.snippet}</div>)}</div>}</div>
    </>
  );
}

function Doc({ code, id, onBack }) {
  const [d, setD] = useState(null); const [err, setErr] = useState(null); const [ins, setIns] = useState(null); const [imgs, setImgs] = useState({}); const [page, setPage] = useState(1);
  useEffect(() => { api.get(`/provider/patients/${code}/documents/${id}`).then(setD).catch((e) => setErr(e.message)); }, [code, id]);
  useEffect(() => { if (d) for (let p = 1; p <= d.page_count; p++) api.blobUrl(`/provider/patients/${code}/documents/${id}/pages/${p}/image`).then((u) => u && setImgs((i) => ({ ...i, [p]: u }))); }, [d && d.id]);
  const loadInsights = () => api.get(`/provider/patients/${code}/documents/${id}/insights`).then(setIns).catch((e) => setErr(e.message));
  if (err && !d) return <div className="card"><Err e={err} /><button className="link" onClick={onBack}>Back</button></div>;
  if (!d) return <div className="card">Loading…</div>;
  const labs = d.fields.filter((f) => f.kind === 'lab');
  const others = d.fields.filter((f) => f.kind !== 'lab');
  const pg = d.pages.find((p) => p.page_no === page) || d.pages[0];
  return (
    <>
      <div className="card"><button className="link" onClick={onBack}>← Patient</button>
        <h2>{d.filename} <span className="small">{d.doc_type} • {d.source_kind} • {d.status} • OCR confidence {Math.round((d.overall_confidence || 0) * 100)}%</span></h2>
        {d.errors.map((e, i) => <div className="err" key={i}>{e}</div>)}{d.warnings.map((w, i) => <div className="warn" key={i}>{w}</div>)}
        <div className="small">SHA-256 {d.sha256}</div>
        <Err e={err} />
      </div>
      <div className="card"><h3>Patient / report details (extracted)</h3><table><tbody>{Object.entries(d.header || {}).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v.value}{v.iso ? ` (${v.iso})` : ''}</td><td className="small">conf {Math.round(v.confidence * 100)}%</td></tr>)}</tbody></table></div>
      <div className="split">
        <div className="card"><h3>Original (preview)</h3>
          <div className="row">{d.pages.map((p) => <button key={p.page_no} className={'link'} onClick={() => setPage(p.page_no)}>Page {p.page_no}</button>)}</div>
          {imgs[page] ? <img className="page" src={imgs[page]} alt={'page ' + page} /> : <div className="small">Preview not available</div>}
        </div>
        <div className="card"><h3>Complete extracted text – page {pg?.page_no} <span className="small">({pg?.method}, {pg?.engine}, {Math.round((pg?.confidence || 0) * 100)}%)</span></h3>
          {pg?.warnings.map((w, i) => <div className="warn" key={i}>{w}</div>)}<pre className="txt">{pg?.text}</pre></div>
      </div>
      <div className="card"><h3>Structured laboratory results</h3>
        <table><thead><tr><th>Test</th><th>Result</th><th>Unit</th><th>Reference</th><th>Status</th><th>Printed</th><th>OCR confidence</th><th>Review</th><th>Warnings</th></tr></thead><tbody>
          {labs.map((f) => { const x = f.data; return (<tr key={f.id}><td>{x.name}{x.critical && <b style={{ color: 'var(--red)' }}> ⚠ CRITICAL</b>}</td><td><b>{x.value_raw}</b></td><td>{x.unit}</td>
            <td>{x.ref_low ?? '?'} – {x.ref_high ?? '?'} <span className="small">{x.ref_source}</span></td><td><Badge s={x.status} /></td><td>{x.printed_flag}</td>
            <td className={f.confidence_level}>{f.confidence_level} {Math.round(f.confidence * 100)}%</td><td>{f.review_status}</td>
            <td className="small">{[...x.issues, ...(x.alternatives?.length ? ['other reading(s): ' + x.alternatives.join(', ')] : [])].join(' • ')}</td></tr>); })}</tbody></table></div>
      {others.length > 0 && <div className="card"><h3>Other extracted items</h3><table><tbody>{others.map((f) => <tr key={f.id}><td>{f.kind}</td><td>{f.data.raw || f.data.text || JSON.stringify(f.data)}</td><td className={f.confidence_level}>{f.confidence_level}</td><td>{f.review_status}</td></tr>)}</tbody></table></div>}
      <div className="card ai"><span className="tag">AI MEDICAL INSIGHTS – provider only</span> <h3>Possible causes & clinical considerations</h3>
        {!ins && <button className="primary" onClick={loadInsights}>Generate insights</button>}
        {ins && <Insights ins={ins} />}
      </div>
    </>
  );
}

function Insights({ ins }) {
  return (
    <>
      <div className="warn"><b>{ins.disclaimer}</b></div>
      {ins.basis.note && <div className="warn">{ins.basis.note}</div>}
      {ins.critical_results.length > 0 && <div className="err"><b>Potentially critical results – prompt clinician review:</b> {ins.critical_results.join(', ')}</div>}
      {ins.patterns.map((p, i) => <div className="card" key={i}><b>Pattern worth considering: {p.pattern}</b> <span className="small">(based on {p.based_on.join(', ')})</span><div>{p.consideration}</div></div>)}
      {ins.ai_narrative && <div className="card"><b>AI narrative (LLM)</b><div style={{ whiteSpace: 'pre-wrap' }}>{ins.ai_narrative}</div></div>}
      {ins.tests.filter((t) => t.extracted_fact.status !== 'NORMAL').map((t, i) => (
        <div className="split" key={i}>
          <div className="card fact"><span className="tag">EXTRACTED FACT</span><h3>{t.extracted_fact.test}: {t.extracted_fact.result} {t.extracted_fact.unit} <Badge s={t.extracted_fact.status} /></h3>
            <div className="small">Reference {t.extracted_fact.reference_range.low ?? '?'} – {t.extracted_fact.reference_range.high ?? '?'} ({t.extracted_fact.reference_range.source}) • review: {t.extracted_fact.review_status} • OCR confidence: {t.extracted_fact.confidence_level}</div></div>
          <div className="card ai"><span className="tag">AI-GENERATED</span>
            <p>{t.ai_generated.what_it_measures}</p>
            {t.ai_generated.possible_causes.length > 0 && <><b>Possible causes (differential considerations)</b><ul>{t.ai_generated.possible_causes.map((c, j) => <li key={j}><b>{c.consideration}</b> – {c.why_it_may_be_relevant}</li>)}</ul></>}
            {t.ai_generated.investigations_a_doctor_may_consider.length > 0 && <><b>Investigations a doctor may consider</b><ul>{t.ai_generated.investigations_a_doctor_may_consider.map((c, j) => <li key={j}>{c}</li>)}</ul></>}
            {t.ai_generated.general_treatment_approaches?.items?.length > 0 && <><b>General treatment approaches (depend on the confirmed cause)</b><div className="small"><i>{t.ai_generated.general_treatment_approaches.note}</i></div><ul>{t.ai_generated.general_treatment_approaches.items.map((c, j) => <li key={j}>{c}</li>)}</ul></>}
            {t.ai_generated.warning_signs_and_urgency?.length > 0 && <div className="warn"><b>Warning signs / urgency</b><ul>{t.ai_generated.warning_signs_and_urgency.map((c, j) => <li key={j}>{c}</li>)}</ul></div>}
            {t.ai_generated.clinical_context.map((c, j) => <div className="small" key={j}>• {c}</div>)}
            {t.ai_generated.uncertainty && <div className="small"><i>{t.ai_generated.uncertainty}</i></div>}
            {t.ai_generated.clinician_review && <div className="warn">{t.ai_generated.clinician_review}</div>}</div>
        </div>))}
      {ins.not_interpreted.length > 0 && <div className="warn"><b>Not interpreted:</b> {ins.not_interpreted.map((n) => `${n.name} (${n.reason})`).join('; ')}</div>}
      {ins.limitations?.length > 0 && <div className="warn"><b>Limitations</b><ul>{ins.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></div>}
      <div className="small">Normal results ({ins.tests.filter((t) => t.extracted_fact.status === 'NORMAL').length}) omitted from this panel. Engine: {ins.engine}.</div>
    </>
  );
}

function Admin() {
  const [users, setUsers] = useState([]); const [audit, setAudit] = useState([]); const [ver, setVer] = useState(null); const [roles, setRoles] = useState({}); const [err, setErr] = useState(null);
  const load = () => { api.get('/admin/users').then(setUsers).catch((e) => setErr(e.message)); api.get('/admin/audit?limit=50').then(setAudit).catch(() => {}); api.get('/admin/roles').then(setRoles).catch(() => {}); };
  useEffect(load, []);
  return (
    <>
      <div className="card"><h2>Users</h2><Err e={err} /><table><thead><tr><th>Email</th><th>Name</th><th>Role</th><th>Active</th><th>Verified</th><th /></tr></thead><tbody>
        {users.map((u) => <tr key={u.id}><td>{u.email}</td><td>{u.full_name}</td><td>{u.role}</td><td>{String(u.is_active)}</td><td>{u.role === 'provider' ? String(u.provider_verified) : '-'}</td>
          <td className="row">{u.role === 'provider' && !u.provider_verified && <button className="link" onClick={() => api.post(`/admin/providers/${u.id}/verify`).then(load)}>Verify</button>}
            <button className="link" onClick={() => api.patch(`/admin/users/${u.id}`, { is_active: !u.is_active }).then(load).catch((e) => setErr(e.message))}>{u.is_active ? 'Disable' : 'Enable'}</button></td></tr>)}</tbody></table></div>
      <div className="card"><h2>Roles & permissions (RBAC)</h2><table><tbody>{Object.entries(roles).map(([r, p]) => <tr key={r}><td><b>{r}</b></td><td className="small">{p.join(', ')}</td></tr>)}</tbody></table></div>
      <div className="card"><h2>Tamper-evident audit log <span className="small">(SHA-256 hash chain – not a blockchain)</span></h2>
        <button className="primary" onClick={() => api.get('/admin/audit/verify').then(setVer).then(load)}>Verify chain integrity</button>
        {ver && <div className={ver.valid ? 'warn' : 'err'}>{ver.valid ? `Chain valid: ${ver.entries} entries. Head hash ${ver.head_hash}` : `CHAIN BROKEN at entry ${ver.broken_at_id}: ${ver.reason}`}</div>}
        <table><thead><tr><th>#</th><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Hash</th></tr></thead><tbody>
          {audit.map((a) => <tr key={a.id}><td>{a.id}</td><td className="small">{a.ts}</td><td>{a.actor_role || 'system'} {a.actor_id ?? ''}</td><td>{a.action}</td><td>{a.target_type} {a.target_id}</td><td className="small">{a.entry_hash.slice(0, 12)}…</td></tr>)}</tbody></table></div>
    </>
  );
}

export { api, Login, Insights, Bell };
export default function App() {
  const [user, setUser] = useState(null); const [ready, setReady] = useState(false); const [tab, setTab] = useState('requests'); const [patient, setPatient] = useState(null); const [doc, setDoc] = useState(null);
  useEffect(() => {
    api.onUnauthorized = () => setUser(null);
    api.loadConfig().then(() => { if (api.token || api.fb) api.get('/auth/me').then(setUser).catch(() => api.signOut()).finally(() => setReady(true)); else setReady(true); });
  }, []);
  if (!ready) return null;
  if (!user) return <Login onLogin={setUser} />;
  const logout = () => { api.signOut(); setUser(null); };
  if (user.role === 'patient') return <main><div className="card">Patients use the CareChain mobile app. <button className="link" onClick={logout}>Sign out</button></div></main>;
  return (
    <>
      <header><h1>CareChain AI</h1>
        {user.role === 'provider' && <button className={tab === 'requests' ? 'on' : ''} onClick={() => { setTab('requests'); setPatient(null); setDoc(null); }}>Patients</button>}
        {user.role === 'admin' && <button className="on">Administration</button>}
        <Bell onNavigate={(n) => { if (user.role === 'provider') { setTab('requests'); setPatient(null); setDoc(null); } }} /><span>{user.full_name}{user.role === 'provider' && !user.provider_verified ? ' (unverified)' : ''}</span><button onClick={logout}>Sign out</button></header>
      <main>
        {user.role === 'admin' ? <Admin /> : doc ? <Doc code={patient} id={doc} onBack={() => setDoc(null)} /> : patient ? <Patient code={patient} onDoc={setDoc} onBack={() => setPatient(null)} /> : <Requests onOpen={setPatient} />}
      </main>
    </>
  );
}
