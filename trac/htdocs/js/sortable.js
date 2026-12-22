/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Reorder the rows of a table body by dragging them vertically. The page
// scrolls while the pointer is held near the top or bottom of the window.
//
//  - `handle`, optional selector of the part of a row that starts dragging
//  - `onSort`, called with the row after it was moved
(() => {
  const CONTROLS = "input, textarea, button, select, option";
  const DISTANCE = 3; // pixels to move before a click becomes a drag
  const EDGE = 20; // height in pixels of the areas that scroll the page
  const SPEED = 0.6; // pixels to scroll per millisecond

  function middle(row) {
    const rect = row.getBoundingClientRect();
    return rect.top + rect.height / 2;
  }

  function attach(body, {handle = "tr", onSort} = {}) {
    let drag = null;

    function dragged(event) {
      if (event.target.closest(CONTROLS))
        return null;
      const part = event.target.closest(handle);
      return part && body.contains(part) ? part.closest("tr") : null;
    }

    function move(event) {
      if (event.pointerId !== drag.pointerId)
        return;
      drag.y = event.clientY;
      if (!drag.active) {
        if (Math.abs(drag.y - drag.startY) < DISTANCE)
          return;
        drag.active = true;
        drag.row.classList.add("trac-sorting");
        // The rows also move under a resting pointer, e.g. with the wheel.
        document.addEventListener("scroll", reorder);
      }
      reorder();
      if (!drag.frame && direction())
        drag.frame = requestAnimationFrame(start => scroll(start, start));
    }

    // Return -1 or 1 if the pointer is near or beyond an edge of the window.
    function direction() {
      if (drag.y < EDGE)
        return -1;
      return drag.y > document.documentElement.clientHeight - EDGE ? 1 : 0;
    }

    function scroll(previous, now) {
      const step = direction();
      if (!step) {
        drag.frame = null;
        return;
      }
      // Don't jump after a delayed frame.
      const elapsed = Math.min(now - previous, 50);
      window.scrollBy({top: step * SPEED * elapsed, behavior: "instant"});
      reorder();
      drag.frame = requestAnimationFrame(next => scroll(now, next));
    }

    function reorder() {
      const {row, y} = drag;
      let other;
      while ((other = row.previousElementSibling) && y < middle(other))
        other.before(row);
      while ((other = row.nextElementSibling) && y > middle(other))
        other.after(row);
    }

    function finish(cancelled) {
      const {row, next, active, frame} = drag;
      drag = null;
      cancelAnimationFrame(frame);
      document.removeEventListener("scroll", reorder);
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", drop);
      document.removeEventListener("pointercancel", cancel);
      document.removeEventListener("keydown", keydown, true);
      row.classList.remove("trac-sorting");
      if (!active)
        return;
      if (cancelled)
        body.insertBefore(row, next);
      else if (row.nextElementSibling !== next && onSort)
        onSort(row);
      // Releasing the button must not follow a link in the row.
      const suppress = event => {
        event.preventDefault();
        event.stopPropagation();
      };
      document.addEventListener("click", suppress, {capture: true, once: true});
      setTimeout(() => document.removeEventListener("click", suppress, true), 0);
    }

    function drop(event) {
      if (event.pointerId === drag.pointerId)
        finish(false);
    }

    function cancel(event) {
      if (event.pointerId === drag.pointerId)
        finish(true);
    }

    function keydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        finish(true);
      }
    }

    body.classList.add("trac-sortable");
    body.addEventListener("pointerdown", event => {
      const row = event.button === 0 && !drag && dragged(event);
      if (!row)
        return;
      drag = {row, next: row.nextElementSibling, startY: event.clientY,
              pointerId: event.pointerId, active: false, frame: null};
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", drop);
      document.addEventListener("pointercancel", cancel);
      document.addEventListener("keydown", keydown, true);
    });
    // Don't select text or drag a link instead of the row.
    body.addEventListener("mousedown", event => {
      if (event.button === 0 && dragged(event))
        event.preventDefault();
    });
  }

  window.TracSortable = {attach};
})();
