import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import CreateProductionDialog from './CreateProductionDialog';

// Mock the project service
vi.mock('../../api/projectService', () => ({
  getProjects: vi.fn(() => Promise.resolve([{ id: 1, name: 'Test Project' }]))
}));

// The model and LoRA lists answer empty, so no LoRA or model settings join the payload.
beforeEach(() => {
  global.fetch.mockResolvedValue({ ok: false, json: async () => null });
});

describe('CreateProductionDialog', () => {
  it('calls onCreated with form data when submitted', async () => {
    const onCreated = vi.fn();
    render(<CreateProductionDialog open={true} onClose={() => {}} onCreated={onCreated} />);
    
    fireEvent.change(screen.getByLabelText(/Production Name/i), { target: { value: 'My Movie' } });
    fireEvent.change(screen.getByLabelText(/Script Text/i), { target: { value: 'INT. COFFEE SHOP' } });
    
    const submitBtn = screen.getByText(/Roll Cameras/i);
    fireEvent.click(submitBtn);
    
    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith({
        name: 'My Movie',
        script_text: 'INT. COFFEE SHOP',
        project_id: null
      });
    });
  });

  it('validates required fields', () => {
    render(<CreateProductionDialog open={true} onClose={() => {}} onCreated={() => {}} />);
    const submitBtn = screen.getByText(/Roll Cameras/i);
    expect(submitBtn).toBeDisabled();
  });
});

describe('CreateProductionDialog trailer template', () => {
  it('fills the script from the template and holds Create until every blank is typed', async () => {
    const onCreated = vi.fn();
    render(<CreateProductionDialog open={true} onClose={() => {}} onCreated={onCreated} />);

    fireEvent.click(screen.getByTestId('script-template-trailer'));
    expect(screen.getByLabelText(/Script Text/i).value).toContain('[your hero]');
    expect(screen.getByTestId('script-template-unfilled')).toBeInTheDocument();

    const typed = {
      'Title': 'IRON TIDE',
      'Your hero': 'a harbour pilot',
      'The world': 'a flooded port city',
      'What stands in the way': 'a storm wall',
      'Line on the title card': 'THE SEA KEEPS COUNT',
    };
    Object.entries(typed).forEach(([label, value]) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } }));
    expect(screen.getByText(/Roll Cameras/i)).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Line on the release card'), { target: { value: 'NEXT SUMMER' } });
    expect(screen.queryByTestId('script-template-unfilled')).toBeNull();
    expect(screen.getByLabelText(/Production Name/i).value).toBe('IRON TIDE trailer');

    fireEvent.click(screen.getByText(/Roll Cameras/i));
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    const sent = onCreated.mock.calls[0][0];
    expect(sent.name).toBe('IRON TIDE trailer');
    expect(sent.script_text).toContain('a harbour pilot');
    expect(sent.script_text).not.toMatch(/\[[^\]]+\]/);
  });

  it('keeps a script typed by hand when Blank script is pressed', () => {
    render(<CreateProductionDialog open={true} onClose={() => {}} onCreated={() => {}} />);
    fireEvent.change(screen.getByLabelText(/Script Text/i), { target: { value: 'INT. WORKSHOP - NIGHT' } });
    fireEvent.click(screen.getByText('Blank script'));
    expect(screen.getByLabelText(/Script Text/i).value).toBe('INT. WORKSHOP - NIGHT');
  });
});
