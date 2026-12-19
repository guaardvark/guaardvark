import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import BreadcrumbNav from '../BreadcrumbNav';

describe('BreadcrumbNav', () => {
  it('names the first crumb after the window folder and scopes it to that root', () => {
    const onNavigate = vi.fn();
    render(
      <BreadcrumbNav
        currentPath="/Projects/Foo/shots"
        rootPath="/Projects/Foo"
        onNavigate={onNavigate}
      />,
    );
    expect(screen.getByText('shots')).toBeInTheDocument();
    expect(screen.queryByText('Projects')).not.toBeInTheDocument();
    expect(screen.queryByText('Home')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Foo'));
    expect(onNavigate).toHaveBeenCalledWith('/Projects/Foo');
  });

  it('still navigates to / when no rootPath is provided', () => {
    const onNavigate = vi.fn();
    render(
      <BreadcrumbNav
        currentPath="/Images/batch"
        onNavigate={onNavigate}
      />,
    );
    fireEvent.click(screen.getByText('Home'));
    expect(onNavigate).toHaveBeenCalledWith('/');
  });

  it('Back goes to the parent folder', () => {
    const onNavigate = vi.fn();
    render(
      <BreadcrumbNav
        currentPath="/Projects/Foo/shots/day1"
        rootPath="/Projects/Foo"
        onNavigate={onNavigate}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(onNavigate).toHaveBeenCalledWith('/Projects/Foo/shots');
  });

  it('Back from a first-level folder goes to the window root', () => {
    const onNavigate = vi.fn();
    render(
      <BreadcrumbNav currentPath="/Projects/Foo/shots" rootPath="/Projects/Foo" onNavigate={onNavigate} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(onNavigate).toHaveBeenCalledWith('/Projects/Foo');
  });

  it('Back is disabled at the window root', () => {
    render(
      <BreadcrumbNav currentPath="/Projects/Foo" rootPath="/Projects/Foo" onNavigate={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Back' })).toBeDisabled();
  });
});
