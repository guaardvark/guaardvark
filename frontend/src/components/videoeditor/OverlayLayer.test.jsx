import React from 'react';
import { render, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import OverlayLayer from './OverlayLayer';

describe('OverlayLayer', () => {
  const defaultTextElements = [
    { id: '1', text: 'First', x: 10, y: 20, rotation: 0, fontSize: 24, fontColor: 'white' },
    { id: '2', text: 'Second', x: 30, y: 40, rotation: 0, fontSize: 24, fontColor: 'white' },
  ];

  it('renders all text elements', () => {
    const { getByTestId } = render(
      <OverlayLayer
        textElements={defaultTextElements}
        selectedTextId={null}
        onSelectText={vi.fn()}
        onMoveText={vi.fn()}
      />
    );

    const el1 = getByTestId('overlay-text-1');
    expect(el1).toHaveStyle('left: 10px');
    expect(el1).toHaveStyle('top: 20px');

    const el2 = getByTestId('overlay-text-2');
    expect(el2).toHaveStyle('left: 30px');
    expect(el2).toHaveStyle('top: 40px');
  });

  it('onMoveText fires once on release with final coords, not on every move', () => {
    const onMoveText = vi.fn();
    const { getByTestId } = render(
      <OverlayLayer
        textElements={defaultTextElements}
        selectedTextId={null}
        onSelectText={vi.fn()}
        onMoveText={onMoveText}
      />
    );

    const el = getByTestId('overlay-text-1');

    // press on element
    fireEvent.pointerDown(el, { clientX: 100, clientY: 100 });

    // move three times
    fireEvent.pointerMove(window, { clientX: 200, clientY: 150 });
    fireEvent.pointerMove(window, { clientX: 250, clientY: 175 });
    fireEvent.pointerMove(window, { clientX: 300, clientY: 200 });

    // check that onMoveText hasn't been called yet
    expect(onMoveText).not.toHaveBeenCalled();

    // The element should have moved visually (local state)
    // original x=10, y=20. dx = 200, dy = 100.
    // So final local state x = 10 + 200 = 210, y = 20 + 100 = 120.
    expect(el).toHaveStyle('left: 210px');
    expect(el).toHaveStyle('top: 120px');

    // release
    fireEvent.pointerUp(window, { clientX: 300, clientY: 200 });

    // Assert onMoveText called exactly once
    expect(onMoveText).toHaveBeenCalledTimes(1);
    expect(onMoveText).toHaveBeenCalledWith('1', 210, 120);
  });

  it('removes window listeners on unmount', () => {
    const onMoveText = vi.fn();
    const { getByTestId, unmount } = render(
      <OverlayLayer
        textElements={defaultTextElements}
        selectedTextId={null}
        onSelectText={vi.fn()}
        onMoveText={onMoveText}
      />
    );

    const el = getByTestId('overlay-text-1');
    fireEvent.pointerDown(el, { clientX: 100, clientY: 100 });

    // Unmount while dragging
    unmount();

    // Fire a move and a release on window
    fireEvent.pointerMove(window, { clientX: 200, clientY: 200 });
    fireEvent.pointerUp(window, { clientX: 200, clientY: 200 });

    expect(onMoveText).not.toHaveBeenCalled();
  });

  it('places texts by the size the picture is shown at, and moves them in the video\'s own numbers', () => {
    const onMoveText = vi.fn();
    const { getByTestId } = render(
      <OverlayLayer textElements={[{ id: '1', text: 'A', x: 960, y: 540, fontSize: 108 }]} selectedTextId={null}
        onSelectText={vi.fn()} onMoveText={onMoveText} frame={{ w: 480, h: 270 }} />
    );
    const el = getByTestId('overlay-text-1');
    expect(el).toHaveStyle('left: 240px');
    expect(el).toHaveStyle('top: 135px');
    expect(el).toHaveStyle('font-size: 27px');
    fireEvent.pointerDown(el, { clientX: 250, clientY: 140 });
    fireEvent.pointerUp(window, { clientX: 130, clientY: 20 });
    expect(onMoveText).toHaveBeenCalledWith('1', 480, 60);
  });

  it('takes the selected text off with Delete and moves it with the arrows', () => {
    const onMoveText = vi.fn();
    const onDeleteText = vi.fn();
    const { getByTestId } = render(
      <OverlayLayer textElements={defaultTextElements} selectedTextId="1" onSelectText={vi.fn()} onMoveText={onMoveText} onDeleteText={onDeleteText} />
    );
    fireEvent.keyDown(getByTestId('overlay-text-1'), { key: 'ArrowRight' });
    expect(onMoveText).toHaveBeenCalledWith('1', 15, 20);
    fireEvent.keyDown(getByTestId('overlay-text-1'), { key: 'Delete' });
    expect(onDeleteText).toHaveBeenCalledWith('1');
  });
});
