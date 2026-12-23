import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import { getTelegramLink } from './services/api';
import { consultationService } from './services/database';

// CRA's Jest resolver predates the React Router 7 package exports.
jest.mock('react-router-dom', () => jest.requireActual('react-router'), { virtual: true });
jest.mock('./contexts/AuthContext', () => ({
  AuthProvider: ({ children }: React.PropsWithChildren) => children,
  useAuth: () => ({ user: { id: 'demo', user_metadata: { full_name: 'Alex Lee' } } }),
}));
jest.mock('./services/api', () => ({ getTelegramLink: jest.fn() }));
jest.mock('./services/database', () => ({
  consultationService: {
    getConsultations: jest.fn(),
    getConsultationStats: async () => ({ total: 0, completed: 0, thisMonth: 0 }),
  },
  healthMetricsService: { getHealthInsights: async () => ({ commonSymptoms: [] }) },
  supabase: {
    from: () => ({
      select() { return this; }, eq() { return this; }, gte() { return this; }, lt() { return this; },
      maybeSingle: async () => ({ data: { first_name: 'Alex' } }),
      order: async () => ({ data: [] }),
    }),
  },
}));

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState({}, '', '/dashboard');
  window.scrollTo = jest.fn();
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) { this.open = true; },
    close(this: HTMLDialogElement) { this.open = false; },
  });
  (consultationService.getConsultations as jest.Mock).mockResolvedValue({ data: [] });
});

test('shows an empty dashboard and routes each quick action to its own destination', async () => {
  render(<App />);
  expect(await screen.findByText('No consultations yet')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Record voice' })).toHaveAttribute('href', '/consultation?mode=voice');
  expect(screen.getByRole('link', { name: 'Upload image' })).toHaveAttribute('href', '/consultation?mode=image');
  expect(screen.getByRole('link', { name: 'Scan a bill' })).toHaveAttribute('href', '/bills');
});

test('persists a theme and keeps it when opening a new consultation', async () => {
  render(<App />);
  await screen.findByText('No consultations yet');
  fireEvent.click(screen.getByRole('button', { name: 'Themes' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('Mint tide'));
  expect(localStorage.getItem('medly-theme')).toBe('tide');
  fireEvent.click(within(screen.getByRole('main')).getByText('New consultation'));
  expect(screen.getByLabelText('Symptoms').closest('[data-theme]')).toHaveAttribute('data-theme', 'tide');
});

test('distinguishes unavailable records from no records and retries', async () => {
  (consultationService.getConsultations as jest.Mock).mockResolvedValueOnce({ error: 'unavailable' });
  render(<App />);
  fireEvent.click(await screen.findByText('Try again'));
  expect(await screen.findByText('No consultations yet')).toBeInTheDocument();
});

test('changes calendar months and shows the selected day', async () => {
  render(<App />);
  await screen.findByText('No consultations yet');
  fireEvent.click(screen.getByLabelText('Previous month'));
  const calendar = within(screen.getByRole('region', { name: 'Consultation calendar' }));
  fireEvent.click(calendar.getByText('15'));
  expect(await screen.findByText('No consultations on this date.')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Today'));
  expect(screen.queryByText('No consultations on this date.')).not.toBeInTheDocument();
  await calendar.findByText('Consultation');
});

test('sidebar follows the route and opens help and Telegram controls', async () => {
  render(<App />);
  await screen.findByText('No consultations yet');
  const sidebar = within(screen.getByRole('complementary'));
  expect(sidebar.getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
  fireEvent.click(sidebar.getByText('Help & support'));
  expect(screen.getByRole('dialog', { name: 'Help & support' })).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('Close help'));
  const card = within(sidebar.getByRole('region', { name: 'Medly on Telegram' }));
  expect(card.getByRole('link', { name: 'Open Telegram in web' })).toHaveAttribute('href', expect.stringContaining('MedlyHealthBot'));
  (getTelegramLink as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  const connect = card.getByRole('button', { name: 'Connect Telegram' });
  fireEvent.click(connect);
  expect(connect).toBeDisabled();
  expect(await card.findByRole('alert')).toHaveTextContent('Couldn’t connect');
  expect(connect).toBeEnabled();
  fireEvent.click(sidebar.getByText('New consultation'));
  expect(sidebar.getByText('New consultation')).toHaveAttribute('aria-current', 'page');
});
