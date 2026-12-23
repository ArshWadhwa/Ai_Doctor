import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ReminderPanel from './ReminderPanel';
import { reminders } from '../services/api';

jest.mock('react-router-dom', () => jest.requireActual('react-router'), { virtual: true });
jest.mock('../services/api', () => ({
  reminders: {list: jest.fn(), add: jest.fn(), checkins: jest.fn(), cancel: jest.fn()},
}));

beforeEach(() => {
  jest.clearAllMocks();
  (reminders.list as jest.Mock).mockResolvedValue({connected:true, upcoming:[], recent:[]});
});

test('waits for explicit opt-in and lets users see their Telegram activity', async () => {
  (reminders.list as jest.Mock).mockResolvedValue({connected:true, upcoming:[], recent:[
    {reminders:{title:'Recovery check-in'}, due_at:'2026-12-01T10:00:00Z', response:'better'}
  ]});
  render(<MemoryRouter><ReminderPanel /></MemoryRouter>);
  const toggle = await screen.findByRole('checkbox');
  expect(toggle).not.toBeChecked();
  expect(reminders.checkins).not.toHaveBeenCalled();
  fireEvent.click(toggle);
  await screen.findByText('Check-ins enabled for future visits.');
  expect(reminders.checkins).toHaveBeenCalledWith(true);
  fireEvent.click(screen.getByText('Recent activity'));
  expect(screen.getByText('Feeling better')).toBeInTheDocument();
});

test('only submits a daily schedule after review and scopes it to this visit', async () => {
  render(<ReminderPanel visit="visit1"/>);
  fireEvent.change(await screen.findByRole('combobox'), {target:{value:'medicine'}});
  fireEvent.change(screen.getByRole('spinbutton'), {target:{value:'3'}});
  expect(reminders.add).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Confirm Telegram reminder'));
  await waitFor(() => expect(reminders.add).toHaveBeenCalledWith('visit1','medicine',expect.any(String),3));
  await screen.findByText(/Scheduled for/);
});

test('disconnected users see the link flow instead of the schedule form', async () => {
  (reminders.list as jest.Mock).mockResolvedValue({connected:false, upcoming:[], recent:[]});
  render(<ReminderPanel visit="visit1"/>);
  expect(await screen.findByText('Connect Telegram')).toBeInTheDocument();
  expect(screen.queryByRole('combobox')).toBeNull();
});
