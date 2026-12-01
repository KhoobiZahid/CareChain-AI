import React from 'react';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App, { api, Insights, Bell } from './App.jsx';

const json = (body, status = 200) => Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body), blob: () => Promise.resolve(new Blob()) });
let routes;
const calls = [];
beforeEach(() => {
  localStorage.clear(); api.token = null; api.fb = null; api.config = { local_enabled: true, firebase_enabled: false }; calls.length = 0;
  routes = {};
  global.fetch = vi.fn((url, opts = {}) => {
    const key = `${(opts.method || 'GET')} ${String(url).split('?')[0]}`;
    calls.push({ key, opts });
    const h = routes[key];
    if (!h) return json({ detail: 'not mocked: ' + key }, 404);
    return typeof h === 'function' ? h(opts) : h;
  });
});
afterEach(cleanup);

const user = { id: 1, email: 'dr@x.org', full_name: 'Dr Shah', role: 'provider', provider_verified: true };

describe('dashboard login', () => {
  it('signs a provider in with the server password and shows the patient page', async () => {
    routes['GET /auth/config'] = json({ auth_mode: 'local', local_enabled: true, firebase_enabled: false });
    routes['POST /auth/login'] = json({ token: 'LOCALJWT', user });
    routes['GET /provider/access-requests'] = json([{ id: 1, patient_code: 'CC-ABCD2345', status: 'approved', requested_at: 'now', session_active: true, session_expires_at: 'later' }]);
    render(<App />);
    await userEvent.type(await screen.findByPlaceholderText('Email'), 'dr@x.org');
    await userEvent.type(screen.getByPlaceholderText('Password'), 'StrongPass123');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Request access to a patient')).toBeInTheDocument();
    expect(await screen.findByText('CC-ABCD2345')).toBeInTheDocument();
    const withAuth = calls.find((c) => c.key === 'GET /provider/access-requests');
    expect(withAuth.opts.headers.Authorization).toBe('Bearer LOCALJWT');
  });

  it('shows the server error for wrong credentials', async () => {
    routes['GET /auth/config'] = json({ local_enabled: true, firebase_enabled: false });
    routes['POST /auth/login'] = json({ detail: 'Incorrect email or password' }, 401);
    render(<App />);
    await userEvent.type(await screen.findByPlaceholderText('Email'), 'x@x.org');
    await userEvent.type(screen.getByPlaceholderText('Password'), 'WrongPass123');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Incorrect email or password')).toBeInTheDocument();
  });

  it('uses Firebase REST sign-in, then sends the Firebase ID token to the backend', async () => {
    routes['GET /auth/config'] = json({ auth_mode: 'firebase', local_enabled: false, firebase_enabled: true, firebase: { project_id: 'p', api_key: 'PUBKEY' } });
    routes['POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword'] = json({ idToken: 'FBID', refreshToken: 'RT', expiresIn: '3600', localId: 'u1' });
    routes['GET /auth/me'] = json(user);
    routes['GET /provider/access-requests'] = json([]);
    render(<App />);
    await userEvent.type(await screen.findByPlaceholderText('Email'), 'dr@x.org');
    await userEvent.type(screen.getByPlaceholderText('Password'), 'StrongPass123');
    expect(screen.getByText(/Firebase sign-in/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await screen.findByText('Request access to a patient');
    const fbCall = calls.find((c) => c.key.includes('signInWithPassword'));
    expect(fbCall).toBeTruthy();
    const me = calls.find((c) => c.key === 'GET /auth/me');
    expect(me.opts.headers.Authorization).toBe('Bearer FBID');
    expect(JSON.parse(localStorage.getItem('cc_fb')).refreshToken).toBe('RT');
  });

  it('shows a friendly Firebase error message', async () => {
    routes['GET /auth/config'] = json({ local_enabled: false, firebase_enabled: true, firebase: { project_id: 'p', api_key: 'K' } });
    routes['POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword'] = json({ error: { message: 'INVALID_LOGIN_CREDENTIALS' } }, 400);
    render(<App />);
    await userEvent.type(await screen.findByPlaceholderText('Email'), 'a@b.org');
    await userEvent.type(screen.getByPlaceholderText('Password'), 'whatever12345');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Incorrect e-mail or password.')).toBeInTheDocument();
  });
});

describe('session handling', () => {
  it('a 401 from the API signs the user out', async () => {
    localStorage.setItem('cc_token', 'EXPIRED'); api.token = 'EXPIRED';
    routes['GET /auth/config'] = json({ local_enabled: true, firebase_enabled: false });
    routes['GET /auth/me'] = json(user);
    routes['GET /provider/access-requests'] = json({ detail: 'Invalid or expired token' }, 401);
    render(<App />);
    await screen.findByPlaceholderText('Email'); // back on the login page
    await waitFor(() => expect(localStorage.getItem('cc_token')).toBeNull());
  });

  it('refreshes a near-expiry Firebase token before calling the backend', async () => {
    api.config = { firebase_enabled: true, local_enabled: false, firebase: { api_key: 'K' } };
    api.fb = { idToken: 'OLD', refreshToken: 'RT', expiresAt: Date.now() + 10000 };
    routes['POST https://securetoken.googleapis.com/v1/token'] = json({ id_token: 'NEW', refresh_token: 'RT2', expires_in: '3600' });
    routes['GET /x'] = json({ ok: 1 });
    await api.get('/x');
    expect(calls.find((c) => c.key === 'GET /x').opts.headers.Authorization).toBe('Bearer NEW');
  });
});

describe('AI Medical Insights panel', () => {
  const ins = {
    disclaimer: 'AI-generated clinical decision support ... not diagnoses ...', basis: { note: null }, critical_results: ['Hemoglobin'], patterns: [], limitations: ['Single value cannot establish a diagnosis.'],
    tests: [{ extracted_fact: { test: 'Hemoglobin', result: 6.2, unit: 'g/dL', status: 'LOW', reference_range: { low: 12, high: 15.5, source: 'report' }, review_status: 'accepted', confidence_level: 'high' },
      ai_generated: { what_it_measures: 'Oxygen-carrying protein.', possible_causes: [{ consideration: 'Iron deficiency', why_it_may_be_relevant: 'low MCV' }], investigations_a_doctor_may_consider: ['Ferritin'],
        general_treatment_approaches: { note: 'General approaches only.', items: ['Treat the source of loss.'] }, warning_signs_and_urgency: ['Chest pain needs urgent review.'], clinical_context: [], uncertainty: 'Not confirmed.', clinician_review: 'Abnormal result' } }],
    not_interpreted: [{ name: 'Ferritin', reason: 'Not yet reviewed' }], engine: 'knowledge_base_v1' };
  it('separates extracted fact from AI-generated content and shows warnings, treatment and limitations', () => {
    render(<Insights ins={ins} />);
    expect(screen.getByText('EXTRACTED FACT')).toBeInTheDocument();
    expect(screen.getByText('AI-GENERATED')).toBeInTheDocument();
    expect(screen.getByText(/Potentially critical results/)).toBeInTheDocument();
    expect(screen.getByText('General treatment approaches (depend on the confirmed cause)')).toBeInTheDocument();
    expect(screen.getByText('Chest pain needs urgent review.')).toBeInTheDocument();
    expect(screen.getByText('Single value cannot establish a diagnosis.')).toBeInTheDocument();
    expect(screen.getByText(/Not interpreted:/)).toBeInTheDocument();
  });
});


describe('notification bell', () => {
  const notes = [
    { id: 2, type: 'access_approved', title: 'Access approved', body: 'The patient approved your request.', data: {}, created_at: new Date().toISOString(), read: false },
    { id: 1, type: 'provider_verified', title: 'Account verified', body: 'An administrator verified your account.', data: {}, created_at: new Date(Date.now() - 3600e3 * 5).toISOString(), read: true },
  ];
  beforeEach(() => { api.token = 'T'; });

  it('shows the unread badge, lists items, marks one read and navigates', async () => {
    let unread = 1;
    routes['GET /notifications/unread-count'] = () => json({ unread });
    routes['GET /notifications'] = () => json({ unread, items: notes });
    routes['POST /notifications/2/read'] = () => { unread = 0; return json({ id: 2, read: true, unread: 0 }); };
    const nav = vi.fn();
    render(<Bell onNavigate={nav} />);
    expect(await screen.findByTestId('badge')).toHaveTextContent('1');
    await userEvent.click(screen.getByLabelText('Notifications'));
    expect(await screen.findByText('Access approved')).toBeInTheDocument();
    expect(screen.getByText('The patient approved your request.')).toBeInTheDocument();
    await userEvent.click(screen.getByText('Access approved'));
    await waitFor(() => expect(screen.queryByTestId('badge')).toBeNull());
    expect(nav).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }));
    expect(calls.some((c) => c.key === 'POST /notifications/2/read')).toBe(true);
  });

  it('mark all read and delete work', async () => {
    routes['GET /notifications/unread-count'] = json({ unread: 1 });
    routes['GET /notifications'] = json({ unread: 1, items: notes });
    routes['POST /notifications/read-all'] = json({ marked: 1, unread: 0 });
    routes['DELETE /notifications/1'] = json({}, 200);
    render(<Bell />);
    await userEvent.click(await screen.findByLabelText('Notifications'));
    await screen.findByText('Account verified');
    await userEvent.click(screen.getByText('Mark all as read'));
    await waitFor(() => expect(screen.queryByTestId('badge')).toBeNull());
    await userEvent.click(screen.getByLabelText('Delete Account verified'));
    await waitFor(() => expect(screen.queryByText('Account verified')).toBeNull());
  });

  it('a network failure does not crash the bell', async () => {
    routes['GET /notifications/unread-count'] = () => Promise.reject(new Error('down'));
    routes['GET /notifications'] = () => Promise.reject(new Error('down'));
    render(<Bell />);
    await userEvent.click(await screen.findByLabelText('Notifications'));
    expect(await screen.findByText('Cannot reach the CareChain server. Is the backend running?')).toBeInTheDocument();
  });
});
