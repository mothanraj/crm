import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Drag-to-scroll (grab and move) for wide overflow-x containers.
 * - Starts on the primary mouse button only; touch uses native scrolling.
 * - Ignores drags starting on interactive elements.
 * - Suppresses the click that follows a real drag.
 * - Listeners live in an effect (not only in the ref callback) so they survive
 *   React StrictMode's mount → cleanup → mount cycle in development.
 */
export function useDragScroll<T extends HTMLElement = HTMLDivElement>() {
  const [dragging, setDragging] = useState(false);
  const [element, setElement] = useState<T | null>(null);
  const dragState = useRef({ active: false, startX: 0, startScroll: 0, moved: false, suppressClick: false });

  const ref = useCallback((node: T | null) => setElement(node), []);

  useEffect(() => {
    if (!element) return;

    const isInteractive = (target: EventTarget | null) =>
      (target as HTMLElement)?.closest?.(
        'input, textarea, select, button, a, label, [role="button"], [tabindex], [contenteditable], [data-no-drag]'
      );

    let clickGuard: ReturnType<typeof setTimeout> | null = null;

    const onMouseDown = (e: MouseEvent) => {
      if (e.button !== 0) return;
      if (isInteractive(e.target)) return;
      // Only grab when there is actually overflow to scroll.
      if (element.scrollWidth <= element.clientWidth + 1) return;
      dragState.current = {
        active: true,
        startX: e.clientX,
        startScroll: element.scrollLeft,
        moved: false,
        suppressClick: false,
      };
      setDragging(true);
    };

    const onMouseMove = (e: MouseEvent) => {
      const s = dragState.current;
      if (!s.active) return;
      const dx = e.clientX - s.startX;
      if (!s.moved && Math.abs(dx) > 6) s.moved = true;
      if (s.moved) {
        e.preventDefault();
        element.scrollLeft = s.startScroll - dx;
      }
    };

    const endDrag = () => {
      const s = dragState.current;
      if (!s.active) return;
      s.active = false;
      // Swallow the click after a real drag, but clear the guard immediately
      // afterwards so a drag released off-element cannot eat a later click.
      s.suppressClick = s.moved;
      s.moved = false;
      setDragging(false);
      if (s.suppressClick) {
        if (clickGuard) clearTimeout(clickGuard);
        clickGuard = setTimeout(() => { dragState.current.suppressClick = false; }, 0);
      }
    };

    const onBlur = () => endDrag();
    const onVisibility = () => { if (document.hidden) endDrag(); };

    const onClickCapture = (e: MouseEvent) => {
      if (dragState.current.suppressClick) {
        dragState.current.suppressClick = false;
        if (clickGuard) { clearTimeout(clickGuard); clickGuard = null; }
        e.preventDefault();
        e.stopPropagation();
      }
    };

    element.addEventListener('mousedown', onMouseDown);
    window.addEventListener('mousemove', onMouseMove, { passive: false });
    window.addEventListener('mouseup', endDrag);
    window.addEventListener('blur', onBlur);
    document.addEventListener('visibilitychange', onVisibility);
    element.addEventListener('click', onClickCapture, true);

    return () => {
      element.removeEventListener('mousedown', onMouseDown);
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', endDrag);
      window.removeEventListener('blur', onBlur);
      document.removeEventListener('visibilitychange', onVisibility);
      element.removeEventListener('click', onClickCapture, true);
      if (clickGuard) clearTimeout(clickGuard);
      dragState.current.suppressClick = false;
    };
  }, [element]);

  return { ref, dragging };
}
